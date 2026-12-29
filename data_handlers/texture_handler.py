# ==========================================================================================
#   TEXTURES AND MATERIALS
#       Finds a texture by name through the resource locator, turns it into a Blender image
#       (GIF / PCX decoded here, DDS / PNG / TGA / TIFF / PSD through Blender) and builds the
#       material around it. Images taken out of an archive are packed into the .blend.
# ==========================================================================================

import bpy, os, posixpath, tempfile
from ..dark_common import ResourceLocator, TEXTURE_EXTENSIONS
from ..data_format_parsers.dark_image import decode_image, image_size, repair_dds
from ..data_format_parsers.dark_mtl import MaterialPass, MaterialScript
from ..data_format_parsers.dark_tagfile import decode_animated_texture
from ..utilities import random_material_color, set_material_alpha_blend, set_material_alpha_clip, warn_import
from .node_builder import NodeBuilder, current_frame, pick_frame

OBJECT_TEXTURE_FOLDERS = ["obj/txt16", "obj/txt", "obj"]
MESH_TEXTURE_FOLDERS = ["mesh/txt16", "mesh/txt", "mesh"]
ORIGINAL_EXTENSIONS = (".gif", ".pcx")

FRAMES_GROUP = "Dark Frames"
MOST_FRAMES = 20
"""What the engine loads of an animated texture."""
DEFAULT_FRAME_TIME = 0.25

class TextureAnimation:
    """The frames of an animated texture and how they're played."""
    def __init__(self, images: list[bpy.types.Image], frame_time: float, modes: set[str]):
        self.images = images
        self.frame_time = frame_time or DEFAULT_FRAME_TIME
        self.modes = modes
        """WRAP (or nothing): over and over. PINGPONG: back and forth. REVERSE: from the last frame."""

