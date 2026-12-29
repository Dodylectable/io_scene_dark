# ==========================================================================================
#   LEVELS (*.mis, *.cow)
#       Builds a mission: the world geometry from its cells (with the lightmaps the editor baked,
#       the sky and the water), and every placed object of the mission sorted into subcollections
#       by what its archetype descends from (characters, loot, lights, doors, objects, markers).
#       Each object model is built once into an excluded library collection and placed through
#       collection-instance empties, so a mission's hundreds of candles cost one candle.
#       Creatures are copied out of the library instead (objects sharing the mesh and armature
#       data), so every placed creature has its own rig to pose.
#       Objects with a Light or AnimLight property also get a Blender light.
#
#       <mission>                    top collection, holding <mission>_Root (orientation + scale)
#         <mission>_World            the cells' rendered polygons, one mesh, a material per texture,
#                                    UV maps "UVMap" (textures) and "Lightmap" (the packed lightmap atlas)
#         <mission>_Water            the water and lava surfaces, two faces each (seen from above and from below); see water_handler
#         <mission>_Sky              the sky polygons, which show the mission's sky by view direction
#         <mission>_Characters / _Loot / _Lights / _Doors / _Objects / _Markers
#         <mission>_Blender_Lights   Blender lights for the objects that have a game light; hidden with Game Lighting, which
#                                    doesn't need them (hundreds of shadowed lights only slow the viewport down)
#         <mission>_Effects          flames, smoke, steam, sparks, etc.: empties that show one of the effect sources
#         <mission>_Effect_Sources   the objects with the particle modifiers, one for all equal effects (see effects_handler; its eye off)
#         <mission>_Hidden           objects the game doesn't show when the mission starts: what is inside a chest or a
#                                    pocket, what a script brings in later (its eye off)
#         <mission>_Decorations      the remaster's own set dressing, which isn't in the mission file
#         <mission>_Models           the library the placements instance (excluded from the view layer)
#
#   Lights: the light sits at the model's light-source attachment point (scaled with the object), plus the light's own
#   offset, both turned by the object's facing. A spotlight shines down the object's -Z, or from the first light-source
#   point towards the second when the model has both. Inner and outer cone angles are half-angles in degrees.
#   Blender power = brightness * Light Power (the engine's falloff isn't Blender's, so this is a starting point only).
# ==========================================================================================

import bmesh, bpy, math, os, traceback
import numpy as np
from mathutils import Euler, Matrix, Vector
from ..dark_common import FEET_TO_METERS, ResourceLocator, light_hue_to_rgb
from ..data_format_parsers.dark_decorations import parse_archetype_models, parse_decorations
from ..data_format_parsers.dark_sky import NewSky
from ..data_format_parsers.dark_tagfile import (ANIM_LIGHT_MODES, Attachment, SKY_MODE_STARS, SKY_MODE_TEXTURES, TagFile, ObjectDatabase, TextureArchetypes, decode_ambient,
                                                decode_anim_light, decode_attachment, decode_extra_light, decode_family, decode_i32, decode_light,
                                                decode_light_color, decode_name16, decode_palette_name, decode_position, decode_sunlight,
                                                decode_texture_list, decode_u32, decode_vec3)
from ..data_format_parsers.dark_particles import ParticleGroup, ParticleLaunch
from ..data_format_parsers.dark_water import TEXELS_PER_UNIT, read_water_flows
from ..data_format_parsers.dark_worldrep import (POLYGON_WATER_SURFACE, TEXTURE_SKY, TEXTURE_WATER_IN, TEXTURE_WATER_OUT, WorldCell, WorldPolygon, WorldRep, find_world_chunk)
from ..data_format_parsers.dark_lgmd import LGMDModel
from ..data_format_parsers.dark_lgmm import LGMMMesh
from ..utilities import (add_material, collapse_outliner_after_import, create_space_root, exclude_collection, fail_import, get_or_create_collection,
                         hide_collection, invert_uv_map, reverse_vector, warn_import)
from .effects_handler import EffectLibrary, allow_deep_transparency
from .lighting_handler import ObjectLighting, light_object_material, light_world_material, use_game_view
from .model_handler import FORWARD_TO_BLENDER, FaceFilter, build_creature, build_object_model, find_cal
from .sky_handler import build_sky
from .texture_handler import TextureCache
from .water_handler import WATER_FAMILIES, WaterLibrary

# ------------------------------------------------------------------------------------------
# CATEGORIES
# ------------------------------------------------------------------------------------------

CATEGORY_ANCESTORS = (
    ("Characters", ("creature", "monsters", "animals", "avatar")),
    ("Loot", ("treasure", "isloot", "loot", "goodies")),
    ("Lights", ("lights", "hacklight")),
    ("Doors", ("door", "doors")),
    ("Markers", ("fnord", "marker", "traptrig", "traps", "sound", "sfx", "base room", "schema", "stimulus", "flow group", "texture", "metaproperty")),
)
"""Subcollection by archetype ancestor name (Thief's and System Shock 2's trees), checked in this order; anything else is an Object."""

CATEGORIES = ("Characters", "Loot", "Lights", "Doors", "Objects", "Markers")

RENDER_TYPE_NOT_RENDERED, RENDER_TYPE_UNLIT, RENDER_TYPE_EDITOR_ONLY = 1, 2, 3

