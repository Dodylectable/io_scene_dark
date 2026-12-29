# ==========================================================================================
#   MODELS
#       Object models (obj\*.bin): one Blender object per subobject, parented like the game's
#       joint tree, with the subobject's rest transform as its local transform.
#       AI meshes (mesh\*.bin): one mesh bound to an armature. The originals' rigid segments
#       become full weights on their joint, stretchy segments split their weight between the
#       joint and its parent; the remaster's skinned mesh brings its own weights and morphs.
#       A remastered creature file holds both meshes; they go into the collections
#       <name>_Original (its eye off) and <name>_Remastered, each with its own armature.
# ==========================================================================================

import bpy, os
from mathutils import Matrix, Vector
from ..dark_common import FEET_TO_METERS, ResourceLocator, joint_name
from ..data_format_parsers.dark_lgmd import LGMDModel, MATERIAL_COLOR
from ..data_format_parsers.dark_lgmm import LGMMMesh
from ..data_format_parsers.dark_cal import CALSkeleton
from ..utilities import (IS_BLENDER_4_1, add_material, collapse_outliner_after_import, create_space_root, fail_import, get_or_create_collection,
                         hide_collection, invert_uv_map, reverse_vector, warn_import)
from .skeleton_handler import build_armature
from .texture_handler import MESH_TEXTURE_FOLDERS, OBJECT_TEXTURE_FOLDERS, TextureCache

FORWARD_TO_BLENDER = -1.5707963267948966
"""The games face +X; turning -90 degrees about Z puts that on Blender's front (-Y)."""

# ------------------------------------------------------------------------------------------
# SHARED
# ------------------------------------------------------------------------------------------

def is_degenerate(face) -> bool:
    """A face that repeats a corner; Blender would drop it and shift every per-corner array after it."""
    return len(face) < 3 or len(set(face)) != len(face)

class FaceFilter:
    """Skips the faces Blender's validation would drop: degenerate ones and ones over the same vertices as an earlier face
    (the back of a double-sided polygon, which a Blender mesh can't hold), so per-corner and per-face data stay aligned."""
    def __init__(self):
        self.seen = set()

    def keep(self, face) -> bool:
        if is_degenerate(face): return False
        key = frozenset(face)
        if key in self.seen: return False
        self.seen.add(key)
        return True

def make_mesh_object(name: str, vertices: list, faces: list, collection: bpy.types.Collection) -> bpy.types.Object:
    """A mesh object from faces that are already free of degenerate ones (so per-corner data lines up)."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.validate(clean_customdata=False)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj

def set_custom_normals(mesh: bpy.types.Mesh, loop_normals: list, label: str) -> None:
    """The game's own normals per face corner (4.0 needs auto smooth for them to show)."""
    if not IS_BLENDER_4_1: mesh.use_auto_smooth = True
    try: mesh.normals_split_custom_set(loop_normals)
    except (RuntimeError, ValueError) as error: warn_import(f"The normals of {label} were skipped: {error}")

def assign_loop_uvs(mesh: bpy.types.Mesh, loop_uvs: list, name: str = "UVMap") -> None:
    layer = mesh.uv_layers.new(name=name)
    for i, uv in enumerate(loop_uvs): layer.data[i].uv = uv

# ------------------------------------------------------------------------------------------
# OBJECT MODELS
# ------------------------------------------------------------------------------------------

def material_alpha(translucency: float) -> float:
    """Blender alpha of an object model material's first aux float.
    The original games store translucency there (0 opaque, at most 0.99 in every shipped file), while the remaster's own
    models store 1.0 on nearly every material, which reads as opacity. No original material stores 1.0, so 1.0 is taken
    as opaque (how the remaster's renderer reads the float is untraced)."""
    if translucency >= 0.999 or translucency <= 0.0: return 1.0
    return 1.0 - translucency

def object_materials(model: LGMDModel, name: str, textures: TextureCache) -> list:
    """One Blender material per model material (textures looked up in the object texture folders)."""
    out = []
    for index, material in enumerate(model.materials):
        alpha = material_alpha(material.translucency)
        if material.material_type == MATERIAL_COLOR:
            color = tuple(c / 255.0 for c in material.color)
            out.append(textures.material(f"{name}_color{index}", None, False, color=color, alpha=alpha, self_illumination=material.self_illumination))
            continue
        image, transparent, _ = textures.find(OBJECT_TEXTURE_FOLDERS, material.name)
        out.append(textures.material(os.path.splitext(material.name)[0] or f"{name}_mat{index}", image, transparent, alpha=alpha,
                                     self_illumination=material.self_illumination, animation=textures.find_animation(OBJECT_TEXTURE_FOLDERS, material.name)))
    return out

