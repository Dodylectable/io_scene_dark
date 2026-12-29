# ==========================================================================================
#   ANIMATION HANDLER
#       Creature motions (.mi + .mc) -> one Action each on a creature armature built by the
#       model or level importer. Bones are found by their joint id (bone.dark.joint_id), so a
#       motion plays on any creature of the same joint layout (humanoids share theirs).
#           write_action    {bone: [(location, quaternion, scale) per frame]} -> an Action, keys written in bulk
#           import_motion   the import operator's entry
# ==========================================================================================

import bpy, os, numpy as np
from bpy_extras import anim_utils
from mathutils import Quaternion, Vector
from ..dark_common import ResourceLocator
from ..data_format_parsers.dark_motion import Motion, flag_names
from ..utilities import fail_import, warn_import

# ------------------------------------------------------------------------------------------
# SHARED
# ------------------------------------------------------------------------------------------

def action_fcurves(arm_obj: bpy.types.Object, action: bpy.types.Action):
    """The F-curve collection keys land in: the slot's channelbag on Blender 4.4+ (slotted Actions), Action.fcurves before that."""
    try:
        slot = arm_obj.animation_data.action_slot
        if slot is not None:
            channelbag = anim_utils.action_get_channelbag_for_slot(action, slot)
            if channelbag is not None: return channelbag.fcurves
    except (ImportError, AttributeError): pass
    return action.fcurves

def write_action(arm_obj: bpy.types.Object, name: str, start: int, tracks: dict, step: float = 1.0) -> bpy.types.Action:
    """Bake {bone name: [(location, quaternion, scale) per sample]} (pose-bone basis values) into a new Action on `arm_obj`: sample k is keyed
    at frame `start` + k * `step`.

    One keyframe_insert per channel creates the F-curves where the running Blender expects them (Action.fcurves, or a slot's channelbag on
    4.4+); every key is then written in bulk with foreach_set, linear, which is thousands of times faster than inserting keys one by one."""
    action = bpy.data.actions.new(name)
    action.use_fake_user = True
    if arm_obj.animation_data is None: arm_obj.animation_data_create()
    arm_obj.animation_data.action = action

    for bone_name in tracks:
        pose_bone = arm_obj.pose.bones[bone_name]
        pose_bone.rotation_mode = 'QUATERNION'
        for path in ("location", "rotation_quaternion", "scale"): pose_bone.keyframe_insert(data_path=path, frame=start, group=bone_name)

    fcurves = {(fc.data_path, fc.array_index): fc for fc in action_fcurves(arm_obj, action)}
    linear = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value
    frame_count = 0

    for bone_name, samples in tracks.items():
        frames = (start + np.arange(len(samples), dtype=np.float64) * step).astype(np.float32)
        frame_count = max(frame_count, len(samples))
        for path, part, size in (("location", 0, 3), ("rotation_quaternion", 1, 4), ("scale", 2, 3)):
            values = np.asarray([tuple(sample[part]) for sample in samples], dtype=np.float32).reshape(-1, size)
            for index in range(size):
                fc = fcurves.get((f'pose.bones["{bone_name}"].{path}', index))
                if fc is None: continue
                fc.keyframe_points.clear()
                fc.keyframe_points.add(len(samples))
                fc.keyframe_points.foreach_set("co", np.stack([frames, values[:, index]], axis=1).ravel())
                fc.keyframe_points.foreach_set("interpolation", [linear] * len(samples))
                fc.update()

    print(f"Action: {action.name} ({frame_count} keys on {len(tracks)} bones)")
    return action

# ------------------------------------------------------------------------------------------
# CREATURE MOTIONS
# ------------------------------------------------------------------------------------------

def find_armature(obj: bpy.types.Object | None) -> bpy.types.Object | None:
    """The creature armature for the selection: the armature itself, the mesh bound to it, or a placed creature's Empty (level
    import) with its rig below."""
    if obj is None: return None
    if obj.type == 'ARMATURE': return obj
    if obj.parent is not None and obj.parent.type == 'ARMATURE': return obj.parent
    for child in obj.children_recursive:
        if child.type == 'ARMATURE': return child
    return None

def creature_name(arm_obj: bpy.types.Object) -> str:
    """The armature's creature: `<name>_Skeleton` (model import) or `<label>_Rig` (level import) without the suffix."""
    name = arm_obj.name.split(".")[0]
    for suffix in ("_Skeleton", "_Rig"):
        if name.endswith(suffix): return name[:-len(suffix)]
    return name

def keep_hemisphere(rotations: list[Quaternion]) -> list[Quaternion]:
    """Flip quaternions that jump to the other hemisphere, so linear keys don't spin the long way between frames."""
    for i in range(1, len(rotations)):
        if rotations[i - 1].dot(rotations[i]) < 0.0: rotations[i] = -rotations[i]
    return rotations