CARRIED_PROPERTIES = {-1: "BeltLink", -3: "AltLink"}
"""Contains link type -> the creature's property that says where it carries the item: on the belt (keys, purses) or in the second
place (an archer's quiver, something in the left hand). Items of any other type are inside their container and not drawn. The
weapons creatures fight with are part of their mesh."""

PARTICLE_MODELS = ("fx_particle", "fx_particles")
"""Model names that stand for a particle effect (flames, smoke, etc.); there's no model file behind them."""

LINK_NAME_LENGTH = 9
"""Chunk tags hold 11 characters, "L$" included, so longer link names are cut off."""

DECORATION_FILE = "sq_scripts/content/decorations/{}.decoproject"
DECORATION_ARCHETYPES = "dbmods/ND-decorations.dml"

VHOT_LIGHT_SOURCE, VHOT_LIGHT_SOURCE_2 = 1, 8
"""Model attachment points: where an object's light shines from, and the point a spotlight aims at."""

def categorize(db: ObjectDatabase, obj: int) -> str:
    names = [db.names.get(a, "").lower() for a in db.ancestors(obj)]
    for category, keys in CATEGORY_ANCESTORS:
        if any(name in keys or (category == "Doors" and "door" in name) for name in names): return category
    return "Objects"

# ------------------------------------------------------------------------------------------
# LIGHTMAPS
# ------------------------------------------------------------------------------------------

def decode_lightmap(data: bytes, width: int, height: int, texel_bytes: int) -> np.ndarray:
    """A lightmap as (height, width, 3) floats 0 -> 1: 8-bit gray, 16-bit with red in bits 0-4, green 5-9, blue 10-14, or
    32-bit R, G, B, unused."""
    if texel_bytes == 1:
        gray = np.frombuffer(data, dtype=np.uint8).reshape(height, width).astype(np.float32) / 255.0
        return np.repeat(gray[:, :, None], 3, axis=2)
    if texel_bytes == 2:
        value = np.frombuffer(data, dtype="<u2").reshape(height, width)
        return np.stack(((value & 31), (value >> 5) & 31, (value >> 10) & 31), axis=2).astype(np.float32) / 31.0
    return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 4)[:, :, :3].astype(np.float32) / 255.0

def pack_rectangles(sizes: list[tuple[int, int]]) -> tuple[list[tuple[int, int]], int, int]:
    """Shelf packing, tallest first: (x, y) per size and the atlas (width, height)."""
    area = sum(w * h for w, h in sizes)
    widest = max((w for w, _ in sizes), default=1)
    width = 256
    while width * width < area * 1.2 or width < widest: width *= 2
    order = sorted(range(len(sizes)), key=lambda i: -sizes[i][1])
    places: list[tuple[int, int]] = [(0, 0)] * len(sizes)
    x = y = shelf = 0
    for i in order:
        w, h = sizes[i]
        if x + w > width:
            x, y = 0, y + shelf
            shelf = 0
        places[i] = (x, y)
        x += w
        shelf = max(shelf, h)
    height = y + shelf
    height += (-height) % 4
    return places, width, max(height, 4)

def light_polygon(polygon: WorldPolygon, texel_bytes: int, anim_factors: dict[int, float]) -> np.ndarray:
    """A polygon's light as the game shows it: the static lightmap plus each animated light's layer at that light's current
    brightness."""
    _, _, width, height = polygon.lightmap
    light = decode_lightmap(polygon.lightmap_data, width, height, texel_bytes)
    for index, data in polygon.animated_layers:
        factor = anim_factors.get(index, 1.0)
        if factor > 0.0: light = light + decode_lightmap(data, width, height, texel_bytes) * factor
    return np.minimum(light, 1.0)

def build_lightmap_atlas(name: str, lightmaps: list[np.ndarray]) -> tuple[bpy.types.Image, list[tuple[int, int]], int, int]:
    """Every lightmap in one image, each with a one-texel border copied from its edge so filtering doesn't bleed. Returns
    the image and each lightmap's first texel (x, y) in it."""
    places, width, height = pack_rectangles([(light.shape[1] + 2, light.shape[0] + 2) for light in lightmaps])
    atlas = np.zeros((height, width, 4), dtype=np.float32)
    atlas[:, :, 3] = 1.0
    for light, (x, y) in zip(lightmaps, places):
        atlas[y:y + light.shape[0] + 2, x:x + light.shape[1] + 2, :3] = np.pad(light, ((1, 1), (1, 1), (0, 0)), mode="edge")
    image = bpy.data.images.new(f"{name}_Lightmap", width, height, alpha=False)
    image.pixels.foreach_set(atlas.ravel())
    image.pack()
    print(f"Lightmap Count: {len(lightmaps)} (atlas {width}x{height})")
    return image, [(x + 1, y + 1) for x, y in places], width, height

# ------------------------------------------------------------------------------------------
# WORLD
# ------------------------------------------------------------------------------------------

