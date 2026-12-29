# ==========================================================================================
#   EFFECTS (flames, smoke, steam, sparks)
#       A mission's particle effects as objects with a "Dark Particles" Geometry Nodes
#       modifier. The engine moves its particles frame by frame; here each one's position
#       follows directly from the scene time (start + speed * age + gravity * age^2 / 2), so
#       nothing needs baking and any frame can be shown. Every input of the effect stays
#       editable on the modifier.
#
#   Sharing: a mission has hundreds of effects but only a few dozen different ones, and Blender works every modifier out again on every
#   frame. So equal effects share a source object (in <mission>_Effect_Sources, VARIATIONS of each so that neighbors don't move in step), and
#   each placement is an empty that instances one. Object > Apply > Make Instances Real gives a placement its own copy.
#   Particles: each lives for its own random time within the launch info's range, then starts over somewhere new. A continuous
#   effect holds its full particle count, so does a one-shot effect here (it would show nothing most of the time).
#   Look: the engine draws a soft disc facing the camera, strongest in the middle: alpha * cos(distance * 90 degrees). A small
#   sphere shaded by how much its surface faces the viewer gives the same picture from every side and needs no camera. Bitmaps
#   and squares are cut out of the sphere the same way.
#   Blending: the game blends the colors as stored (sRGB). See particle_shader for how that's matched in linear colors.
#   Colors: the three color inputs are ordinary color pickers. The nodes give each particle its color of the moment as an attribute,
#   and the material reads it back, so effects of any color share one material.
# ==========================================================================================

import bpy, math
from mathutils import Euler, Vector
from ..data_format_parsers.dark_particles import (LAUNCH_CYLINDER, LAUNCH_SPHERE, PARTICLE_CUBE, PARTICLE_MOTION_FIRE_AND_FORGET,
                                                  PARTICLE_RENDER_BITMAP, PARTICLE_RENDER_BITMAP_DISC, PARTICLE_RENDER_COLORED_PIXEL,
                                                  PARTICLE_RENDER_DISC, PARTICLE_SPHERE, ParticleGroup, ParticleLaunch)
from ..utilities import get_or_create_collection, set_material_alpha_blend, warn_import
from .node_builder import DISPLAY_GAMMA, NodeBuilder, display_opacity
from .texture_handler import TextureCache

EFFECT_GROUP = "Dark Particles"
EFFECT_GROUP_VERSION = 3
"""Raised when the group's inputs change: a .blend file made with an older one keeps it, and new effects get their own."""
COLOR_MIX_GROUP = "Dark Color Mix"
VARIATIONS = 3
"""How many differently timed sources equal effects take turns in using."""
SPHERE_RADIUS = 1.03
"""The drawn sphere has few faces, whose middles lie inside the round one. This much larger, it doesn't cut the disc's edge off."""
BITMAP_FOLDERS = ["bitmap/txt16", "bitmap/txt", "bitmap"]
DEFAULT_PALETTES = ("darkpal", "shockpal")
"""The palette of Thief's and System Shock 2's particle colors, for a mission that doesn't name one."""
SHORTEST_LIFE = 0.05
"""Seconds: a few effects have particles that live for no time at all, which the engine keeps on screen."""
PIXEL_SIZE = 0.02
"""Size in game units of the particles the engine draws as a single pixel."""
SMALLEST_SIZE = 0.04
"""The engine draws discs and bitmaps at least two pixels wide, so small sparks stay visible from afar. Blender has no such limit: this is
how large two pixels of a 640 x 480 screen are across a room (12 units away)."""
TRANSPARENT_BOUNCES = 128
"""Cycles shows black where a ray passes more transparent surfaces than its limit, and a flame has dozens."""

# ------------------------------------------------------------------------------------------
# PALETTE
# ------------------------------------------------------------------------------------------

