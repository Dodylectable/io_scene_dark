# ==========================================================================================
#   SKELETONS
#       Builds the armature of a creature from its joint rest positions (the CAL rebuilt by the
#       parser, or the remaster's own joint table) and the joint parents the CAL gives.
#       Joints have no rest rotation in the game, so each bone simply points at its first child.
# ==========================================================================================

import bpy
from mathutils import Vector
from ..dark_common import joint_name

DEFAULT_BONE_LENGTH = 0.25
"""Length (game units) of a bone with nothing to point at."""

def build_armature(name: str, positions: dict[int, tuple], parents: dict[int, int], humanoid: bool,
                   collection: bpy.types.Collection) -> bpy.types.Object:
    """An armature with one bone per joint, named by the creature's joint layout, the joint id in bone.dark.joint_id."""
    armature = bpy.data.armatures.new(f"{name}_Skeleton")
    obj = bpy.data.objects.new(f"{name}_Skeleton", armature)
    collection.objects.link(obj)
    armature.display_type = 'STICK'
    obj.show_in_front = True

    children: dict[int, list[int]] = {}
    for joint, parent in parents.items():
        if parent >= 0: children.setdefault(parent, []).append(joint)

    view_layer = bpy.context.view_layer
    previous_active = view_layer.objects.active
    view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    bones = {}
    for joint in sorted(positions):
        bone = armature.edit_bones.new(joint_name(joint, humanoid))
        head = Vector(positions[joint])
        kids = [k for k in children.get(joint, []) if k in positions]
        if kids:
            tail = Vector(positions[kids[0]])
        else:
            parent = parents.get(joint, -1)
            direction = head - Vector(positions[parent]) if parent in positions else Vector((0.0, 0.0, 1.0))
            if direction.length < 1e-6: direction = Vector((0.0, 0.0, 1.0))
            tail = head + direction.normalized() * min(DEFAULT_BONE_LENGTH, max(direction.length * 0.5, 0.05))
        if (tail - head).length < 1e-4: tail = head + Vector((0.0, 0.0, DEFAULT_BONE_LENGTH))
        bone.head, bone.tail = head, tail
        bones[joint] = bone
    for joint, bone in bones.items():
        parent = parents.get(joint, -1)
        if parent in bones: bone.parent = bones[parent]
    bpy.ops.object.mode_set(mode='OBJECT')
    for joint in positions:
        armature.bones[joint_name(joint, humanoid)].dark.joint_id = joint
    view_layer.objects.active = previous_active
    print(f"Joint Count: {len(positions)}")
    return obj