def build_world(world: WorldRep, textures_list: list[tuple[str, str]], textures: TextureCache, name: str, collection: bpy.types.Collection,
                archetypes: TextureArchetypes, water_name: str, water: WaterLibrary, sky_material: bpy.types.Material, lightmaps: bool, game_lighting: bool,
                anim_factors: dict[int, float]) -> dict[str, bpy.types.Object]:
    """One mesh of every rendered polygon, without the sky and water polygons, which get a mesh each ("World", "Sky", "Water"). Polygons wind
    clockwise about their plane, whose normal faces into the cell, so they are reversed to face into the room in Blender."""
    vertices, faces, loop_uvs, face_textures = [], [], [], []
    face_lightmaps: list[int] = []
    loop_lightmap_texels: list[tuple[float, float]] = []
    lightmap_list: list[np.ndarray] = []
    texel_sizes: dict[int | tuple[str, int, int], tuple] = {}
    materials: dict[int | tuple[str, int, int], bpy.types.Material] = {}
    """By texture number, or by surface for water."""
    water_surfaces: list[tuple[str, int, int]] = []
    """Texture, flow group and projection axis of each kind of water; their materials are made last, they need the lightmap atlas."""

    def water_surface(cell: WorldCell, polygon: WorldPolygon) -> tuple[str, int, int]:
        """What a water polygon's material depends on."""
        if polygon.texture < TEXTURE_WATER_IN: texture = textures_list[polygon.texture][1]
        else: texture = f"{water_name}{'in' if polygon.texture == TEXTURE_WATER_IN else 'out'}"
        flow = water.flow(polygon.motion)
        surface = (texture, polygon.motion, flow.projection_axis(cell.planes[polygon.plane][0])) if flow else (texture, 0, 0)
        if surface not in water_surfaces:
            water_surfaces.append(surface)
            texel_sizes[surface] = water.texture(texture).size
        return surface

    def texture_material(number: int):
        if number in materials: return materials[number]
        texel_sizes[number] = (64, 64)
        if 0 <= number < len(textures_list) and textures_list[number][1] and number < TEXTURE_WATER_IN:
            family, texture = textures_list[number]
            # Signs and other texts sit in a language folder inside their family (fam/mine/english).
            folders = [f"fam/{family}", f"fam/{family}/english", "fam"] if family else ["fam"]
            image, transparent, size = textures.find(folders, texture)
            label = f"{family}/{texture}" if family else texture
            animation = textures.find_animation(folders, texture, archetypes.lookup(family, texture, "AnimTex"))
            materials[number] = textures.material(label, image, transparent, animation=animation)
            texel_sizes[number] = size or (64, 64)
        elif number == TEXTURE_SKY: materials[number] = sky_material
        else:
            materials[number] = textures.material(f"Texture{number}", None, False, color=(0.5, 0.5, 0.5))
        return materials[number]

    face_filter = FaceFilter()
    for cell in world.cells:
        base = len(vertices)
        vertices.extend(cell.vertices)
        for polygon in cell.polygons:
            if not polygon.rendered or not face_filter.keep([base + i for i in polygon.indices]): continue
            wet = is_water_surface(polygon, textures_list)
            number = water_surface(cell, polygon) if wet else polygon.texture
            if not wet: texture_material(number)
            width, height = texel_sizes[number]
            order = list(reverse_vector(range(len(polygon.indices))))
            faces.append([base + polygon.indices[k] for k in order])
            flow = water.flow(polygon.motion) if wet else None
            if flow:
                places = [flow.place(cell.vertices[polygon.indices[k]], number[2]) for k in order]
                loop_uvs.extend((x * TEXELS_PER_UNIT / width, y * TEXELS_PER_UNIT / height) for x, y in places)
            else:
                uvs = world.polygon_uvs(cell, polygon)
                # The coordinates count 64-texel units; a texture repeats every width / 64 of them.
                loop_uvs.extend(invert_uv_map((uvs[k][0] * 64.0 / width, uvs[k][1] * 64.0 / height)) for k in order)
            face_textures.append(number)
            if lightmaps and polygon.lightmap is not None and polygon.texture != TEXTURE_SKY:
                face_lightmaps.append(len(lightmap_list))
                lightmap_list.append(light_polygon(polygon, world.lightmap_bytes, anim_factors))
                texels = world.polygon_lightmap_texels(cell, polygon)
                loop_lightmap_texels.extend(texels[k] for k in order)
            else:
                face_lightmaps.append(-1)
                loop_lightmap_texels.extend((0.0, 0.0) for _ in order)
    if not faces: return {}
    mesh = bpy.data.meshes.new(f"{name}_World")
    mesh.from_pydata(vertices, [], faces)
    # validate() drops a few faces (degenerate water and sky polygons); each face remembers which polygon it came from, so
    # the per-face data below stays with its face.
    source = mesh.attributes.new("dark_source_face", 'INT', 'FACE')
    source.data.foreach_set("value", list(range(len(faces))))
    mesh.validate(clean_customdata=False)
    sources = [0] * len(mesh.polygons)
    mesh.attributes["dark_source_face"].data.foreach_get("value", sources)
    mesh.attributes.remove(mesh.attributes["dark_source_face"])
    first_loop = []
    count = 0
    for face in faces:
        first_loop.append(count)
        count += len(face)
    obj = bpy.data.objects.new(f"{name}_World", mesh)
    collection.objects.link(obj)
    layer = mesh.uv_layers.new(name="UVMap")
    for polygon, face in zip(mesh.polygons, sources):
        for j, loop in enumerate(polygon.loop_indices): layer.data[loop].uv = loop_uvs[first_loop[face] + j]
    image = None
    if lightmap_list:
        image, origins, atlas_width, atlas_height = build_lightmap_atlas(name, lightmap_list)
        lightmap_layer = mesh.uv_layers.new(name="Lightmap")
        for polygon, face in zip(mesh.polygons, sources):
            lightmap = face_lightmaps[face]
            if lightmap < 0:
                # A new UV map starts as a copy of the active one; sky faces have no lightmap.
                for loop in polygon.loop_indices: lightmap_layer.data[loop].uv = (0.0, 0.0)
                continue
            ox, oy = origins[lightmap]
            for j, loop in enumerate(polygon.loop_indices):
                x, y = loop_lightmap_texels[first_loop[face] + j]
                # +0.5: the parser's 0 is the first texel's center.
                lightmap_layer.data[loop].uv = ((ox + x + 0.5) / atlas_width, (oy + y + 0.5) / atlas_height)
        mesh.uv_layers.active = layer
        layer.active_render = True
        for number, material in materials.items():
            if number != TEXTURE_SKY: light_world_material(material, image, world.light_factor, game_lighting)
    for surface in water_surfaces:
        materials[surface] = water.material(*surface, image, world.light_factor, world.extended, game_lighting)
    slots = {number: add_material(material, obj) for number, material in materials.items()}
    for polygon, face in zip(mesh.polygons, sources): polygon.material_index = slots[face_textures[face]]
    # The sky polygons get an object of their own, so the sky can be hidden to look into the level from outside. So does the water,
    # whose two sides share their corners: merging the corners would throw one side away. The other cells don't share vertices;
    # merging them keeps the walls in one piece.
    kinds = {slot: "Sky" if number == TEXTURE_SKY else "Water" if number in water_surfaces else "World" for number, slot in slots.items()}
    used = {kinds[polygon.material_index] for polygon in mesh.polygons}
    objects = {"World": obj}
    for kind in ("Sky", "Water"):
        if kind not in used: continue
        part_mesh = mesh.copy()
        part_mesh.name = f"{name}_{kind}"
        objects[kind] = bpy.data.objects.new(f"{name}_{kind}", part_mesh)
    for kind, part in objects.items():
        bm = bmesh.new()
        bm.from_mesh(part.data)
        bmesh.ops.delete(bm, geom=[face for face in bm.faces if kinds[face.material_index] != kind], context='FACES')
        if kind != "Water": bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.001)
        bm.to_mesh(part.data)
        bm.free()
        keep_used_materials(part.data)
    if "Sky" in objects and "Lightmap" in objects["Sky"].data.uv_layers:
        objects["Sky"].data.uv_layers.remove(objects["Sky"].data.uv_layers["Lightmap"])
    if "Water" in objects: collection.objects.link(objects["Water"])
    print(f"Cell Count: {len(world.cells)}")
    print(f"Polygon Count: {len(faces)}")
    print(f"Texture Count: {len(materials)}")
    return objects

