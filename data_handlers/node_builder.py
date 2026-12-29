# ==========================================================================================
#   NODE BUILDER
#       What the add-on's node trees share: NodeBuilder adds, wires and lays out the nodes, the
#       clock hands shader nodes the timeline's time, and display_opacity makes see-through
#       surfaces look like the game's.
# ==========================================================================================

import bpy

DISPLAY_GAMMA = 2.2
BRIGHT_OPACITY_POWER = 1.2
DARK_COLOR = 0.35
"""Stored brightness below which a color starts to count as dark (see display_opacity)."""
CLOCK_GROUP = "Dark Clock"
CLOCK_GROUP_VERSION = 2
"""Raised when the group changes: a .blend file made with an older one keeps it, and new imports get their own."""
CLOCK_PROPERTY = "dark_frame"

# ------------------------------------------------------------------------------------------
# NODE TREES
# ------------------------------------------------------------------------------------------

MATH_LABELS = {
    'ADD': "+ {}", 'SUBTRACT': "- {}", 'MULTIPLY': "x {}", 'DIVIDE': "/ {}", 'POWER': "^ {}", 'MAXIMUM': "At least {}", 'MINIMUM': "At most {}",
    'GREATER_THAN': "> {}", 'LESS_THAN': "< {}",
}
"""A collapsed math node hides its number, so the label shows it."""

COLUMN_GAP, ROW_GAP, SECTION_GAP = 45, 14, 110
COLLAPSED_HEIGHT, HEADER_HEIGHT, SOCKET_HEIGHT = 36, 40, 22