class TextureCache:
    """The images and materials one import has built, so each texture is loaded and each material made once."""
    def __init__(self, locator: ResourceLocator, zero_transparent: bool = True, use_remaster: bool = True,
                 assign_material_colors: bool = True):
        self.locator = locator
        self.zero_transparent = zero_transparent
        self.use_remaster = use_remaster
        self.assign_material_colors = assign_material_colors
        self.images: dict[str, tuple] = {}
        """Lower-case folder list + name -> (image or None, has transparency, original texel size)."""
        self.materials: dict[str, bpy.types.Material] = {}
        self.unshaded: set[str] = set()
        """Lower-case names of textures whose material script draws them at full brightness."""

    def find(self, folders: list[str], name: str) -> tuple:
        """(image, has transparency, (width, height) of the original texture) for a texture name, or (None, False, None)."""
        key = "|".join(folders).lower() + "|" + name.lower()
        if key in self.images: return self.images[key]
        stem = os.path.splitext(name.replace("\\", "/").split("/")[-1])[0]
        original = self.find_file(folders, stem, ORIGINAL_EXTENSIONS)
        original_size = image_size(original[1]) if original else None
        found = None
        if self.use_remaster:
            found, terrain_scale = self.find_through_script(folders, stem)
            if terrain_scale: original_size = terrain_scale
            if found is None: found = self.find_file(folders, stem, TEXTURE_EXTENSIONS)
        if found is None: found = original or self.find_file(folders, stem, TEXTURE_EXTENSIONS)
        result = (None, False, original_size)
        if found is not None:
            try: result = self.make_image(stem, found[0], found[1], original_size)
            except Exception as error: warn_import(f"Could not load the texture {found[0]}: {error}")
        self.images[key] = result
        return result

    def find_animation(self, folders: list[str], name: str, properties: bytes | None = None) -> TextureAnimation | None:
        """The frames of a texture, None when it stands still. properties: the AnimTex of a world texture's archetype."""
        first = self.find(folders, name)[0]
        if first is None: return None
        stem = os.path.splitext(name.replace("\\", "/").split("/")[-1])[0]
        scripts = next((found for found in (self.load_script(f"{folder}/{stem}.mtl") for folder in folders) if found), []) if self.use_remaster else []
        layer = self.diffuse_pass(scripts)
        if layer and (layer.sequence or layer.numbering):
            # The script's own sequence, in place of the texture and its frames.
            count = len(layer.sequence) or layer.frame_count or MOST_FRAMES
            names = layer.sequence or [layer.frame_name(number) for number in range(count)]
            images = self.find_frames([(posixpath.dirname(path), posixpath.basename(path)) for path in (entry.replace("\\", "/") for entry in names)])
            return TextureAnimation(images, layer.frame_time, layer.modes) if len(images) > 1 else None
        # The engine takes any world texture with a <name>_1 for an animated one, but an object's only when its name ends in "_".
        if not folders[0].startswith("fam/") and not stem.endswith("_"): return None
        base = stem.removesuffix("_")
        count = next((script.frame_count for script in scripts if script.frame_count > 0), MOST_FRAMES)
        images = [first]
        for number in range(1, count):
            frame = self.find(folders, f"{base}_{number}")[0]
            if frame is None: break
            images.append(frame)
        if len(images) < 2: return None
        frame_time = next((script.frame_time for script in scripts if script.frame_time > 0.0), 0.0)
        modes = next((script.modes for script in scripts if script.modes), set())
        if properties and len(properties) >= 8 and not any(script.forces_animation for script in scripts):
            frame_time, modes = decode_animated_texture(properties)
        return TextureAnimation(images, frame_time, modes)

    def find_frames(self, paths: list[tuple[str, str]]) -> list[bpy.types.Image]:
        """The images of a sequence, up to the first one that's missing."""
        images = []
        for folder, stem in paths:
            image = self.find([folder], stem)[0]
            if image is None: break
            images.append(image)
        return images

    def diffuse_pass(self, scripts: list[MaterialScript]) -> MaterialPass | None:
        """The pass that shows the texture, when the scripts replace it."""
        if not any(script.replaces_texture for script in scripts): return None
        return next((found for found in (script.diffuse_pass() for script in scripts) if found), None)

    def forget(self, image: bpy.types.Image) -> None:
        """Remove an image that was only needed while building something else."""
        self.images = {key: entry for key, entry in self.images.items() if entry[0] != image}
        bpy.data.images.remove(image)

    def find_file(self, folders: list[str], stem: str, extensions: tuple) -> tuple[str, bytes] | None:
        for extension in extensions:
            for folder in folders:
                relative = f"{folder}/{stem}{extension}"
                data = self.locator.read(relative)
                if data is not None: return relative, data
        return None

    def load_script(self, relative: str, depth: int = 0) -> list[MaterialScript]:
        """A material script and the ones it includes (paths relative to its folder), the file itself first."""
        data = self.locator.read(relative)
        if data is None or depth > 4: return []
        script = MaterialScript(data.decode("latin-1"))
        scripts = [script]
        for include in script.includes:
            scripts += self.load_script(posixpath.normpath(posixpath.join(posixpath.dirname(relative), include.replace("\\", "/"))), depth + 1)
        return scripts

    def find_through_script(self, folders: list[str], stem: str) -> tuple:
        """The texture a material script beside the texture points the game at (the remaster's replacements of the family
        textures live under fam/_ND/), and the script's terrain scale. ((relative path, bytes) or None, (w, h) or None)."""
        for folder in folders:
            scripts = self.load_script(f"{folder}/{stem}.mtl")
            if not scripts: continue
            terrain_scale = next((s.terrain_scale for s in scripts if s.terrain_scale), None)
            diffuse = self.diffuse_pass(scripts)
            texture = diffuse.texture if diffuse else None
            if diffuse and not diffuse.shaded: self.unshaded.add(stem.lower())
            if texture is None or texture.upper() == "$TEXTURE": return self.find_file([folder], stem, TEXTURE_EXTENSIONS), terrain_scale
            texture = texture.replace("\\", "/")
            return self.find_file([posixpath.dirname(texture)], posixpath.basename(texture), TEXTURE_EXTENSIONS), terrain_scale
        return None, None

    def make_image(self, stem: str, relative: str, data: bytes, original_size) -> tuple:
        """A Blender image from the file's bytes."""
        decoded = decode_image(data, self.zero_transparent)
        if decoded is not None:
            image = bpy.data.images.new(stem, decoded.width, decoded.height, alpha=True)
            row = decoded.width * 4
            flipped = b"".join(decoded.rgba[y * row:(y + 1) * row] for y in range(decoded.height - 1, -1, -1))
            image.pixels.foreach_set([b / 255.0 for b in flipped])
            image.pack()
            image["dark_source"] = relative
            print(f"Texture: {relative} ({decoded.width}x{decoded.height})")
            return image, decoded.has_transparency, original_size or (decoded.width, decoded.height)
        repaired = repair_dds(data)
        loose = self.locator.find_loose(relative) if repaired is data else None
        if loose:
            image = bpy.data.images.load(loose, check_existing=True)
        else:
            handle, path = tempfile.mkstemp(suffix=os.path.splitext(relative)[1])
            with os.fdopen(handle, "wb") as out: out.write(repaired)
            try:
                image = bpy.data.images.load(path)
                image.pack()
                image.filepath = ""
            finally:
                try: os.remove(path)
                except OSError: pass
        image.name = stem
        image["dark_source"] = relative
        size = original_size or (tuple(image.size) if image.size[0] else None)
        print(f"Texture: {relative}")
        return image, False, size

    def material(self, name: str, image, has_transparency: bool, color=None, alpha: float = 1.0, self_illumination: float = 0.0,
                 animation: TextureAnimation | None = None) -> bpy.types.Material:
        """A material named after its texture, made once per import."""
        key = f"{name}|{alpha:.3f}|{self_illumination:.3f}"
        material = self.materials.get(key)
        if material: return material
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        if self.assign_material_colors: material.diffuse_color = random_material_color()
        nodes = material.node_tree.nodes
        bsdf = nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Roughness"].default_value = 1.0
            if image is not None:
                texture = nodes.new("ShaderNodeTexImage")
                texture.image = image
                texture.location = (-400, 300)
                texture = play_frames(material, texture, animation) if animation else texture
                material.node_tree.links.new(texture.outputs["Color"], bsdf.inputs["Base Color"])
                if has_transparency:
                    material.node_tree.links.new(texture.outputs["Alpha"], bsdf.inputs["Alpha"])
                    set_material_alpha_clip(material)
                if self_illumination > 0.0:
                    material.node_tree.links.new(texture.outputs["Color"], bsdf.inputs["Emission Color"])
                    bsdf.inputs["Emission Strength"].default_value = self_illumination
            elif color is not None:
                bsdf.inputs["Base Color"].default_value = (*color, 1.0)
                material.diffuse_color = (*color, 1.0)
            if alpha < 1.0:
                alpha_input = bsdf.inputs["Alpha"]
                if alpha_input.is_linked:
                    # A cut-out texture and a material alpha: both apply.
                    multiply = nodes.new("ShaderNodeMath")
                    multiply.operation = 'MULTIPLY'
                    multiply.location = (-150, 0)
                    material.node_tree.links.new(alpha_input.links[0].from_socket, multiply.inputs[0])
                    multiply.inputs[1].default_value = alpha
                    material.node_tree.links.new(multiply.outputs[0], alpha_input)
                else:
                    alpha_input.default_value = alpha
                set_material_alpha_blend(material)
        if name.replace("\\", "/").split("/")[-1].lower() in self.unshaded: material["dark_unshaded"] = True
        material.dark.texture = name
        material.dark.translucency = 1.0 - alpha
        material.dark.self_illumination = self_illumination
        self.materials[key] = material
        return material