def build_object_model(model: LGMDModel, name: str, textures: TextureCache, collection: bpy.types.Collection,
                       use_custom_normals: bool = False) -> bpy.types.Object:
    """The subobject tree of an object model; returns the root object."""
    materials = object_materials(model, name, textures)
    parents = model.parents()
    by_subobject: dict[int, list] = {}
    for polygon in model.polygons:
        by_subobject.setdefault(model.subobject_of_polygon(polygon), []).append(polygon)
    if not model.subobjects: by_subobject = {0: list(model.polygons)}

    objects = []
    count = max(1, len(model.subobjects))
    for index in range(count):
        subobject = model.subobjects[index] if model.subobjects else None
        polygons = by_subobject.get(index, [])
        label = name if index == 0 else f"{name}_{subobject.name or index}"
        if polygons:
            used = sorted({v for p in polygons for v in p.vertices if v < len(model.vertices)})
            remap = {v: i for i, v in enumerate(used)}
            faces, loop_uvs, loop_normals, face_materials = [], [], [], []
            face_filter = FaceFilter()
            for polygon in polygons:
                if any(v not in remap for v in polygon.vertices) or not face_filter.keep(polygon.vertices): continue
                # Polygons wind clockwise about their plane normal; Blender wants counter-clockwise.
                order = list(reverse_vector(range(len(polygon.vertices))))
                faces.append([remap[polygon.vertices[k]] for k in order])
                for k in order:
                    uv = model.uvs[polygon.uvs[k]] if polygon.uvs and polygon.uvs[k] < len(model.uvs) else (0.0, 0.0)
                    loop_uvs.append(invert_uv_map(uv))
                    light = polygon.lights[k]
                    loop_normals.append(model.lights[light][2] if light < len(model.lights) else model.normals[polygon.normal] if polygon.normal < len(model.normals) else (0.0, 0.0, 1.0))
                face_materials.append(model.polygon_material(polygon))
            obj = make_mesh_object(label, [model.vertices[v] for v in used], faces, collection)
            mesh = obj.data
            assign_loop_uvs(mesh, loop_uvs)
            slots = {}
            for material_index in sorted(set(face_materials)):
                if 0 <= material_index < len(materials): slots[material_index] = add_material(materials[material_index], obj)
            for face, material_index in zip(mesh.polygons, face_materials): face.material_index = slots.get(material_index, 0)
            if not use_custom_normals and len(loop_normals) == len(mesh.loops): set_custom_normals(mesh, loop_normals, label)
        else:
            obj = bpy.data.objects.new(label, None)
            obj.empty_display_size = 0.1
            collection.objects.link(obj)
        if subobject is not None:
            obj.dark.joint_type = subobject.joint_type
            obj.dark.joint_parameter = subobject.joint_parameter
            obj.dark.joint_min, obj.dark.joint_max = subobject.joint_min, subobject.joint_max
        obj.dark.model = model.name or name
        objects.append(obj)

    # Subobject transforms: the three stored vectors are the columns of the rotation, then the offset; the root's matrix is
    # all zeros in the files and stands for no transform.
    for index, obj in enumerate(objects):
        if not model.subobjects: break
        parent = parents[index]
        if parent >= 0:
            subobject = model.subobjects[index]
            c0, c1, c2 = subobject.rotation
            obj.parent = objects[parent]
            obj.matrix_parent_inverse = Matrix.Identity(4)
            obj.matrix_basis = Matrix(((c0[0], c1[0], c2[0], subobject.offset[0]), (c0[1], c1[1], c2[1], subobject.offset[1]),
                                       (c0[2], c1[2], c2[2], subobject.offset[2]), (0.0, 0.0, 0.0, 1.0)))
        elif index > 0:
            obj.parent = objects[0]

    # Vhots (attachment points: a torch's flame, a weapon's grip) belong to the subobject whose vhot range holds them.
    for vhot_index, (vhot_id, position) in enumerate(model.vhots):
        owner = next((i for i, s in enumerate(model.subobjects) if s.vhot_start <= vhot_index < s.vhot_start + s.vhot_count), 0)
        empty = bpy.data.objects.new(f"{name}_vhot{vhot_id}", None)
        empty.empty_display_type, empty.empty_display_size = 'SPHERE', 0.05
        empty.location = position
        empty.parent = objects[owner]
        empty["dark_vhot"] = vhot_id
        collection.objects.link(empty)
    return objects[0]