class NodeBuilder:
    """Shorthand for wiring a node tree: every method adds a node and returns its result socket. Operands are sockets or values.

    The nodes go into labeled frames, one per step (section). Each section gets its own Group Input node that shows only what it uses, so
    no wire has to cross the whole tree. layout() places everything at the end."""
    def __init__(self, tree: bpy.types.NodeTree):
        self.tree = tree
        self.nodes = tree.nodes
        self.frame: bpy.types.Node | None = None
        self.sections: list[tuple[bpy.types.Node, int, int]] = []
        self.group_input: bpy.types.Node | None = None

    def section(self, title: str, column: int, row: int) -> None:
        """Start a frame. Everything added from here on belongs to it."""
        self.frame = self.nodes.new("NodeFrame")
        self.frame.label = title
        self.frame.label_size = 24
        self.sections.append((self.frame, column, row))
        self.group_input = None

    def new(self, kind: str, collapsed: bool = False) -> bpy.types.Node:
        node = self.nodes.new(kind)
        node.parent = self.frame
        node.hide = collapsed
        return node

    def given(self, name: str):
        """An input of the group."""
        if self.group_input is None: self.group_input = self.new("NodeGroupInput")
        return self.group_input.outputs[name]

    def label(self, text: str, socket):
        """Name the node a value comes from."""
        socket.node.label = text
        return socket

    def connect(self, value, socket) -> None:
        if value is None: return
        if isinstance(value, bpy.types.NodeSocket): self.tree.links.new(value, socket)
        else: socket.default_value = value

    def math(self, operation: str, a, b=None, c=None):
        node = self.new("ShaderNodeMath", collapsed=True)
        node.operation = operation
        for socket, value in zip(node.inputs, (a, b, c)): self.connect(value, socket)
        if isinstance(b, (int, float)) and c is None and operation in MATH_LABELS: node.label = MATH_LABELS[operation].format(f"{b:.3g}")
        elif isinstance(a, (int, float)) and operation == 'SUBTRACT': node.label = f"{a:.3g} - value"
        return node.outputs[0]

    def vector(self, operation: str, a, b=None, scale=None):
        node = self.new("ShaderNodeVectorMath", collapsed=True)
        node.operation = operation
        self.connect(a, node.inputs[0])
        self.connect(b, node.inputs[1])
        if scale is not None: self.connect(scale, node.inputs[3])
        return node.outputs["Value" if operation in ('DOT_PRODUCT', 'LENGTH') else "Vector"]

    def combine(self, x, y, z):
        node = self.new("ShaderNodeCombineXYZ", collapsed=True)
        for socket, value in zip(node.inputs, (x, y, z)): self.connect(value, socket)
        return node.outputs[0]

    def separate(self, vector) -> list:
        node = self.new("ShaderNodeSeparateXYZ", collapsed=True)
        self.connect(vector, node.inputs[0])
        return list(node.outputs)

    def compare(self, operation: str, a, b):
        node = self.new("FunctionNodeCompare", collapsed=True)
        node.data_type, node.operation = 'INT', operation
        self.connect(a, node.inputs[2])
        self.connect(b, node.inputs[3])
        return node.outputs[0]

    def switch(self, kind: str, condition, off, on):
        node = self.new("GeometryNodeSwitch", collapsed=True)
        node.input_type = kind
        self.connect(condition, node.inputs["Switch"])
        self.connect(off, node.inputs["False"])
        self.connect(on, node.inputs["True"])
        return node.outputs[0]

    def random(self, kind: str, low, high, identifier, seed):
        """kind 'FLOAT' or 'FLOAT_VECTOR'. The sockets of the other types sit in between, hidden."""
        node = self.new("FunctionNodeRandomValue", collapsed=True)
        node.data_type = kind
        first = 0 if kind == 'FLOAT_VECTOR' else 2
        self.connect(low, node.inputs[first])
        self.connect(high, node.inputs[first + 1])
        self.connect(identifier, node.inputs["ID"])
        self.connect(seed, node.inputs["Seed"])
        return node.outputs[0 if kind == 'FLOAT_VECTOR' else 1]

    def layout(self) -> None:
        """Place the nodes: within a section left to right along the wires, the sections on their grid."""
        sources: dict[str, set[str]] = {node.name: set() for node in self.nodes}
        targets: dict[str, set[str]] = {node.name: set() for node in self.nodes}
        for link in self.tree.links:
            if link.from_node.parent != link.to_node.parent: continue
            sources[link.to_node.name].add(link.from_node.name)
            targets[link.from_node.name].add(link.to_node.name)
        for node in self.nodes:
            if node.bl_idname == "NodeGroupInput":
                for socket in node.outputs: socket.hide = not socket.is_linked

        placed: dict[str, tuple[float, float]] = {}
        sizes: dict[str, tuple[float, float]] = {}
        for frame, _, _ in self.sections:
            members = [node for node in self.nodes if node.parent == frame]
            columns: dict[str, int] = {}
            def column(name: str) -> int:
                if name not in columns: columns[name] = max((column(source) + 1 for source in sources[name]), default=0)
                return columns[name]
            for node in members: column(node.name)
            # A node that needs nothing from its section goes right in front of the first one that uses it.
            for node in members:
                if not sources[node.name] and targets[node.name]: columns[node.name] = min(columns[target] for target in targets[node.name]) - 1
            x = height = 0.0
            for index in range(min(columns.values()), max(columns.values()) + 1):
                stack = [node for node in members if columns[node.name] == index]
                if not stack: continue
                # Level with what feeds it, as far as there's room.
                def wanted(node) -> float:
                    feeds = [placed[source][1] for source in sources[node.name] if source in placed]
                    return sum(feeds) / len(feeds) if feeds else 0.0
                y = 0.0
                for node in sorted(stack, key=wanted, reverse=True):
                    y = min(y, wanted(node))
                    placed[node.name] = (x, y)
                    y -= self.node_height(node) + ROW_GAP
                height = max(height, -y)
                x += max(node.width for node in stack) + COLUMN_GAP
            sizes[frame.name] = (x, height)
        lefts, tops = {}, {}
        for key, place, step in ((1, lefts, 0), (2, tops, 1)):
            edge = 0.0
            for index in sorted({section[key] for section in self.sections}):
                place[index] = edge
                edge += max(sizes[section[0].name][step] for section in self.sections if section[key] == index) + SECTION_GAP
        for frame, column_index, row_index in self.sections:
            for node in self.nodes:
                if node.parent != frame: continue
                x, y = placed[node.name]
                node.location = (lefts[column_index] + x, y - tops[row_index])
        for node in self.nodes: node.select = False

    def node_height(self, node: bpy.types.Node) -> float:
        """An estimate: Blender only knows a node's height once it's drawn."""
        if node.hide: return COLLAPSED_HEIGHT
        shown = [socket for socket in [*node.inputs, *node.outputs] if socket.enabled and not socket.hide]
        rows = len(shown) + sum(3 for socket in node.inputs if socket.enabled and not socket.is_linked and socket.type == 'VECTOR')
        return HEADER_HEIGHT + SOCKET_HEIGHT * (rows + {"ShaderNodeAttribute": 2, "ShaderNodeTexImage": 6, "ShaderNodeMix": 3, "GeometryNodeStoreNamedAttribute": 2,
                                                       "ShaderNodeSeparateColor": 1, "ShaderNodeVectorRotate": 2}.get(node.bl_idname, 1))

# ------------------------------------------------------------------------------------------
# SHARED PARTS
# ------------------------------------------------------------------------------------------