def is_water_surface(polygon: WorldPolygon, textures_list: list[tuple[str, str]]) -> bool:
    """Whether a polygon is a water surface: the mission's own water, or one of the textures a flow group brought in."""
    if polygon.texture in (TEXTURE_WATER_IN, TEXTURE_WATER_OUT): return True
    if not polygon.flags & POLYGON_WATER_SURFACE or not 0 <= polygon.texture < min(len(textures_list), TEXTURE_WATER_IN): return False
    return textures_list[polygon.texture][0].lower() in WATER_FAMILIES

def keep_used_materials(mesh: bpy.types.Mesh) -> None:
    """Drop the material slots no face uses."""
    used = {polygon.material_index for polygon in mesh.polygons}
    # Removing a slot moves the later slots' faces along.
    for slot in reversed(range(len(mesh.materials))):
        if slot not in used: mesh.materials.pop(index=slot)

def shadow_casters(world: WorldRep, textures_list: list[tuple[str, str]]) -> tuple[list, list]:
    """The walls that block an object's light: (vertices, faces) without the sky and the water."""
    vertices, faces = [], []
    for cell in world.cells:
        base = len(vertices)
        vertices.extend(cell.vertices)
        faces.extend([base + i for i in polygon.indices] for polygon in cell.polygons
                     if polygon.rendered and polygon.texture != TEXTURE_SKY and not is_water_surface(polygon, textures_list) and len(polygon.indices) > 2)
    return vertices, faces

# ------------------------------------------------------------------------------------------
# OBJECTS
# ------------------------------------------------------------------------------------------

