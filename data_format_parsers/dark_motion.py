# ==========================================================================================
#   DARK ENGINE CREATURE MOTION (motions\<name>.mi + motions\<name>_.mc)
#       A motion-captured creature motion in two files: the .mi says which joints it drives and
#       when its events fire, the .mc holds the per-frame data. The games ship them in
#       RES\motions.crf (Thief Gold, Thief II), Data\res\MOTIONS.CRF (System Shock 2) and the
#       remaster's thief.kpf motions/; the remaster's extracted\motions holds 109 reworked .mc
#       files (same sizes as the originals, new data) that pair with the originals' .mi.
#
#   .mi layout (little-endian):
#       u32 type (0 = captured; 1 = virtual, computed by the game, never shipped)
#       u32 joint signature (a joint bit mask; not the set of joints the components drive)
#       f32 frame count, i32 frames per second (30; one motion 60), i32 motion number (stale)
#       char[12] name (stale: the files were renamed after export), u8 app type, u8[63] app data
#       u32 component count, u32 (pointer, 0), u32 flag count, u32 (pointer, 0)          = 112 bytes
#       components: {i32 kind (0 rotation, 1 translation), i32 joint, u32 data entry} x count
#       flags: {i32 frame, u32 flag bits} x count
#       Some files carry leftover bytes after the flags; the game copies only the counted records.
#
#   .mc layout: i32 entry count, u32 entry offset[count] (from the file start). A rotation entry
#   is one quaternion per frame (f32 w, x, y, z), a translation entry one vec3 per frame.
#
#   How the game poses a creature: each joint's orientation is (its rotation) * (its parent's
#   orientation), in quaternion product order, starting from the creature's heading; the torso's
#   fixed points and each limb segment of the .cal rest pose are turned by the orientation of the
#   joint they hang from. The game turns a quaternion into the transposed (inverse) of the usual
#   rotation matrix, so in the usual convention a joint's rotation relative to its parent is the
#   conjugate (w, -x, -y, -z) of the stored one. All rotations identity = the .cal rest pose.
#   Translations move the whole creature (its root joint) from where the motion started.
# ==========================================================================================

import math
from ..io import Reader

MOTION_HEADER_SIZE = 112
KIND_ROTATION, KIND_TRANSLATION = 0, 1

FLAG_NAMES = {
    0x00000001: "Standing", 0x00000002: "Left Footfall", 0x00000004: "Right Footfall", 0x00000008: "Left Foot Up",
    0x00000010: "Right Foot Up", 0x00000020: "Fire Release", 0x00000040: "Can Interrupt", 0x00000080: "Start Motion",
    0x00000100: "End Motion", 0x00001000: "Trigger 1", 0x00002000: "Trigger 2", 0x00004000: "Trigger 3",
    0x00008000: "Trigger 4", 0x00010000: "Trigger 5", 0x00020000: "Trigger 6", 0x00040000: "Trigger 7",
    0x00080000: "Trigger 8",
}
"""Event bits on a motion frame (footfalls for sounds, the release point of a shot, where the motion may be cut short)."""

def flag_names(bits: int) -> list[str]:
    """The readable names of a flag word (unknown bits as hex)."""
    names = []
    for bit in range(32):
        value = 1 << bit
        if bits & value: names.append(FLAG_NAMES.get(value, f"0x{value:X}"))
    return names

class MotionComponent:
    """One joint track: a rotation or a translation, read from .mc entry `entry`."""
    def __init__(self, reader: Reader):
        self.kind: int = reader.int32()
        self.joint: int = reader.int32()
        self.entry: int = reader.uint32()

class MotionInfo:
    """A parsed .mi."""
    def __init__(self, data: bytes):
        if len(data) < MOTION_HEADER_SIZE: raise ValueError("Too short for a motion (.mi)")
        reader = Reader(data)
        self.type: int = reader.uint32()
        self.signature: int = reader.uint32()
        self.frame_count: float = reader.float32()
        self.frequency: int = reader.int32()
        self.number: int = reader.int32()
        self.name: str = reader.read_fixed_string(12)
        self.app_type: int = reader.ubyte()
        reader.skip(63)
        component_count = reader.uint32()
        reader.skip(4)
        flag_count = reader.uint32()
        reader.skip(4)
        if component_count > 256 or flag_count > 4096: raise ValueError("Not a motion (.mi counts out of range)")
        self.components: list[MotionComponent] = [MotionComponent(reader) for _ in range(component_count)]
        self.flags: list[tuple[int, int]] = [(reader.int32(), reader.uint32()) for _ in range(flag_count)]

    def frames(self) -> int:
        """Whole frames stored per track."""
        return max(1, int(math.ceil(self.frame_count)))

class Motion:
    """A .mi with its .mc data: per joint, a rotation (w, x, y, z as stored) and / or a translation per frame."""
    def __init__(self, info_data: bytes, frame_data: bytes):
        self.info = MotionInfo(info_data)
        reader = Reader(frame_data)
        count = reader.int32()
        if count < 0 or 4 + 4 * count > len(frame_data): raise ValueError("Not motion data (.mc entry count out of range)")
        offsets = [reader.uint32() for _ in range(count)]
        self.rotations: dict[int, list[tuple]] = {}
        self.translations: dict[int, list[tuple]] = {}
        self.skipped: int = 0
        """Components whose entry is missing or runs past the end of the .mc (the game shows identity / no move)."""
        frames = self.info.frames()
        for component in self.info.components:
            size = 16 if component.kind == KIND_ROTATION else 12
            if component.entry >= count:
                self.skipped += 1
                continue
            offset = offsets[component.entry]
            # A few files end a frame short of the frame count; keep what is there.
            available = min(frames, max(0, (len(frame_data) - offset) // size))
            if available == 0:
                self.skipped += 1
                continue
            reader.seek(offset)
            if component.kind == KIND_ROTATION:
                self.rotations[component.joint] = [reader.vec4f() for _ in range(available)]
            elif component.kind == KIND_TRANSLATION:
                self.translations[component.joint] = [reader.vec3f() for _ in range(available)]
            else:
                self.skipped += 1