def load_palette(textures: TextureCache, name: str) -> list[tuple[float, float, float]]:
    """The 256 colors (0 -> 1, as stored) the particles' color numbers mean: the mission's palette, or the game's own."""
    for candidate in ([name] if name else []) + list(DEFAULT_PALETTES):
        data = textures.locator.read(f"pal/{candidate}.pcx")
        if data is None or len(data) < 769 or data[-769] != 0x0C: continue
        raw = data[-768:]
        return [(raw[3 * i] / 255.0, raw[3 * i + 1] / 255.0, raw[3 * i + 2] / 255.0) for i in range(256)]
    warn_import("No game palette found, so the particle effects are gray. Set the Game Folder to the game's install")
    return [(0.5, 0.5, 0.5)] * 256

def particle_colors(group: ParticleGroup, palette: list) -> list[tuple[float, float, float]]:
    """The one to three colors a particle goes through."""
    if group.rgb_colors: return [tuple(value / 255.0 for value in color) for color in group.rgb_colors]
    return [palette[index] for index in group.colors[:group.color_steps()]]

def picker_color(color: tuple[float, float, float]) -> tuple[float, float, float, float]:
    """A stored (sRGB) color as the linear RGBA a color picker holds. The picker's hex code is then the game's color."""
    return (*(value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in color), 1.0)

# ------------------------------------------------------------------------------------------
# GEOMETRY NODES
# ------------------------------------------------------------------------------------------

EFFECT_INPUTS = {
    "": (
        ("Active", 'NodeSocketBool', "Effects that are off at the start wait for a switch, a trap or a script in the game"),
        ("Particles", 'NodeSocketInt', "How many particles there are at a time"),
        ("Size", 'NodeSocketFloat', "Half a particle's width, in game units"),
        ("Growth", 'NodeSocketFloat', "How much the size grows per second"),
        ("Alpha", 'NodeSocketFloat', "Opacity of a particle's middle"),
    ),
    "Colors": (
        ("Color Steps", 'NodeSocketInt', "How many of the three colors a particle goes through in its life (1 to 3)"),
        ("Color 1", 'NodeSocketColor', "The color a particle starts with"),
        ("Color 2", 'NodeSocketColor', "The second color, from 2 color steps on"),
        ("Color 3", 'NodeSocketColor', "The last color, with 3 color steps"),
    ),
    "Life": (
        ("Life Min", 'NodeSocketFloat', "Shortest life in seconds"),
        ("Life Max", 'NodeSocketFloat', "Longest life in seconds"),
        ("Fade Time", 'NodeSocketFloat', "Seconds before its end at which a particle starts to fade out"),
    ),
    "Start": (
        ("Launched", 'NodeSocketBool', "Particles come and go. Off: they sit in a fixed arrangement"),
        ("Shape", 'NodeSocketInt', "Launched: 0 box, 1 sphere, 2 cylinder. Fixed: 0 hollow sphere, 1 sphere, 2 cube"),
        ("Start Min", 'NodeSocketVector', "Corner of the box new particles start in"),
        ("Start Max", 'NodeSocketVector', "Opposite corner"),
        ("Radius Min", 'NodeSocketFloat', "Smallest start distance (sphere and cylinder)"),
        ("Radius Max", 'NodeSocketFloat', "Largest start distance"),
        ("Start Scale", 'NodeSocketFloat', "Scales the start positions"),
    ),
    "Motion": (
        ("Velocity Min", 'NodeSocketVector', "Slowest start velocity, game units per second"),
        ("Velocity Max", 'NodeSocketVector', "Fastest start velocity"),
        ("Gravity", 'NodeSocketVector', "Added to the velocity every second; a flame's points up"),
    ),
    "Whole Effect": (
        ("Group Scale", 'NodeSocketFloat', "Scales the whole effect"),
        ("Spin", 'NodeSocketVector', "Degrees per second the whole effect turns about X, Y and Z"),
        ("Pulse Time", 'NodeSocketFloat', "Seconds per pulse (0 none)"),
        ("Pulse Size", 'NodeSocketFloat', "How much the effect shrinks in a pulse"),
    ),
    "Drawing": (
        ("Seed", 'NodeSocketInt', "Keeps effects of the same kind from moving in step"),
        ("Extent", 'NodeSocketFloat', "Radius of the drawn sphere in particle sizes, enough to hold the disc or the bitmap"),
        ("Material", 'NodeSocketMaterial', "What a particle looks like"),
    ),
}
"""The inputs by the panel they're in on the modifier."""