class ModelLibrary:
    """Each model built once into the library collection, for placements to instance (object models) or copy (creatures)."""
    def __init__(self, locator: ResourceLocator, textures: TextureCache, library: bpy.types.Collection, use_remaster: bool, use_custom_normals: bool):
        self.locator = locator
        self.textures = textures
        self.library = library
        self.use_remaster = use_remaster
        self.use_custom_normals = use_custom_normals
        self.collections: dict[str, bpy.types.Collection | None] = {}
        self.missing: list[str] = []
        self.creatures: set[str] = set()
        """Models that are creatures (copied per placement, each with its own rig)."""
        self.vhots: dict[str, dict[int, tuple]] = {}
        """Model -> attachment point id -> position (object models)."""

    def get(self, model: str) -> bpy.types.Collection | None:
        key = model.lower()
        if key in self.collections: return self.collections[key]
        collection = None
        for folder in ("obj", "mesh"):
            data = self.locator.read(f"{folder}/{model}.bin")
            if data is None: continue
            collection = bpy.data.collections.new(f"MODEL_{model}")
            self.library.children.link(collection)
            try:
                if data[:4] == b"LGMD":
                    lgmd = LGMDModel(data)
                    self.vhots[key] = {vhot_id: position for vhot_id, position in lgmd.vhots}
                    build_object_model(lgmd, model, self.textures, collection, self.use_custom_normals)
                elif data[:4] == b"LGMM":
                    cal = find_cal(self.locator, f"mesh/{model}.bin")
                    # Building the armature needs edit mode, which needs the objects in the view layer: build in the
                    # scene, then move into the (excluded) library.
                    self.library.children.unlink(collection)
                    bpy.context.scene.collection.children.link(collection)
                    try: build_creature(LGMMMesh(data), cal, model, self.textures, collection, self.use_remaster, True, self.use_custom_normals)
                    finally:
                        bpy.context.scene.collection.children.unlink(collection)
                        self.library.children.link(collection)
                    self.creatures.add(key)
                else: raise ValueError("unknown model format")
            except Exception as error:
                warn_import(f"The model {model} failed: {error}")
            break
        if collection is None and key not in PARTICLE_MODELS: self.missing.append(model)
        self.collections[key] = collection
        return collection

def copy_creature(source: bpy.types.Collection, label: str, parent: bpy.types.Object, collection: bpy.types.Collection) -> list[bpy.types.Object]:
    """Copies of a library creature's objects (sharing their mesh and armature data) under a placement, so each placed
    creature has its own pose; armature modifiers are pointed at the copied rig."""
    copies: dict[bpy.types.Object, bpy.types.Object] = {}
    def copy(obj, new_parent):
        duplicate = obj.copy()
        duplicate.name = f"{label}_Rig" if obj.type == 'ARMATURE' else label
        # Bones drawn over the walls would clutter the whole level.
        duplicate.show_in_front = False
        collection.objects.link(duplicate)
        duplicate.parent = new_parent
        copies[obj] = duplicate
        for child in obj.children: copy(child, duplicate)
    for obj in source.objects:
        if obj.parent is None: copy(obj, parent)
    for duplicate in copies.values():
        for modifier in duplicate.modifiers:
            if modifier.type == 'ARMATURE' and modifier.object in copies: modifier.object = copies[modifier.object]
    return list(copies.values())

def build_lights(db: ObjectDatabase, obj_id: int, label: str, location, angles, scale, vhots: dict[int, tuple], colored: bool,
                 light_power: float, distance_scale: float, root: bpy.types.Object, collection: bpy.types.Collection) -> int:
    """The Blender light(s) of an object with a Light or AnimLight property. Returns how many were made."""
    anim_raw, light_raw = db.lookup(obj_id, "AnimLight"), db.lookup(obj_id, "Light")
    if anim_raw is None and light_raw is None: return 0
    light = decode_anim_light(anim_raw) if anim_raw is not None else decode_light(light_raw)
    rotation = Euler(angles, 'XYZ').to_matrix()
    position = Vector(location)
    source = vhots.get(VHOT_LIGHT_SOURCE, (0.0, 0.0, 0.0))
    relative = position + rotation @ Vector(tuple(source[i] * scale[i] for i in range(3)))
    point = relative + rotation @ Vector(light.offset)
    color = (1.0, 1.0, 1.0)
    color_raw = db.lookup(obj_id, "LightColor")
    hue = saturation = 0.0
    if color_raw is not None:
        hue, saturation = decode_light_color(color_raw)
        # Thief and Thief Gold light in gray (8-bit lightmaps); the color counts from Thief II and System Shock 2 on.
        if colored: color = light_hue_to_rgb(hue, saturation)
    spot_raw = db.lookup(obj_id, "SpotAmb")
    spot_and_ambient = spot_raw is not None
    if spot_raw is None: spot_raw = db.lookup(obj_id, "Spotlight")
    spot = decode_vec3(spot_raw) if spot_raw is not None else None

    def make(kind: str, brightness: float, suffix: str) -> None:
        data = bpy.data.lights.new(f"{label}{suffix}", kind)
        data.color = color
        data.energy = max(brightness, 0.0) * light_power
        if light.radius > 0.0:
            data.use_custom_distance = True
            data.cutoff_distance = light.radius * distance_scale
        props = data.dark
        props.brightness, props.radius, props.inner_radius = brightness, light.radius, light.inner_radius
        props.animated, props.inactive = light.animated, light.inactive
        props.mode = ANIM_LIGHT_MODES[light.mode] if light.animated and 0 <= light.mode < len(ANIM_LIGHT_MODES) else ""
        props.min_brightness, props.max_brightness = light.min_brightness, light.max_brightness
        props.time_rising_ms, props.time_falling_ms = light.time_rising_ms, light.time_falling_ms
        props.hue, props.saturation = hue, saturation
        orientation = rotation
        if kind == 'SPOT':
            inner, outer = spot[0], spot[1]
            data.spot_size = math.radians(min(max(2.0 * outer, 1.0), 180.0))
            data.spot_blend = 0.0 if outer <= 0.0 else min(max(1.0 - inner / outer, 0.0), 1.0)
            props.spot_inner, props.spot_outer = inner, outer
            aim = vhots.get(VHOT_LIGHT_SOURCE_2)
            if aim is not None:
                target = position + rotation @ Vector(tuple(aim[i] * scale[i] for i in range(3)))
                direction = target - relative
                if direction.length > 1e-6: orientation = direction.normalized().to_track_quat('-Z', 'Y').to_matrix()
        obj = bpy.data.objects.new(f"{label}{suffix}", data)
        obj.matrix_basis = Matrix.Translation(point) @ orientation.to_4x4()
        obj.parent = root
        obj.dark.object_id = obj_id
        obj.dark.category = "Lights"
        collection.objects.link(obj)

    if spot is not None:
        make('SPOT', spot[2] if spot_and_ambient else light.brightness, "_Light")
        # A spotlight-and-ambient light also lights its surroundings with its own brightness.
        if spot_and_ambient: make('POINT', light.brightness, "_Ambient")
        return 2 if spot_and_ambient else 1
    make('POINT', light.brightness, "_Light")
    return 1

