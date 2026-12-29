# ==========================================================================================
#   WATER
#       The materials of a mission's water (and lava) surfaces, which play with the timeline.
#
#       Original textures: one texture of up to 20 frames, played in a loop, seen through by the opacity the mission sets. It
#       isn't lit: in the original engine water keeps its brightness in the dark.
#       Remaster: the texture's material script stacks layers that scroll and add up, lit by the lightmap.
#       Flow groups move the texture over the surface: the UV map holds the surface at the start (WaterFlow.place), the
#       material moves it from there.
#
#       A surface is two polygons, one for each side with its own texture (<water>in seen from above, <water>out from below),
#       so each one is only drawn from its front.
# ==========================================================================================

import bpy, posixpath
from ..data_format_parsers.dark_mtl import MaterialPass
from ..data_format_parsers.dark_tagfile import TextureArchetypes
from ..data_format_parsers.dark_water import TEXELS_PER_UNIT, WaterFlow, decode_water_opacity
from ..utilities import random_material_color, set_material_alpha_blend
from .node_builder import DISPLAY_GAMMA, NodeBuilder, clock, current_frame, display_opacity, mix_color, pick_frame
from .texture_handler import TextureCache

WATER_FAMILIES = ("waterhw", "water")
WATER_FOLDERS = [f"fam/{family}" for family in WATER_FAMILIES]
WATER_COLOR = (0.1, 0.2, 0.25)
"""For water whose texture isn't found."""

class WaterTexture:
    """A water texture with all the files that belong to it."""
    def __init__(self, name: str, folder: str):
        self.name = name
        self.folder = folder
        self.images: list[bpy.types.Image] = []
        """The frames; one image when the texture doesn't move."""
        self.size: tuple[int, int] = (64, 64)
        self.frame_time = 0.0
        self.modes: set[str] = set()
        self.opacity = 1.0
        self.passes: list[tuple[MaterialPass, bpy.types.Image]] = []
        """The remaster's layers, from the bottom up. Empty: the frames are drawn instead."""