def color_mix_group() -> bpy.types.NodeTree:
    """Mixes two colors the way the game does: as stored (sRGB), not in linear light, where yellow to red would look different halfway."""
    group = bpy.data.node_groups.get(COLOR_MIX_GROUP)
    if group: return group
    group = bpy.data.node_groups.new(COLOR_MIX_GROUP, 'GeometryNodeTree')
    group.interface.new_socket("Color", in_out='OUTPUT', socket_type='NodeSocketColor')
    group.interface.new_socket("Factor", in_out='INPUT', socket_type='NodeSocketFloat')
    group.interface.new_socket("From", in_out='INPUT', socket_type='NodeSocketColor')
    group.interface.new_socket("To", in_out='INPUT', socket_type='NodeSocketColor')
    build = NodeBuilder(group)
    build.section("Mix as the game stores colors", 0, 0)
    def power(value, exponent: float, label: str): return build.label(label, build.vector('POWER', value, (exponent,) * 3))
    first, last = [power(build.given(name), 1.0 / DISPLAY_GAMMA, "Linear to stored") for name in ("From", "To")]
    factor = build.given("Factor")
    mixed = build.vector('ADD', build.vector('SCALE', first, scale=build.math('SUBTRACT', 1.0, factor)), build.vector('SCALE', last, scale=factor))
    group.links.new(power(mixed, DISPLAY_GAMMA, "Stored to linear"), build.new("NodeGroupOutput").inputs[0])
    build.layout()
    return group