def out_of_world(db: ObjectDatabase, mission: TagFile) -> set[int]:
    """The objects the game doesn't show when the mission starts: stored out of the world (HasRefs 0: things an emitter or a script
    brings in later), and the particle effects attached to them."""
    hidden = {obj for obj, raw in db.property_table("HasRefs").items() if obj > 0 and decode_u32(raw) == 0}
    attached = [(source, destination) for _, source, destination, _ in mission.links("ParticleAttachement"[:LINK_NAME_LENGTH])]
    count = -1
    while count != len(hidden): # an effect can be attached to another effect
        count = len(hidden)
        hidden.update(source for source, destination in attached if destination in hidden)
    return hidden

def carried_items(mission: TagFile) -> dict[int, tuple[int, str]]:
    """Item -> (creature, property that places it) of everything creatures carry in plain sight. A creature shows one item
    per place."""
    types = mission.link_data("Contains")
    places: dict[tuple[int, str], int] = {}
    for link, creature, item, _ in mission.links("Contains"):
        raw = types.get(link)
        name = CARRIED_PROPERTIES.get(decode_i32(raw)) if raw else None
        if name and creature > 0: places[creature, name] = item
    return {item: place for place, item in places.items()}

def animated_light_factors(db: ObjectDatabase) -> dict[int, float]:
    """Light table entry -> brightness (0 to 1) of every animated light, as the mission starts."""
    factors = {}
    for obj_id, raw in db.property_table("AnimLight").items():
        if obj_id <= 0: continue
        light = decode_anim_light(raw)
        if light.light_index >= 0 and light.max_brightness > 0.0:
            factors[light.light_index] = min(max(light.current_brightness / light.max_brightness, 0.0), 1.0)
    return factors

class ObjectPlacer:
    """Places models: the empty that instances a library model, or a creature's own copy, with the light it gets."""
    def __init__(self, models: ModelLibrary, root: bpy.types.Object, lighting: ObjectLighting | None):
        self.models = models
        self.root = root
        self.lighting = lighting
        self.creature_count = 0

    def place(self, label: str, model: str, instance: bpy.types.Collection | None, location: tuple, angles: tuple, scale: tuple,
              collection: bpy.types.Collection, **light_options) -> bpy.types.Object:
        empty = bpy.data.objects.new(label, None)
        is_creature = instance is not None and model.lower() in self.models.creatures
        if instance is not None and not is_creature:
            empty.instance_type = 'COLLECTION'
            empty.instance_collection = instance
            empty.empty_display_size = 0.1
        else: empty.empty_display_type, empty.empty_display_size = 'PLAIN_AXES', 0.5
        empty.location = location
        empty.rotation_euler = angles
        empty.scale = scale
        empty.parent = self.root
        collection.objects.link(empty)
        lit = [empty]
        if is_creature:
            lit += copy_creature(instance, label, empty, collection)
            self.creature_count += 1
        if self.lighting and instance is not None: self.lighting.apply(lit, location, **light_options)
        return empty

    def attach(self, item: bpy.types.Object, creature: bpy.types.Object, attachment: Attachment) -> bool:
        """Hang a placed item on a creature's joint, so it follows the creature's pose. False when the creature has no such joint
        (the game doesn't draw the item then)."""
        rig = next((child for child in creature.children if child.type == 'ARMATURE'), None)
        bone = next((bone for bone in rig.data.bones if bone.dark.joint_id == attachment.joint), None) if rig else None
        if bone is None: return False
        scale = item.scale.copy()
        item.parent, item.parent_type, item.parent_bone = rig, 'BONE', bone.name
        # Joints have no rotation at rest: the item's own transform stays in the creature's space, whichever way the bone points.
        # Blender hangs bone children on the bone's tail.
        item.matrix_parent_inverse = (bone.matrix_local @ Matrix.Translation((0.0, bone.length, 0.0))).inverted()
        item.location = bone.head_local + Vector(attachment.offset)
        item.rotation_euler = attachment.angles
        item.scale = scale
        return True