class WaterLibrary:
    """The water textures of a mission and their materials, one per texture and flow group."""
    def __init__(self, textures: TextureCache, archetypes: TextureArchetypes, banks: bytes | None, flows: list[WaterFlow]):
        self.textures = textures
        self.archetypes = archetypes
        self.flows = flows
        self.opacity = decode_water_opacity(banks)
        self.water: dict[str, WaterTexture] = {}

    def flow(self, number: int) -> WaterFlow | None:
        """The flow group that moves a polygon's texture, None for still water."""
        if not 0 < number < len(self.flows) or not self.flows[number].moving: return None
        return self.flows[number]

    # --------------------------------------------------------------------------------------
    # TEXTURES
    # --------------------------------------------------------------------------------------

    def texture(self, name: str) -> WaterTexture:
        key = name.lower()
        if key in self.water: return self.water[key]
        folder = next((folder for folder in WATER_FOLDERS if self.textures.find([folder], name)[0]), WATER_FOLDERS[0])
        family = folder.split("/")[-1]
        water = WaterTexture(name, folder)
        self.water[key] = water
        image, _, size = self.textures.find([folder], name)
        if size: water.size = size
        if image is None: return water
        water.images = [image]
        water.passes = self.read_layers(water, image)
        if not water.passes:
            animation = self.textures.find_animation([folder], name, self.archetypes.lookup(family, name, "AnimTex"))
            if animation: water.images, water.frame_time, water.modes = animation.images, animation.frame_time, animation.modes
        color = self.archetypes.lookup(family, name, "WaterColo")
        water.opacity = decode_water_opacity(color) if color else self.opacity
        return water

    def read_layers(self, water: WaterTexture, image: bpy.types.Image) -> list[tuple[MaterialPass, bpy.types.Image]]:
        """The render passes of the texture's material script, when there is one that replaces the texture."""
        if not self.textures.use_remaster: return []
        scripts = self.textures.load_script(f"{water.folder}/{water.name}.mtl")
        if not any(script.replaces_texture for script in scripts): return []
        layers = []
        for layer in (entry for script in scripts for entry in script.passes):
            if not layer.texture or layer.uv_source.upper() == "ENVIRONMENT": continue
            picture = image
            if layer.texture.upper() != "$TEXTURE":
                path = layer.texture.replace("\\", "/").lstrip("./")
                picture = self.textures.find([posixpath.dirname(path)], posixpath.basename(path))[0]
            if picture is not None: layers.append((layer, picture))
        return layers

    # --------------------------------------------------------------------------------------
    # MATERIALS
    # --------------------------------------------------------------------------------------

    def material(self, name: str, flow_number: int, axis: int, lightmap: bpy.types.Image | None, light_factor: float,
                 lit: bool, game_lighting: bool) -> bpy.types.Material:
        """axis: what the flow group's texture is projected along. lit: the mission's water takes the lightmap (the remaster's layers always do)."""
        water, flow = self.texture(name), self.flow(flow_number)
        material = bpy.data.materials.new(f"{water.folder.split('/')[-1]}/{name}" + (f" (Flow {flow_number})" if flow else ""))
        material.use_nodes = True
        if self.textures.assign_material_colors: material.diffuse_color = random_material_color()
        material.dark.texture = f"{water.folder.split('/')[-1]}/{name}"
        material.dark.translucency = 0.0 if water.passes else 1.0 - water.opacity
        tree = material.node_tree
        tree.nodes.clear()
        build = NodeBuilder(tree)
        place = self.build_place(build, water, flow, axis)
        light = None
        if lightmap is not None and (lit or water.passes):
            build.section("2. Light: the baked lightmap", 0, 1)
            light = self.build_lightmap(build, lightmap)
        if water.passes: color, covered = self.build_layers(build, water, place, light, light_factor)
        else: color, covered = self.build_frames(build, water, place, light, light_factor)
        self.build_surface(build, color, covered, game_lighting)
        build.layout()
        if water.passes or water.opacity < 1.0 or not water.images: set_material_alpha_blend(material)
        material.use_backface_culling = True
        # Solid view's Texture color shows the active image node: the first frame, not the lightmap.
        first = next((node for node in tree.nodes if node.type == 'TEX_IMAGE' and node.image in water.images), None)
        if first is not None: tree.nodes.active = first
        return material

    def build_place(self, build: NodeBuilder, water: WaterTexture, flow: WaterFlow | None, axis: int):
        """Where on the texture a point of the surface is right now."""
        build.section("1. Place: the flow moves the texture" if flow else "1. Place", 0, 0)
        node = build.new("ShaderNodeUVMap")
        node.uv_map = "UVMap"
        place = node.outputs[0]
        if flow is None: return place
        velocity = flow.on_plane(flow.velocity, axis)
        if any(velocity):
            speed = (velocity[0] * TEXELS_PER_UNIT / water.size[0], velocity[1] * TEXELS_PER_UNIT / water.size[1], 0.0)
            moved = build.vector('SCALE', speed, scale=clock(build))
            place = build.label("Move", build.vector('SUBTRACT', place, moved))
        if flow.turn or flow.angle:
            turn = build.new("ShaderNodeVectorRotate")
            turn.rotation_type, turn.label = 'Z_AXIS', "Turn about the center"
            build.connect(place, turn.inputs["Vector"])
            angle = build.math('MULTIPLY_ADD', clock(build), -flow.turn, -flow.angle) if flow.turn else -flow.angle
            build.connect(angle, turn.inputs["Angle"])
            place = turn.outputs[0]
        return place

    def build_lightmap(self, build: NodeBuilder, lightmap: bpy.types.Image):
        node = build.new("ShaderNodeUVMap")
        node.uv_map = "Lightmap"
        return self.build_image(build, lightmap, node.outputs[0], "Lightmap").outputs["Color"]

    def build_image(self, build: NodeBuilder, image: bpy.types.Image, place, label: str) -> bpy.types.Node:
        node = build.new("ShaderNodeTexImage")
        node.image, node.label = image, label
        build.connect(place, node.inputs["Vector"])
        return node

    def build_frames(self, build: NodeBuilder, water: WaterTexture, place, light, light_factor: float) -> tuple:
        """(color, opacity) of a texture that plays its frames."""
        if not water.images:
            build.section("3. Color: the texture wasn't found", 1, 0)
            plain = build.new("ShaderNodeRGB")
            plain.outputs[0].default_value = (*WATER_COLOR, 1.0)
            return plain.outputs[0], self.opacity
        count = len(water.images)
        build.section(f"3. Color: {count} frames, {water.frame_time * 1000:.0f} ms each" if count > 1 else "3. Color", 1, 0)
        pictures = [self.build_image(build, image, place, f"Frame {i}").outputs["Color"] for i, image in enumerate(water.images)]
        color = pictures[0]
        if count > 1:
            color = pick_frame(build, current_frame(build, count, water.frame_time, water.modes), pictures)
        if light is not None: color = mix_color(build, 'MULTIPLY', 1.0, color, self.brighten(build, light, light_factor ** DISPLAY_GAMMA))
        if water.opacity >= 1.0: return color, 1.0
        build.section("4. Opacity: match the game's sRGB blending", 2, 0)
        opacity = build.new("ShaderNodeValue")
        opacity.label = "Opacity in the game"
        opacity.outputs[0].default_value = water.opacity
        return color, display_opacity(build, color, opacity.outputs[0])

    def build_layers(self, build: NodeBuilder, water: WaterTexture, place, light, light_factor: float) -> tuple:
        """(color, opacity) of the remaster's layers. They're added up as stored (sRGB), like the game does; what shines through is
        added to the scene behind the water, so the color already holds its share and the opacity only says what is covered."""
        total, seen_through = None, 1.0
        stored = lambda value: self.gamma(build, value, 1.0 / DISPLAY_GAMMA)
        for number, (layer, image) in enumerate(water.passes, 1):
            build.section(f"3. Layer {number}: {'added' if layer.additive() else 'over the ones below'}", 1, number - 1)
            spot = place
            if layer.scale != (1.0, 1.0): spot = build.label("Scale", build.vector('MULTIPLY', spot, (*layer.scale, 1.0)))
            if any(layer.scroll):
                # The game's V runs down, Blender's up.
                scrolled = build.vector('SCALE', (layer.scroll[0], -layer.scroll[1], 0.0), scale=clock(build))
                spot = build.label("Scroll", build.vector('ADD', spot, scrolled))
            picture = self.build_image(build, image, spot, f"Layer {number}")
            color = build.vector('MULTIPLY', stored(picture.outputs["Color"]), layer.color)
            if light is not None and layer.shaded: color = build.vector('MULTIPLY', color, self.brighten(build, stored(light), light_factor))
            alpha = build.label("Layer alpha", build.math('MULTIPLY', picture.outputs["Alpha"], layer.alpha))
            color = build.vector('SCALE', color, scale=alpha)
            if not layer.additive():
                left = build.math('SUBTRACT', 1.0, alpha)
                if total is not None: total = build.vector('SCALE', total, scale=left)
                seen_through = build.math('MULTIPLY', seen_through, left)
            total = color if total is None else build.vector('ADD', total, color)
        build.section("4. Back to linear light", 2, 0)
        return self.gamma(build, total, DISPLAY_GAMMA), ('ADDED', seen_through)

    def build_surface(self, build: NodeBuilder, color, covered, game_lighting: bool) -> None:
        """Light and what is behind, on the front only."""
        build.section("5. Drawing", 3, 0)
        clear = build.new("ShaderNodeBsdfTransparent").outputs[0]
        if game_lighting:
            surface = build.new("ShaderNodeEmission")
            build.connect(color, surface.inputs["Color"])
        else:
            surface = build.new("ShaderNodeBsdfPrincipled")
            build.connect(color, surface.inputs["Base Color"])
            surface.inputs["Roughness"].default_value = 1.0
        if isinstance(covered, tuple):
            behind = build.new("ShaderNodeBsdfTransparent")
            build.connect(covered[1] if isinstance(covered[1], bpy.types.NodeSocket) else (covered[1],) * 3 + (1.0,), behind.inputs["Color"])
            drawn = build.new("ShaderNodeAddShader")
            build.connect(behind.outputs[0], drawn.inputs[0])
            build.connect(surface.outputs[0], drawn.inputs[1])
        else:
            drawn = build.new("ShaderNodeMixShader")
            build.connect(covered, drawn.inputs[0])
            build.connect(clear, drawn.inputs[1])
            build.connect(surface.outputs[0], drawn.inputs[2])
        # Cycles has no backface culling setting.
        side = build.new("ShaderNodeMixShader")
        side.label = "Nothing on the back"
        build.connect(build.new("ShaderNodeNewGeometry").outputs["Backfacing"], side.inputs[0])
        build.connect(drawn.outputs[0], side.inputs[1])
        build.connect(clear, side.inputs[2])
        build.connect(side.outputs[0], build.new("ShaderNodeOutputMaterial").inputs["Surface"])

    # --------------------------------------------------------------------------------------
    # SMALL NODES
    # --------------------------------------------------------------------------------------

    def gamma(self, build: NodeBuilder, color, power: float):
        node = build.new("ShaderNodeGamma", collapsed=True)
        node.label = "Linear to stored" if power < 1.0 else "Stored to linear"
        build.connect(color, node.inputs["Color"])
        node.inputs["Gamma"].default_value = power
        return node.outputs[0]

    def brighten(self, build: NodeBuilder, light, factor: float):
        """A lightmap times the mission's lightmap factor."""
        return light if factor == 1.0 else build.label("Lightmap factor", build.vector('SCALE', light, scale=factor))