def display_opacity(build: NodeBuilder, color, alpha):
    """The opacity that makes Blender's blending look like the game's.

    The game mixes the colors as stored (sRGB), Blender mixes linear light, where the same opacity makes a bright surface cover too much
    and a dark one too little: alpha^1.2 suits bright colors and 1 - (1 - alpha)^2.2 black."""
    channels = build.new("ShaderNodeSeparateColor")
    channels.mode, channels.label = 'HSV', "Brightness"
    build.connect(color, channels.inputs[0])
    brightness = build.label("As stored", build.math('POWER', channels.outputs[2], 1.0 / DISPLAY_GAMMA))
    bright = build.math('MINIMUM', build.math('DIVIDE', brightness, DARK_COLOR), 1.0)
    alpha = build.math('MINIMUM', build.math('MAXIMUM', alpha, 0.0), 1.0)
    on_dark = build.math('SUBTRACT', 1.0, build.math('POWER', build.math('SUBTRACT', 1.0, alpha), DISPLAY_GAMMA))
    return build.math('ADD', build.math('MULTIPLY', build.math('POWER', alpha, BRIGHT_OPACITY_POWER), bright),
                      build.math('MULTIPLY', on_dark, build.math('SUBTRACT', 1.0, bright)))

def start_clock(scene: bpy.types.Scene) -> None:
    """Give a scene the property that holds the current frame for the clock.

    It sits on the scene because a driver inside a node tree makes Blender rebuild every material that uses the tree on every frame, and so
    does reading the scene's own frame number. A material that reads a property stays as it is, which plays several times faster."""
    if CLOCK_PROPERTY in scene: return
    scene[CLOCK_PROPERTY] = 0.0
    scene.id_properties_ui(CLOCK_PROPERTY).update(description="The current frame, which the water and the animated textures of Dark Engine imports run on")
    scene.driver_add(f'["{CLOCK_PROPERTY}"]').driver.expression = "frame"

def clock_group() -> bpy.types.NodeTree:
    """Shader nodes have no Scene Time node, so one shared group works the time out from the scene: frame * frame rate base / frame rate."""
    start_clock(bpy.context.scene)
    for group in bpy.data.node_groups:
        if group.get("dark_version") == CLOCK_GROUP_VERSION and group.name.startswith(CLOCK_GROUP): return group
    group = bpy.data.node_groups.new(CLOCK_GROUP, 'ShaderNodeTree')
    group["dark_version"] = CLOCK_GROUP_VERSION
    group.interface.new_socket("Seconds", in_out='OUTPUT', socket_type='NodeSocketFloat')
    build = NodeBuilder(group)
    build.section("The timeline's time in seconds", 0, 0)
    def scene_value(name: str):
        node = build.new("ShaderNodeAttribute")
        # This type looks in the view layer first, then in the scene.
        node.attribute_type, node.attribute_name = 'VIEW_LAYER', name
        return node.outputs["Fac"]
    seconds = build.math('DIVIDE', build.math('MULTIPLY', scene_value(CLOCK_PROPERTY), scene_value("render.fps_base")), scene_value("render.fps"))
    group.links.new(seconds, build.new("NodeGroupOutput").inputs[0])
    build.layout()
    return group

def clock(build: NodeBuilder):
    """The timeline's time in seconds."""
    node = build.new("ShaderNodeGroup")
    node.node_tree, node.label = clock_group(), "Time (seconds)"
    return node.outputs[0]

def mix_color(build: NodeBuilder, blend: str, factor, first, second):
    node = build.new("ShaderNodeMix", collapsed=True)
    node.data_type, node.blend_type = 'RGBA', blend
    for value, index in ((factor, 0), (first, 6), (second, 7)): build.connect(value, node.inputs[index])
    return node.outputs[2]

def current_frame(build: NodeBuilder, count: int, frame_time: float, modes: set[str]):
    """The number of the frame an animated texture shows right now."""
    passed = build.label("Frames so far", build.math('FLOOR', build.math('DIVIDE', clock(build), frame_time)))
    if "PINGPONG" in modes: frame = build.math('PINGPONG', passed, float(count - 1))
    else: frame = build.math('FLOORED_MODULO', passed, float(count))
    if "REVERSE" in modes: frame = build.math('SUBTRACT', float(count - 1), frame)
    return build.label("Frame", frame)

def pick_frame(build: NodeBuilder, frame, pictures: list):
    """The color of the picture with the number frame."""
    color = pictures[0]
    for number, picture in enumerate(pictures[1:], 1):
        shown = build.math('COMPARE', frame, float(number), 0.5)
        shown.node.label = f"Is it frame {number}?"
        color = mix_color(build, 'MIX', shown, color, picture)
    return color