# ------------------------------------------------------------------------------------------
# AI MESHES
# ------------------------------------------------------------------------------------------

def mesh_material(textures: TextureCache, name: str, fallback: str):
    image, transparent, _ = textures.find(MESH_TEXTURE_FOLDERS, name)
    return textures.material(os.path.splitext(name)[0] or fallback, image, transparent)

def build_creature(mesh_data: LGMMMesh, cal: CALSkeleton | None, name: str, textures: TextureCache, collection: bpy.types.Collection,
                   use_remaster: bool = True, with_armature: bool = True, use_custom_normals: bool = False) -> bpy.types.Object:
    """An AI mesh (and its armature, which it is parented to). Returns the top object."""
    skinned = mesh_data.skinned if use_remaster else None
    humanoid = cal.is_humanoid() if cal else False
    parents = dict(cal.parents) if cal else {}
    if skinned is not None:
        positions = {joint: skinned.joints[joint] for joint in range(len(skinned.joints))}
        for joint in positions: parents.setdefault(joint, -1)
    else:
        positions = dict(cal.positions) if cal else {}

    armature = build_armature(name, positions, parents, humanoid, collection) if with_armature and positions else None

    if skinned is not None:
        vertices = skinned.positions
        faces, face_slots = [], []
        face_filter = FaceFilter()
        for slot_index, material in enumerate(skinned.materials):
            for i in range(material.index_start, material.index_start + material.index_count - 2, 3):
                face = skinned.indices[i:i + 3]
                if not face_filter.keep(face): continue
                faces.append(face)
                face_slots.append(slot_index)
        obj = make_mesh_object(name, vertices, faces, collection)
        mesh = obj.data
        assign_loop_uvs(mesh, [invert_uv_map(skinned.uvs[mesh.loops[i].vertex_index]) for i in range(len(mesh.loops))])
        slots = [add_material(mesh_material(textures, material.name, name), obj) for material in skinned.materials]
        for face, slot_index in zip(mesh.polygons, face_slots): face.material_index = slots[slot_index]
        groups = {}
        for v, (joints, weights) in enumerate(zip(skinned.joint_indices, skinned.weights)):
            for joint, weight in zip(joints, weights):
                if weight == 0: continue
                group = groups.get(joint)
                if group is None: group = groups[joint] = obj.vertex_groups.new(name=joint_name(joint, humanoid))
                group.add([v], weight / 255.0, 'ADD')
        if not use_custom_normals: set_custom_normals(mesh, [skinned.normals[loop.vertex_index] for loop in mesh.loops], name)
        if skinned.morph_names:
            obj.shape_key_add(name="Basis", from_mix=False)
            for morph, deltas in zip(skinned.morph_names, skinned.morph_deltas):
                if morph.lower() == "basis": continue
                key = obj.shape_key_add(name=morph, from_mix=False)
                for vertex, delta in zip(skinned.morph_map, deltas):
                    if vertex < len(key.data): key.data[vertex].co = Vector(vertices[vertex]) + Vector(delta)
        print(f"Remastered Mesh: {len(vertices)} vertices, {len(faces)} triangles, {len(skinned.morph_names)} morphs")
    else:
        vertices = []
        for v, position in enumerate(mesh_data.positions):
            joint = positions.get(mesh_data.vertex_joint(v), (0.0, 0.0, 0.0))
            vertices.append((position[0] + joint[0], position[1] + joint[1], position[2] + joint[2]))
        face_filter = FaceFilter()
        kept = [(list(corners), material) for corners, material, _ in mesh_data.polygons if face_filter.keep(corners)]
        faces = [corners for corners, _ in kept]
        obj = make_mesh_object(name, vertices, faces, collection)
        mesh = obj.data
        assign_loop_uvs(mesh, [invert_uv_map(mesh_data.uvs[mesh.loops[i].vertex_index]) for i in range(len(mesh.loops))])
        slots = [add_material(mesh_material(textures, material.name, f"{name}_mat{i}"), obj) for i, material in enumerate(mesh_data.materials)]
        for face, (_, material) in zip(mesh.polygons, kept): face.material_index = slots[material] if material < len(slots) else 0
        groups = {}
        def group_for(joint):
            group = groups.get(joint)
            if group is None: group = groups[joint] = obj.vertex_groups.new(name=joint_name(joint, humanoid))
            return group
        for v in range(len(vertices)):
            joint = mesh_data.vertex_joint(v)
            if joint < 0: continue
            weight = mesh_data.vertex_weights[v]
            group_for(joint).add([v], weight, 'REPLACE')
            parent = parents.get(joint, -1)
            # Stretchy segments: the rest of the weight goes to the parent joint (how the game blends them is untraced).
            if weight < 1.0 and parent >= 0: group_for(parent).add([v], 1.0 - weight, 'REPLACE')
        if not use_custom_normals: set_custom_normals(mesh, [mesh_data.normals[loop.vertex_index] for loop in mesh.loops], name)
        print(f"Original Mesh: {len(vertices)} vertices, {len(faces)} triangles, {len(mesh_data.segments)} segments")

    if armature is not None:
        obj.parent = armature
        modifier = obj.modifiers.new("Armature", 'ARMATURE')
        modifier.object = armature
        return armature
    return obj