# ------------------------------------------------------------------------------------------
# ANIMATED TEXTURES
# ------------------------------------------------------------------------------------------

def play_frames(material: bpy.types.Material, texture: bpy.types.Node, animation: TextureAnimation) -> bpy.types.Node:
    """Put a node behind the material's texture that shows the frames in turn; it has the texture node's outputs."""
    group = bpy.data.node_groups.new(f"{FRAMES_GROUP} {material.name}", 'ShaderNodeTree')
    for name, kind in (("Color", 'NodeSocketColor'), ("Alpha", 'NodeSocketFloat')):
        group.interface.new_socket(name, in_out='INPUT', socket_type=kind)
        group.interface.new_socket(name, in_out='OUTPUT', socket_type=kind)
    build = NodeBuilder(group)
    build.section(f"1. Time: {animation.frame_time * 1000:.0f} ms per frame", 0, 0)
    frame = current_frame(build, len(animation.images), animation.frame_time, animation.modes)
    build.section("2. The frame of the moment", 1, 0)
    colors, alphas = [build.given("Color")], [build.given("Alpha")]
    for number, image in enumerate(animation.images[1:], 1):
        node = build.new("ShaderNodeTexImage")
        node.image, node.label = image, f"Frame {number}"
        colors.append(node.outputs["Color"])
        alphas.append(node.outputs["Alpha"])
    color, alpha = pick_frame(build, frame, colors), pick_frame(build, frame, alphas)
    output = build.new("NodeGroupOutput")
    build.connect(color, output.inputs["Color"])
    build.connect(alpha, output.inputs["Alpha"])
    build.layout()
    node = material.node_tree.nodes.new("ShaderNodeGroup")
    node.node_tree, node.name, node.label = group, FRAMES_GROUP, "Frames"
    node.location = (-150, 450)
    for name in ("Color", "Alpha"): material.node_tree.links.new(texture.outputs[name], node.inputs[name])
    return node