def place_decorations(db: ObjectDatabase, locator: ResourceLocator, name: str, placer: ObjectPlacer, top: bpy.types.Collection) -> int:
    """The remaster's set dressing for this mission (see dark_decorations). Returns how many were placed."""
    data = locator.read(DECORATION_FILE.format(name))
    if data is None: return 0
    archetypes = locator.read(DECORATION_ARCHETYPES)
    created = parse_archetype_models(archetypes) if archetypes else {}
    decorations = parse_decorations(data)
    if not decorations: return 0
    collection = get_or_create_collection(f"{name}_Decorations", top)
    placed = 0
    for decoration in decorations:
        model = created.get(decoration.name.lower(), "")
        if not model:
            raw = db.lookup(db.archetype_ids.get(decoration.name.lower(), 0), "ModelName")
            model = decode_name16(raw) if raw else ""
        instance = placer.models.get(model) if model else None
        if instance is None: continue
        empty = placer.place(decoration.name, model, instance, decoration.position, tuple(math.radians(angle) for angle in decoration.facing),
                             decoration.scale, collection)
        empty.dark.archetype, empty.dark.model, empty.dark.category = decoration.name, model, "Decorations"
        placed += 1
    return placed

def import_level(operator, context, file_path: str, blender_orientation: bool = True, scale: float = FEET_TO_METERS, light_power: float = 1.0,
                 import_world: bool = True, import_lightmaps: bool = True, game_lighting: bool = True, import_objects: bool = True,
                 import_lights: bool = True, import_effects: bool = True, use_custom_normals: bool = False, assign_material_colors: bool = True,
                 zero_transparent: bool = True, use_remaster: bool = True, game_folder: str = "") -> set[str]:
    """Import a mission: world geometry and placed objects."""
    print(f"\nIMPORTING LEVEL: {file_path}...\n")
    name = os.path.splitext(os.path.basename(file_path))[0]
    with open(file_path, "rb") as handle: data = handle.read()
    try: mission = TagFile(data)
    except ValueError as error: return fail_import(f"{os.path.basename(file_path)}: {error}")
    locator = ResourceLocator(file_path, fallback_roots=[bpy.path.abspath(game_folder)] if game_folder else None)
    textures = TextureCache(locator, zero_transparent, use_remaster, assign_material_colors)
    distance_scale = scale if blender_orientation else 1.0
    try:
        gamesys = None
        gamesys_name = mission.gamesys_name()
        if gamesys_name: locator.use_gamesys(gamesys_name)
        for candidate in ([gamesys_name] if gamesys_name else []) + ["dark.gam", "shock2.gam"]:
            raw = locator.read(candidate)
            if raw:
                gamesys = TagFile(raw)
                print(f"Gamesys: {candidate}")
                break
        if gamesys is None: warn_import("No gamesys found, so the objects only have what the mission itself says. Set the Game Folder to the game's install")
        db = ObjectDatabase(mission, gamesys)

        top = get_or_create_collection(name)
        root = create_space_root(name, top, scale if blender_orientation else 1.0, FORWARD_TO_BLENDER if blender_orientation else 0.0)
        found = find_world_chunk(mission)
        world = WorldRep(found[1], found[0]) if found and (import_world or (import_objects and game_lighting)) else None
        anim_factors = animated_light_factors(db)
        txlist = decode_texture_list(mission.chunk("TXLIST"))[1] if mission.has("TXLIST") else []

        if import_world and world:
            print(f"World Format: {world.tag}")
            sky, water_name = "", ""
            if mission.has("FAMILY"): sky, water_name, _ = decode_family(mission.chunk("FAMILY"))
            sky_mode = decode_i32(mission.chunk("SKYMODE")) if mission.has("SKYMODE") else SKY_MODE_TEXTURES
            sky_material = build_sky(name, sky, sky_mode == SKY_MODE_STARS, NewSky(mission), textures)
            archetypes = TextureArchetypes(db)
            water = WaterLibrary(textures, archetypes, mission.chunk("WATERBANKS"), read_water_flows(mission.chunk("CELL_MOTION")))
            parts = build_world(world, txlist, textures, name, get_or_create_collection(f"{name}_World", top), archetypes, water_name, water, sky_material,
                                import_lightmaps, game_lighting and import_lightmaps, anim_factors)
            for part in parts.values(): part.parent = root
            if "Sky" in parts: get_or_create_collection(f"{name}_Sky", top).objects.link(parts["Sky"])
        elif import_world: warn_import("The file has no compiled world geometry; only its objects are imported")
        world_materials = set(textures.materials.values())

        if import_objects:
            library = get_or_create_collection(f"{name}_Models", top)
            exclude_collection(library)
            models = ModelLibrary(locator, textures, library, use_remaster, use_custom_normals)
            sub = {category: get_or_create_collection(f"{name}_{category}", top) for category in CATEGORIES}
            blender_lights = get_or_create_collection(f"{name}_Blender_Lights", top) if import_lights else None
            render_parameters = mission.chunk("RENDPARAMS")
            lighting = None
            if game_lighting and world:
                sun = decode_sunlight(render_parameters) if render_parameters else None
                lighting = ObjectLighting(world, decode_ambient(render_parameters) if render_parameters else (0.0, 0.0, 0.0),
                                          (Vector(sun[0]), Vector(sun[1])) if sun else None, anim_factors, shadow_casters(world, txlist),
                                          root.rotation_euler.to_matrix())
            placer = ObjectPlacer(models, root, lighting)
            # The object transform is the engine's: scale, then bank about X, pitch about Y, heading about Z (Blender's XYZ
            # Euler), then the location.
            colored = found is not None and found[0] != "WR"
            placed = lights = effect_count = 0
            effects = effects_collection = None
            hidden, carried = out_of_world(db, mission), carried_items(mission)
            hidden_collection = get_or_create_collection(f"{name}_Hidden", top)
            placements: dict[int, bpy.types.Object] = {}
            attached = 0
            # Carried items last: they hang on a creature that has to be there.
            for obj_id, raw in sorted(db.property_table("Position").items(), key=lambda entry: (entry[0] in carried, entry[0])):
                if obj_id <= 0: continue
                location, _, angles = decode_position(raw)
                model_raw = db.lookup(obj_id, "ModelName")
                model = decode_name16(model_raw) if model_raw else ""
                render_type_raw = db.lookup(obj_id, "RenderTyp")
                render_type = decode_u32(render_type_raw) if render_type_raw else 0
                instance = models.get(model) if model and render_type not in (RENDER_TYPE_NOT_RENDERED, RENDER_TYPE_EDITOR_ONLY) else None
                label = db.name(obj_id)
                group_raw = db.lookup(obj_id, "ParticleG") if model.lower() in PARTICLE_MODELS else None
                if group_raw is not None and import_effects:
                    if effects is None:
                        effects = EffectLibrary(textures, decode_palette_name(render_parameters) if render_parameters else "", name, top)
                        effects_collection = get_or_create_collection(f"{name}_Effects", top)
                    launch_raw = db.lookup(obj_id, "PGLaunchI")
                    group = ParticleGroup(group_raw)
                    group.active = group.active and obj_id not in hidden
                    effect = effects.build(label, group, ParticleLaunch(launch_raw) if launch_raw else None, location, angles,
                                           obj_id, root, effects_collection)
                    effect.dark.object_id, effect.dark.archetype = obj_id, db.names.get(db.archetype(obj_id), "")
                    effect.dark.model, effect.dark.category = model, "Effects"
                    effect_count += 1
                    if import_lights:
                        lights += build_lights(db, obj_id, label, location, angles, (1.0, 1.0, 1.0), {}, colored, light_power, distance_scale,
                                               root, blender_lights)
                    continue
                category = categorize(db, obj_id)
                # Markers are hidden: what the game draws doesn't belong there, whatever its archetype is.
                if instance is None and not model: category = "Markers"
                elif instance is not None and category == "Markers": category = "Objects"
                scale_raw = db.lookup(obj_id, "Scale")
                object_scale = decode_vec3(scale_raw) if scale_raw else (1.0, 1.0, 1.0)
                extra_raw = db.lookup(obj_id, "ExtraLight")
                extra, additive = decode_extra_light(extra_raw) if extra_raw else (0.0, True)
                creature_id, carried_property = carried.get(obj_id, (0, ""))
                creature = placements.get(creature_id) if instance is not None and creature_id not in hidden else None
                if creature is not None: location = tuple(creature.location) # the saved position is where the creature last stood
                collection = sub[category]
                if obj_id in hidden and creature is None and category != "Markers": collection = hidden_collection
                empty = placer.place(label, model, instance, location, angles, object_scale, collection,
                                     unlit=render_type == RENDER_TYPE_UNLIT, extra=extra, extra_only=not additive)
                placements[obj_id] = empty
                if creature is not None:
                    if placer.attach(empty, creature, decode_attachment(db.lookup(creature_id, carried_property))): attached += 1
                    else:
                        collection.objects.unlink(empty)
                        hidden_collection.objects.link(empty)
                empty.dark.object_id = obj_id
                empty.dark.archetype = db.names.get(db.archetype(obj_id), "")
                empty.dark.model = model
                empty.dark.category = category
                if import_lights:
                    made = build_lights(db, obj_id, label, location, angles, object_scale, models.vhots.get(model.lower(), {}), colored,
                                        light_power, distance_scale, root, blender_lights)
                    lights += made
                    # A torch's light sits inside its model. The game lets only the level geometry block a light, Blender would let the
                    # torch shut it in. Set on the library's meshes: EEVEE ignores the setting on an instance.
                    if made and instance is not None:
                        for part in instance.all_objects: part.visible_shadow = False
                placed += 1
            decorations = place_decorations(db, locator, name, placer, top) if use_remaster else 0
            if lighting:
                for material in textures.materials.values():
                    if material not in world_materials: light_object_material(material)
            hide_collection(sub["Markers"])
            hide_collection(hidden_collection)
            if blender_lights and lighting: hide_collection(blender_lights)
            exclude_collection(library)
            print(f"Object Count: {placed}")
            print(f"Creature Count: {placer.creature_count}")
            if attached: print(f"Carried Item Count: {attached}")
            if effect_count:
                allow_deep_transparency(context.scene)
                # The sources sit at the origin. Their placements still show, in renders too.
                hide_collection(effects.sources_collection)
                print(f"Effect Count: {effect_count} ({len(effects.sources)} different)")
                if effects.missing: warn_import(f"Effect bitmaps not found: {', '.join(sorted(effects.missing))}")
            if decorations: print(f"Decoration Count: {decorations}")
            print(f"Light Count: {lights}")
            print(f"Model Count: {sum(1 for c in models.collections.values() if c)}")
            if models.missing: warn_import(f"Models not found: {', '.join(sorted(models.missing))}")
        if game_lighting: use_game_view(context.scene)
    except Exception as error:
        traceback.print_exc()
        return fail_import(f"Could not import {os.path.basename(file_path)}: {error}")
    finally:
        locator.close()
    collapse_outliner_after_import()
    print("\nLEVEL BUILDING COMPLETE!")
    return {'FINISHED'}