def motion_tracks(arm_obj: bpy.types.Object, motion: Motion) -> tuple[dict, list[int]]:
    """Pose-bone basis values per frame for every joint the motion drives. Returns the tracks and the joints the armature lacks.

    The game's joint rotation q (relative to the parent, in creature space; the rest pose has none) is the conjugate of the stored
    quaternion. A bone whose rest orientation is R turns by R^-1 q R in its own space."""
    bones = {bone.dark.joint_id: bone for bone in arm_obj.data.bones if bone.dark.joint_id >= 0}
    root = next((bone for bone in arm_obj.data.bones if bone.parent is None and bone.dark.joint_id >= 0), None)
    frames = motion.info.frames()
    tracks: dict[str, list] = {}
    missing = sorted(joint for joint in motion.rotations if joint not in bones)

    def base(bone):
        return tracks.setdefault(bone.name, [[Vector(), Quaternion(), Vector((1.0, 1.0, 1.0))] for _ in range(frames)])

    for joint, stored in motion.rotations.items():
        bone = bones.get(joint)
        if bone is None: continue
        rest = bone.matrix_local.to_quaternion()
        rest_inverse = rest.inverted()
        rotations = [rest_inverse @ Quaternion((w, -x, -y, -z)) @ rest for w, x, y, z in stored]
        rotations += [rotations[-1].copy()] * (frames - len(rotations))
        for sample, rotation in zip(base(bone), keep_hemisphere(rotations)): sample[1] = rotation

    # Any translation track moves the creature as a whole: put it on the root bone, in the bone's own space.
    if root is not None:
        for joint, offsets in motion.translations.items():
            rest_inverse = root.matrix_local.to_quaternion().inverted()
            positions = [rest_inverse @ Vector(offset) for offset in offsets]
            positions += [positions[-1].copy()] * (frames - len(positions))
            for sample, position in zip(base(root), positions): sample[0] = position
            break
    return tracks, missing

def read_motion_files(file_path: str, game_folder: str = "") -> tuple[bytes | None, bytes | None, str]:
    """The .mi and .mc of the motion `file_path` names (either file may be picked): beside it first, then motions/ through the game's
    archives (the remaster's reworked .mc in extracted\\motions wins there)."""
    folder = os.path.dirname(file_path)
    stem = os.path.splitext(os.path.basename(file_path))[0]
    if stem.endswith("_"): stem = stem[:-1]

    def beside(name: str) -> bytes | None:
        for candidate in (name, name.lower(), name.upper()):
            path = os.path.join(folder, candidate)
            if os.path.isfile(path):
                with open(path, "rb") as handle: return handle.read()
        return None

    info, frames = beside(f"{stem}.mi"), beside(f"{stem}_.mc")
    if info is None or frames is None:
        locator = ResourceLocator(file_path, [os.path.dirname(os.path.dirname(os.path.abspath(file_path)))],
                                  [bpy.path.abspath(game_folder)] if game_folder else None)
        try:
            if info is None: info = locator.read(f"motions/{stem}.mi")
            if frames is None: frames = locator.read(f"motions/{stem}_.mc")
        finally: locator.close()
    return info, frames, stem

def import_motion(operator, context, file_path: str, game_folder: str = "", use_frame_rate: bool = True) -> set[str]:
    """Import a creature motion onto the selected creature armature as `<CREATURE>_<MOTION>_ANIM_0`."""
    print(f"\nIMPORTING ANIMATION: {file_path}...\n")
    arm_obj = find_armature(context.active_object)
    if arm_obj is None: return fail_import("Select a creature armature (or its mesh) to put the motion on")
    info, frames, stem = read_motion_files(file_path, game_folder)
    if info is None: return fail_import(f"No {stem}.mi found beside the file or in the game's motions")
    if frames is None: return fail_import(f"No {stem}_.mc found beside the file or in the game's motions")
    try: motion = Motion(info, frames)
    except Exception as error: return fail_import(f"Could not read motion {stem}: {error}")
    print(f"Frame Count: {motion.info.frame_count:g}")
    print(f"Frame Rate: {motion.info.frequency}")
    print(f"Joint Rotation Count: {len(motion.rotations)}")
    print(f"Translation Count: {len(motion.translations)}")
    print(f"Flagged Frame Count: {len(motion.info.flags)}")
    if motion.skipped: warn_import(f"{motion.skipped} of the motion's components have no data in the .mc")

    tracks, missing = motion_tracks(arm_obj, motion)
    if missing: warn_import(f"The armature doesn't have the motion's joints {missing}")
    if not tracks: return fail_import(f"Motion {stem} drives none of {arm_obj.name}'s joints")
    action = write_action(arm_obj, f"{creature_name(arm_obj)}_{stem}_ANIM_0", 0, tracks)
    last = max(1, motion.info.frames() - 1)
    action.frame_start, action.frame_end = 0, last
    action.use_frame_range = True
    action["dark_motion"] = stem
    action["dark_frequency"] = motion.info.frequency
    action["dark_frame_count"] = motion.info.frame_count
    action["dark_flags"] = "; ".join(f"{frame}: {', '.join(flag_names(bits))}" for frame, bits in motion.info.flags)
    scene = context.scene
    if use_frame_rate and motion.info.frequency > 0: scene.render.fps, scene.render.fps_base = motion.info.frequency, 1.0
    scene.frame_start, scene.frame_end = 0, last
    print("\nANIMATION BUILDING COMPLETE!")
    return {'FINISHED'}