def effect_node_group() -> bpy.types.NodeTree:
    """The shared "Dark Particles" node group (see the banner)."""
    for group in bpy.data.node_groups:
        if group.get("dark_version") == EFFECT_GROUP_VERSION: return group
    group = bpy.data.node_groups.new(EFFECT_GROUP, 'GeometryNodeTree')
    group["dark_version"] = EFFECT_GROUP_VERSION
    group.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    group.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    for title, inputs in EFFECT_INPUTS.items():
        panel = group.interface.new_panel(title, default_closed=title not in ("Colors", "Life")) if title else None
        for name, kind, description in inputs: group.interface.new_socket(name, in_out='INPUT', socket_type=kind, description=description, parent=panel)
    build = NodeBuilder(group)
    given = build.given
    def scene_time(): return build.new("GeometryNodeInputSceneTime", collapsed=True).outputs["Seconds"]
    def particle_index(): return build.new("GeometryNodeInputIndex", collapsed=True).outputs[0]
    def seed(number: int): return build.math('ADD', given("Seed"), number)

    # It's reborn at the end of its life, with new random numbers (identifier).
    build.section("1. Life: how old is each particle?", 0, 0)
    index = particle_index()
    count = build.math('MAXIMUM', given("Particles"), 0)
    life = build.label("Life", build.math('MAXIMUM', build.random('FLOAT', given("Life Min"), given("Life Max"), index, given("Seed")), SHORTEST_LIFE))
    lives = build.label("Lives so far", build.math('ADD', build.math('DIVIDE', scene_time(), life), build.random('FLOAT', 0.0, 1.0, index, seed(1))))
    rebirth = build.label("Rebirths", build.math('FLOOR', lives))
    age = build.label("Age", build.math('MULTIPLY', build.math('FRACT', lives), life))
    left = build.label("Life left", build.math('SUBTRACT', life, age))
    identifier = build.label("Identifier", build.math('ADD', build.math('MULTIPLY', rebirth, count), index))

    build.section("2a. Launched: random start in a box, sphere or cylinder", 1, 0)
    direction = build.vector('NORMALIZE', build.random('FLOAT_VECTOR', (-1.0, -1.0, -1.0), (1.0, 1.0, 1.0), identifier, seed(2)))
    radius = build.label("Random radius", build.random('FLOAT', given("Radius Min"), given("Radius Max"), identifier, seed(3)))
    box = build.label("In the box", build.random('FLOAT_VECTOR', given("Start Min"), given("Start Max"), identifier, seed(4)))
    flat_x, flat_y, _ = build.separate(direction)
    around = build.vector('SCALE', build.vector('NORMALIZE', build.combine(flat_x, flat_y, 0.0)), scale=radius)
    cylinder = build.label("In the cylinder", build.vector('ADD', around, build.combine(0.0, 0.0, build.separate(box)[2])))
    is_sphere = build.label("Sphere?", build.compare('EQUAL', given("Shape"), LAUNCH_SPHERE))
    is_cylinder = build.label("Cylinder?", build.compare('EQUAL', given("Shape"), LAUNCH_CYLINDER))
    start = build.switch('VECTOR', is_sphere, build.switch('VECTOR', is_cylinder, box, cylinder), build.label("In the sphere", build.vector('SCALE', direction, scale=radius)))
    start = build.label("Start", build.vector('SCALE', start, scale=given("Start Scale")))

    # The same place for good.
    build.section("2b. Not launched: a fixed cube, sphere or hollow sphere", 1, 1)
    index = particle_index()
    cube = build.label("In the cube", build.random('FLOAT_VECTOR', (-1.0, -1.0, -1.0), (1.0, 1.0, 1.0), index, seed(6)))
    height = build.label("Height", build.random('FLOAT', -1.0, 1.0, index, seed(7)))
    turn = build.label("Angle", build.random('FLOAT', 0.0, 2.0 * math.pi, index, seed(8)))
    width = build.label("Width there", build.math('SQRT', build.math('SUBTRACT', 1.0, build.math('MULTIPLY', height, height))))
    shell = build.label("On the shell", build.combine(height, build.math('MULTIPLY', build.math('COSINE', turn), width), build.math('MULTIPLY', build.math('SINE', turn), width)))
    depth = build.label("Depth", build.math('POWER', build.random('FLOAT', 0.0, 1.0, index, seed(9)), 1.0 / 3.0))
    is_ball = build.label("Sphere?", build.compare('EQUAL', given("Shape"), 1))
    is_cube = build.label("Cube?", build.compare('EQUAL', given("Shape"), 2))
    fixed = build.switch('VECTOR', is_cube, build.switch('VECTOR', is_ball, shell, build.vector('SCALE', shell, scale=depth)), cube)

    build.section("3. Motion: start + velocity x age + gravity x age^2 / 2", 2, 0)
    velocity = build.label("Random velocity", build.random('FLOAT_VECTOR', given("Velocity Min"), given("Velocity Max"), identifier, seed(5)))
    fall = build.label("Fall", build.vector('SCALE', given("Gravity"), scale=build.math('MULTIPLY', build.math('MULTIPLY', age, age), 0.5)))
    launched = build.vector('ADD', build.vector('ADD', start, build.label("Way traveled", build.vector('SCALE', velocity, scale=age))), fall)
    place = build.label("Launched?", build.switch('VECTOR', given("Launched"), fixed, launched))

    build.section("4. Whole effect: pulse, scale and spin", 2, 1)
    time = scene_time()
    wave = build.math('SINE', build.math('MULTIPLY', build.math('DIVIDE', time, build.math('MAXIMUM', given("Pulse Time"), 0.001)), 2.0 * math.pi))
    shrink = build.label("Shrink", build.math('MULTIPLY', build.math('MULTIPLY', build.math('ADD', wave, 1.0), 0.5), given("Pulse Size")))
    pulses = build.label("Pulses?", build.math('GREATER_THAN', given("Pulse Time"), 0.0))
    scale = build.label("Scale now", build.math('MULTIPLY', given("Group Scale"), build.math('SUBTRACT', 1.0, build.math('MULTIPLY', shrink, pulses))))
    rotate = build.new("ShaderNodeVectorRotate", collapsed=True)
    rotate.rotation_type, rotate.label = 'EULER_XYZ', "Spin"
    build.connect(build.vector('SCALE', place, scale=scale), rotate.inputs["Vector"])
    build.connect(build.vector('SCALE', given("Spin"), scale=build.math('MULTIPLY', time, math.pi / 180.0)), rotate.inputs["Rotation"])

    # The colors count from the shortest life, so they start late on longer lives.
    build.section("5. Color: from the first to the last as it ages", 1, 2)
    shortest = build.label("Shortest life", build.math('MAXIMUM', given("Life Min"), SHORTEST_LIFE))
    clock = build.math('SUBTRACT', 1.0, build.math('DIVIDE', build.math('MINIMUM', left, shortest), shortest))
    progress = build.label("Progress", build.math('MULTIPLY', clock, build.math('SUBTRACT', given("Color Steps"), 1.0)))
    color = given("Color 1")
    for number in (2, 3):
        mix = build.new("GeometryNodeGroup")
        mix.node_tree, mix.label, mix.width = color_mix_group(), f"To Color {number}", 160
        part = build.math('MINIMUM', build.math('MAXIMUM', progress if number == 2 else build.math('SUBTRACT', progress, 1.0), 0.0), 1.0)
        for value, name in ((part, "Factor"), (color, "From"), (given(f"Color {number}"), "To")): build.connect(value, mix.inputs[name])
        color = mix.outputs[0]

    build.section("6. Opacity and size", 2, 2)
    fade = build.math('MINIMUM', build.math('DIVIDE', left, build.math('MAXIMUM', given("Fade Time"), 0.001)), 1.0)
    fades = build.label("Fades?", build.math('MULTIPLY', build.math('GREATER_THAN', given("Fade Time"), 0.0), given("Launched")))
    alpha = build.math('MULTIPLY', given("Alpha"), build.math('SUBTRACT', 1.0, build.math('MULTIPLY', build.math('SUBTRACT', 1.0, fade), fades)))
    build.label("Opacity", alpha)
    size = build.math('MULTIPLY', build.math('ADD', given("Size"), build.math('MULTIPLY', given("Growth"), age)), given("Extent"))
    build.label("Sphere size", size)

    build.section("7. Drawing: a sphere on every point", 3, 1)
    points = build.new("GeometryNodePoints")
    build.connect(build.label("None if inactive", build.math('MULTIPLY', count, given("Active"))), points.inputs["Count"])
    build.connect(rotate.outputs[0], points.inputs["Position"])
    geometry = points.outputs[0]
    for name, kind, value in (("effect_color", 'FLOAT_COLOR', color), ("effect_alpha", 'FLOAT', alpha)):
        store = build.new("GeometryNodeStoreNamedAttribute")
        store.data_type, store.domain, store.label = kind, 'POINT', f"Store {name}"
        store.inputs["Name"].default_value = name
        build.connect(geometry, store.inputs["Geometry"])
        build.connect(value, next(socket for socket in store.inputs if socket.name == "Value" and socket.enabled))
        geometry = store.outputs[0]
    sphere = build.new("GeometryNodeMeshIcoSphere")
    sphere.inputs["Radius"].default_value = SPHERE_RADIUS
    sphere.inputs["Subdivisions"].default_value = 2
    smooth = build.new("GeometryNodeSetShadeSmooth", collapsed=True)
    build.connect(sphere.outputs["Mesh"], smooth.inputs["Geometry"])
    paint = build.new("GeometryNodeSetMaterial")
    build.connect(smooth.outputs[0], paint.inputs["Geometry"])
    build.connect(given("Material"), paint.inputs["Material"])
    instances = build.new("GeometryNodeInstanceOnPoints")
    build.connect(geometry, instances.inputs["Points"])
    build.connect(paint.outputs[0], instances.inputs["Instance"])
    build.connect(build.combine(size, size, size), instances.inputs["Scale"])
    # Drawing one mesh is much faster than drawing thousands of instances.
    joined = build.new("GeometryNodeRealizeInstances")
    build.connect(instances.outputs[0], joined.inputs["Geometry"])
    group.links.new(joined.outputs[0], build.new("NodeGroupOutput").inputs[0])
    build.layout()
    return group

