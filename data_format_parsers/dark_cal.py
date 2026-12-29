# ==========================================================================================
#   DARK ENGINE CREATURE SKELETON (mesh\*.cal)
#       The rest pose of an AI mesh: torsos (rigid groups of joints) and limbs (chains hanging
#       off a torso joint). Every creature mesh (mesh\<name>.bin) has a CAL of the same name.
#
#   Layout (little-endian):
#       u32 version (1), u32 torsos, u32 limbs
#       Torso (268 bytes): i32 joint, i32 parent torso (-1 root), i32 fixed count,
#           i32 fixed joints[16], vec3 fixed points[16] (offsets from the torso's joint)
#       Limb (302 bytes): i32 torso, i32 bend (unused, uninitialized in the files), i32 segment count,
#           i16 attach joint (a fixed joint of the torso), i16 segment joints[16],
#           vec3 segment directions[16], f32 segment lengths[16]
#       f32 scale (1.0 in every shipped file)
#
#   Rest positions: a root torso's joint sits at the origin, its fixed joints at joint + point, a child torso's joint is one of
#   its parent's fixed joints, and each limb segment ends at the previous joint + direction * length, starting from the attach
#   joint. Rebuilt this way the joints match the remaster's own joint table to 0.001 in 18 of its 53 creatures with a CAL;
#   the others differ (Joint 17, the right finger, in many humanoids), so the remaster's skinned meshes use their own table.
# ==========================================================================================

from ..io import Reader

MAX_POINTS = 16

class CALTorso:
    """A rigid group of joints."""
    def __init__(self, reader: Reader):
        self.joint: int = reader.int32()
        self.parent: int = reader.int32()
        count = reader.int32()
        joints = [reader.int32() for _ in range(MAX_POINTS)]
        points = [reader.vec3f() for _ in range(MAX_POINTS)]
        count = max(0, min(count, MAX_POINTS))
        self.fixed_joints: list[int] = joints[:count]
        self.fixed_points: list[tuple] = points[:count]

class CALLimb:
    """A chain of segments hanging off a torso joint."""
    def __init__(self, reader: Reader):
        self.torso: int = reader.int32()
        self.bend: int = reader.int32()
        count = max(0, min(reader.int32(), MAX_POINTS))
        self.attach_joint: int = reader.short()
        joints = [reader.short() for _ in range(MAX_POINTS)]
        directions = [reader.vec3f() for _ in range(MAX_POINTS)]
        lengths = [reader.float32() for _ in range(MAX_POINTS)]
        self.segment_joints: list[int] = joints[:count]
        self.segment_directions: list[tuple] = directions[:count]
        self.segment_lengths: list[float] = lengths[:count]

class CALSkeleton:
    """A parsed CAL with the rest position and parent of every joint."""
    def __init__(self, data: bytes):
        reader = Reader(data)
        self.version: int = reader.uint32()
        torso_count, limb_count = reader.uint32(), reader.uint32()
        if torso_count > 64 or limb_count > 64: raise ValueError("Not a creature skeleton (CAL counts out of range)")
        self.torsos: list[CALTorso] = [CALTorso(reader) for _ in range(torso_count)]
        self.limbs: list[CALLimb] = [CALLimb(reader) for _ in range(limb_count)]
        self.scale: float = reader.float32() if reader.remaining() >= 4 else 1.0

        self.positions: dict[int, tuple] = {}
        """Joint id -> rest position in mesh space."""
        self.parents: dict[int, int] = {}
        """Joint id -> parent joint id (-1 for a root)."""
        self.build()

    def build(self) -> None:
        """Rest positions and parents from the torsos (parents first) and the limbs."""
        done = set()
        pending = list(range(len(self.torsos)))
        while pending:
            progress = False
            for index in list(pending):
                torso = self.torsos[index]
                if torso.parent >= 0 and torso.parent not in done: continue
                if torso.joint not in self.positions:
                    self.positions[torso.joint] = (0.0, 0.0, 0.0)
                    self.parents[torso.joint] = -1
                origin = self.positions[torso.joint]
                for joint, point in zip(torso.fixed_joints, torso.fixed_points):
                    if joint == torso.joint: continue
                    self.positions[joint] = (origin[0] + point[0], origin[1] + point[1], origin[2] + point[2])
                    self.parents[joint] = torso.joint
                done.add(index)
                pending.remove(index)
                progress = True
            if not progress: break
        for limb in self.limbs:
            previous = limb.attach_joint
            position = self.positions.get(previous, (0.0, 0.0, 0.0))
            for joint, direction, length in zip(limb.segment_joints, limb.segment_directions, limb.segment_lengths):
                position = (position[0] + direction[0] * length, position[1] + direction[1] * length, position[2] + direction[2] * length)
                self.positions[joint] = position
                self.parents[joint] = previous
                previous = joint

    def is_humanoid(self) -> bool:
        """Five limbs on two torsos (guards, servants, zombies) or three (the burrick, whose third torso carries the tail): the
        humanoid joint numbering."""
        return len(self.torsos) in (2, 3) and len(self.limbs) == 5