# ------------------------------------------------------------------------------------------
# IMPORT OPERATOR ENTRY
# ------------------------------------------------------------------------------------------

def find_cal(locator: ResourceLocator, file_path: str) -> CALSkeleton | None:
    """The creature skeleton beside a mesh: <name>.cal next to the file, else mesh/<name>.cal through the locator."""
    stem = os.path.splitext(os.path.basename(file_path))[0]
    beside = os.path.splitext(file_path)[0] + ".cal"
    data = None
    if os.path.isfile(beside):
        with open(beside, "rb") as handle: data = handle.read()
    if data is None: data = locator.read(f"mesh/{stem}.cal")
    if data is None: return None
    try: return CALSkeleton(data)
    except ValueError as error:
        warn_import(f"Could not read {stem}.cal: {error}")
        return None

def import_model(operator, context, file_path: str, blender_orientation: bool = True, scale: float = FEET_TO_METERS,
                 use_custom_normals: bool = False, assign_material_colors: bool = True, zero_transparent: bool = True, use_remaster: bool = True,
                 with_armature: bool = True, game_folder: str = "") -> set[str]:
    """Import an object model (LGMD) or an AI mesh (LGMM) from a .bin file."""
    print(f"\nIMPORTING MODEL: {file_path}...\n")
    with open(file_path, "rb") as handle: data = handle.read()
    name = os.path.splitext(os.path.basename(file_path))[0]
    locator = ResourceLocator(file_path, [os.path.dirname(os.path.dirname(os.path.abspath(file_path)))],
                              [bpy.path.abspath(game_folder)] if game_folder else None)
    collection = get_or_create_collection(name)
    def texture_cache(remaster): return TextureCache(locator, zero_transparent, remaster, assign_material_colors)
    try:
        if data[:4] == b"LGMD":
            model = LGMDModel(data)
            print(f"Object Model Version: {model.version}")
            print(f"Subobject Count: {len(model.subobjects)}")
            print(f"Polygon Count: {len(model.polygons)}")
            print(f"Material Count: {len(model.materials)}")
            build_object_model(model, name, texture_cache(use_remaster), collection, use_custom_normals)
        elif data[:4] == b"LGMM":
            mesh_data = LGMMMesh(data)
            cal = find_cal(locator, file_path)
            if cal is None: warn_import(f"No {name}.cal found, so an original mesh comes in without its joints")
            if mesh_data.skinned is not None and use_remaster:
                original = get_or_create_collection(f"{name}_Original", collection)
                remastered = get_or_create_collection(f"{name}_Remastered", collection)
                build_creature(mesh_data, cal, f"{name}_Original", texture_cache(False), original, False, with_armature, use_custom_normals)
                build_creature(mesh_data, cal, name, texture_cache(True), remastered, True, with_armature, use_custom_normals)
                # Both stand in the same spot: the original waits behind its eye in the Outliner.
                hide_collection(original)
            else: build_creature(mesh_data, cal, name, texture_cache(use_remaster), collection, False, with_armature, use_custom_normals)
        else:
            return fail_import(f"{os.path.basename(file_path)} is neither an object model (LGMD) nor an AI mesh (LGMM)")
    except Exception as error:
        return fail_import(f"Could not read {os.path.basename(file_path)}: {error}")
    finally:
        locator.close()
    if blender_orientation:
        root = create_space_root(name, collection, scale, FORWARD_TO_BLENDER)
        for obj in collection.all_objects:
            if obj.parent is None and obj is not root: obj.parent = root
    collapse_outliner_after_import()
    print("\nMODEL BUILDING COMPLETE!")
    return {'FINISHED'}