# ------------------------------------------------------------------------------------------
# MATERIALS
# ------------------------------------------------------------------------------------------

def particle_shader(material: bpy.types.Material, image, extent: float, aspect: float, disc: bool) -> None:
    """The look of a particle on its sphere: unlit color, seen through by its opacity.

    display_opacity makes stacks of 1 to 30 particles come out within a few percent of the game's result."""
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    build = NodeBuilder(tree)
    def attribute(name: str, output: str):
        node = build.new("ShaderNodeAttribute")
        node.attribute_type, node.attribute_name = 'GEOMETRY', name
        return node.outputs[output]
    build.section("1. Shape: a soft disc" if disc else "1. Shape: a flat picture", 0, 0)
    alpha = attribute("effect_alpha", "Fac")
    surface = build.new("ShaderNodeNewGeometry").outputs
    facing = build.math('MINIMUM', build.math('ABSOLUTE', build.vector('DOT_PRODUCT', surface["Normal"], surface["Incoming"])), 1.0)
    if disc:
        distance = build.math('SQRT', build.math('SUBTRACT', 1.0, build.math('MULTIPLY', facing, facing)))
        alpha = build.math('MULTIPLY', alpha, build.math('COSINE', build.math('MULTIPLY', distance, math.pi / 2.0)))
    else:
        # The part of the normal that points across the view is the place on the picture.
        across = build.vector('SUBTRACT', surface["Normal"], build.vector('SCALE', surface["Incoming"], scale=facing))
        view = build.new("ShaderNodeVectorTransform")
        view.vector_type, view.convert_from, view.convert_to = 'VECTOR', 'WORLD', 'CAMERA'
        build.connect(across, view.inputs[0])
        x, y, _ = build.separate(view.outputs[0])
        x, y = build.math('MULTIPLY', x, extent), build.math('MULTIPLY', y, extent / aspect)
        inside = build.math('MULTIPLY', build.math('LESS_THAN', build.math('ABSOLUTE', x), 1.0), build.math('LESS_THAN', build.math('ABSOLUTE', y), 1.0))
        alpha = build.math('MULTIPLY', alpha, inside)
        if image is not None:
            texture = build.new("ShaderNodeTexImage")
            texture.image, texture.extension = image, 'EXTEND'
            half = lambda value: build.math('MULTIPLY_ADD', value, 0.5, 0.5)
            build.connect(build.combine(half(x), half(y), 0.0), texture.inputs["Vector"])
            alpha = build.math('MULTIPLY', alpha, texture.outputs["Alpha"])
    # Only the near half of the sphere is drawn.
    alpha = build.math('MULTIPLY', alpha, build.math('SUBTRACT', 1.0, surface["Backfacing"]))
    build.section("2. Color", 0, 1)
    color = attribute("effect_color", "Color")
    shown = color if image is None else build.vector('MULTIPLY', color, texture.outputs["Color"])
    build.section("3. Opacity: match the game's sRGB blending", 1, 0)
    opacity = display_opacity(build, color, alpha)
    build.section("4. Drawing", 2, 0)
    emission = build.new("ShaderNodeEmission")
    build.connect(shown, emission.inputs["Color"])
    mix = build.new("ShaderNodeMixShader")
    build.connect(opacity, mix.inputs[0])
    tree.links.new(build.new("ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1])
    tree.links.new(emission.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], build.new("ShaderNodeOutputMaterial").inputs["Surface"])
    build.layout()
    set_material_alpha_blend(material)
    material.use_backface_culling = True

# ------------------------------------------------------------------------------------------
# EFFECTS
# ------------------------------------------------------------------------------------------

class EffectLibrary:
    """Builds a mission's particle effects: equal ones share a source, and all share the materials and the palette."""
    def __init__(self, textures: TextureCache, palette_name: str, name: str, parent: bpy.types.Collection):
        self.sources_collection = get_or_create_collection(f"{name}_Effect_Sources", parent)
        self.sources: dict[tuple, list[bpy.types.Collection]] = {}
        self.placed: dict[tuple, int] = {}
        self.textures = textures
        self.palette = load_palette(textures, palette_name)
        self.materials: dict[str, tuple[bpy.types.Material, float]] = {}
        self.missing: set[str] = set()
        self.mesh: bpy.types.Mesh | None = None

    def material(self, group: ParticleGroup) -> tuple[bpy.types.Material, float]:
        """(material, radius of the sphere it needs in particle sizes)."""
        bitmap = group.bitmap if group.render_type in (PARTICLE_RENDER_BITMAP, PARTICLE_RENDER_BITMAP_DISC) else ""
        # A bitmap disc without a bitmap is a plain disc.
        disc = group.render_type == PARTICLE_RENDER_DISC or (group.render_type == PARTICLE_RENDER_BITMAP_DISC and not bitmap)
        key = "disc" if disc else bitmap.lower() or "square"
        if key in self.materials: return self.materials[key]
        image, aspect = None, 1.0
        if bitmap:
            image, _, size = self.textures.find(BITMAP_FOLDERS, bitmap)
            if image is None: self.missing.add(bitmap)
            elif size and size[0]: aspect = size[1] / size[0]
        extent = 1.0 if disc else math.sqrt(1.0 + aspect * aspect)
        material = bpy.data.materials.new(f"Effect_{bitmap or key.capitalize()}")
        particle_shader(material, image, extent, aspect, disc)
        material.dark.texture = bitmap
        self.materials[key] = (material, extent)
        return self.materials[key]

    def build(self, label: str, group: ParticleGroup, launch: ParticleLaunch | None, location: tuple, angles: tuple, seed: int,
              root: bpy.types.Object, collection: bpy.types.Collection) -> bpy.types.Object:
        """One effect as an empty at its place in the mission, showing its source."""
        obj = bpy.data.objects.new(label, None)
        obj.empty_display_size = 0.1
        obj.location = location
        gravity = Vector(group.gravity)
        if group.world_space and not group.spins: angles = (0.0, 0.0, 0.0)
        # Particles in world space are launched turned with the object, but they fall straight.
        elif group.world_space: gravity = Euler(angles, 'XYZ').to_matrix().inverted() @ gravity
        obj.rotation_euler = angles
        obj.parent = root
        collection.objects.link(obj)
        material, extent = self.material(group)
        colors = particle_colors(group, self.palette)
        if group.render_type == PARTICLE_RENDER_BITMAP: colors = [(1.0, 1.0, 1.0)] # shown as it is
        steps = len(colors)
        colors += [colors[-1]] * (3 - steps)
        scale = group.group_scale if group.spins else 1.0
        if group.launched: shape = launch.shape if launch else 0
        else: shape = 1 if group.animation == PARTICLE_SPHERE else 2 if group.animation == PARTICLE_CUBE else 0
        # Squares and bitmaps can be opaque: an alpha of 0 only means something for discs and bitmaps.
        see_through = group.render_type in (PARTICLE_RENDER_DISC, PARTICLE_RENDER_BITMAP, PARTICLE_RENDER_BITMAP_DISC)
        # The engine only sets a bitmap's opacity when it's above 0, so bitmaps with an alpha of 0 (electric arcs) are drawn solid.
        solid = not see_through or (group.render_type == PARTICLE_RENDER_BITMAP and group.alpha == 0.0)
        alpha = 1.0 if solid else group.alpha
        size = PIXEL_SIZE if group.render_type <= PARTICLE_RENDER_COLORED_PIXEL else max(group.size, SMALLEST_SIZE) if see_through else group.size
        values = {
            "Active": group.active, "Particles": group.count, "Size": size, "Growth": group.growth,
            "Launched": group.launched, "Shape": shape, "Alpha": alpha,
            "Color Steps": steps, **{f"Color {i + 1}": picker_color(color) for i, color in enumerate(colors)},
            "Start Scale": scale if group.launched else 1.0,
            "Group Scale": 1.0 if group.launched and (group.world_space or group.motion == PARTICLE_MOTION_FIRE_AND_FORGET) else scale,
            "Gravity": tuple(gravity), "Fade Time": group.fade_seconds if see_through else 0.0,
            "Spin": group.spin if group.spins else (0.0, 0.0, 0.0), "Pulse Time": group.pulse_seconds if group.spins else 0.0,
            "Pulse Size": group.pulse_size, "Seed": seed * 16, "Extent": extent, "Material": material,
        }
        if launch:
            values.update({"Start Min": launch.start_min, "Start Max": launch.start_max, "Radius Min": launch.radius[0], "Radius Max": launch.radius[1],
                           "Velocity Min": launch.velocity_min, "Velocity Max": launch.velocity_max, "Life Min": launch.life[0], "Life Max": launch.life[1]})
        obj.instance_type, obj.instance_collection = 'COLLECTION', self.source(label, values)
        return obj

    def source(self, label: str, values: dict) -> bpy.types.Collection:
        """The collection with the source of an effect: equal effects take turns in using VARIATIONS of them."""
        def rounded(value):
            if isinstance(value, bpy.types.ID): return value.name
            if isinstance(value, (tuple, list, Vector)): return tuple(round(part, 4) for part in value)
            return round(value, 4) if isinstance(value, float) else value
        key = tuple((name, rounded(value)) for name, value in sorted(values.items()) if name != "Seed")
        turn = self.placed.get(key, 0)
        self.placed[key] = turn + 1
        sources = self.sources.setdefault(key, [])
        if turn >= VARIATIONS: return sources[turn % VARIATIONS]
        if self.mesh is None: self.mesh = bpy.data.meshes.new("Dark_Effect")
        kind = label.rsplit(" (", 1)[0]
        obj = bpy.data.objects.new(f"{kind} Source {turn + 1}", self.mesh)
        # A flame's light sits in the middle of its particles, which would shut it in.
        obj.visible_shadow = False
        obj.dark.category = "Effects"
        collection = bpy.data.collections.new(obj.name)
        collection.objects.link(obj)
        self.sources_collection.children.link(collection)
        sources.append(collection)
        modifier = obj.modifiers.new("Dark Particles", 'NODES')
        modifier.node_group = effect_node_group()
        for item in modifier.node_group.interface.items_tree:
            if item.item_type == 'SOCKET' and item.in_out == 'INPUT' and item.name in values: modifier[item.identifier] = values[item.name]
        return collection

def allow_deep_transparency(scene: bpy.types.Scene) -> None:
    """Let Cycles look through as many particles as an effect has."""
    cycles = getattr(scene, "cycles", None)
    if cycles is not None and cycles.transparent_max_bounces < TRANSPARENT_BOUNCES: cycles.transparent_max_bounces = TRANSPARENT_BOUNCES
