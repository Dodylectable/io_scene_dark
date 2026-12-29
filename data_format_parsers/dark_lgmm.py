# ==========================================================================================
#   DARK ENGINE AI MESH (mesh\*.bin, magic "LGMM")
#       The creatures and the player's arms. The originals have no skin weights: the mesh is cut
#       into segments, one per joint, that move rigidly, plus "stretchy" segments (the bands
#       between limbs) whose vertices blend between a joint and its parent. The remaster appends
#       a skinned version of the same mesh (the PMNM block) that the original reader skips.
#
#   Header (68 bytes, little-endian):
#       char id[4] "LGMM", u32 version (1, 2), f32 radius, u32 flags, u32 app data,
#       u8 layout, segments, materials, material-segments, u16 polygons, vertices, weights, pad,
#       u32 offsets: map, segments, materials, material-segments, polygons, normals, vertex positions, vertex uv + normal, weights
#   The originals put a u32 0 at +68 (map at 72). The remaster puts "MZZM" at +68, the PMNM block's offset at +72 and 0 at +76
#   (map at 80).
#
#   Map: u8 per entry, material-segment indices the segments point into.
#   Segment (20 bytes): f32 (unused), u8 joint, u8 material-segment count, u8 map start, u8 flags (bit 0 stretchy), 12 bytes runtime.
#   Material, v1 (40 bytes): name[16], u32 handle, u32 uv scale / palette index, u8 type, 3 pad, u16 polygons, polygon start,
#       vertices, vertex start, weight start, pad. v2 (56 bytes) puts u32 caps, f32 alpha, f32 self-illumination, u32 for_rent
#       between the name and the handle.
#   Material-segment (16 bytes): u16 polygons, polygon start, vertices, vertex start, weight start (meaningless for rigid
#       segments), pad, material, segment.
#   Polygon (16 bytes): u16 vertices[3], u16 material, f32 plane distance, u16 normal, u16 pad.
#   Normals: vec3 (polygon planes). Vertex positions: vec3, relative to the vertex's joint (the rest pose has every joint
#       unrotated, so mesh space = joint rest position + vertex). Vertex uv + normal: f32 u, f32 v, u32 packed normal. Weights: f32.
#
#   PMNM block (remaster), offsets relative to its start:
#       char magic[4] "PMNM" (older "NMNM" / "OMNM" versions exist in the reader), u32 unknown,
#       u32 materials, joints, vertices, indices, morph vertices, morphs,
#       u32 offsets: materials, joints, vertices, morph names, morph deltas, indices, morph map
#       Material (56 bytes): name[16] (not terminated when full), unknown bytes, u32 index start at +48, u32 index count at +52
#       Joint: vec3 rest position (mesh space), by joint id.
#       Vertex (40 bytes): vec3 position, vec2 uv, vec3 normal, u8 joints[4] (joint ids), u8 weights[4] (sum 255)
#       Indices: u16 triangles, wound counter-clockwise about the vertex normals (like Blender).
#       Morph name: char[16]. Morph delta (32 bytes: vec3 position, vec3 normal, 8 zero bytes) per morph per morph vertex; morph map: u16 vertex
#       per morph vertex.
# ==========================================================================================

from ..io import Reader
from ..dark_common import unpack_normal

MAGIC = b"LGMM"
REMASTER_MARKER = 0x4D5A5A4D
""""MZZM": the remaster's marker at +68 that says a PMNM block follows."""

PMNM_MAGICS = (b"NMNM", b"OMNM", b"PMNM")

SEGMENT_STRETCHY = 0x01

# ------------------------------------------------------------------------------------------
# ORIGINAL RECORDS
# ------------------------------------------------------------------------------------------

class LGMMSegment:
    """A group of vertices that follows one joint."""
    def __init__(self, reader: Reader):
        self.bbox: float = reader.float32()
        self.joint: int = reader.ubyte()
        self.material_segment_count: int = reader.ubyte()
        self.map_start: int = reader.ubyte()
        self.flags: int = reader.ubyte()
        reader.skip(12)

    @property
    def stretchy(self) -> bool:
        return bool(self.flags & SEGMENT_STRETCHY)

class LGMMMaterial:
    """A texture (or color) of the mesh."""
    def __init__(self, reader: Reader, version: int):
        self.name: str = reader.read_fixed_string(16).split("\0")[0]
        self.caps, self.alpha, self.self_illumination = 0, 1.0, 0.0
        if version >= 2:
            self.caps, self.alpha, self.self_illumination = reader.uint32(), reader.float32(), reader.float32()
            reader.skip(4)
        self.handle: int = reader.uint32()
        self.uv_or_palette: int = reader.uint32()
        self.material_type: int = reader.ubyte()
        reader.skip(3)
        self.polygon_count, self.polygon_start, self.vertex_count, self.vertex_start, self.weight_start = [reader.ushort() for _ in range(5)]
        reader.skip(2)

class LGMMMaterialSegment:
    """The part of a segment that uses one material."""
    def __init__(self, reader: Reader):
        self.polygon_count, self.polygon_start, self.vertex_count, self.vertex_start, self.weight_start = [reader.ushort() for _ in range(5)]
        reader.skip(2)
        self.material: int = reader.ushort()
        self.segment: int = reader.ushort()

# ------------------------------------------------------------------------------------------
# REMASTER BLOCK
# ------------------------------------------------------------------------------------------

class PMNMMaterial:
    """A material of the remaster's skinned mesh and its range of the index buffer."""
    def __init__(self, raw: bytes):
        self.name: str = raw[:16].split(b"\0")[0].decode("latin-1")
        reader = Reader(raw)
        self.index_start: int = reader.seek(48).uint32()
        self.index_count: int = reader.uint32()

class PMNMBlock:
    """The remaster's skinned mesh."""
    def __init__(self, reader: Reader, base: int):
        reader.seek(base)
        self.magic: bytes = reader.read_raw(4)
        if self.magic not in PMNM_MAGICS: raise ValueError(f"Unknown skinned mesh block {self.magic!r}")
        self.unknown: int = reader.uint32()
        (material_count, joint_count, vertex_count, index_count, morph_vertex_count, morph_count) = [reader.uint32() for _ in range(6)]
        (material_offset, joint_offset, vertex_offset, morph_name_offset, morph_offset, index_offset, morph_map_offset) = [reader.uint32() for _ in range(7)]
        material_size = 56 if self.magic != b"NMNM" else 32

        self.materials: list[PMNMMaterial] = []
        for i in range(material_count):
            reader.seek(base + material_offset + i * material_size)
            self.materials.append(PMNMMaterial(reader.read_raw(material_size).ljust(56, b"\0")))

        reader.seek(base + joint_offset)
        self.joints: list[tuple] = [reader.vec3f() for _ in range(joint_count)]

        reader.seek(base + vertex_offset)
        self.positions: list[tuple] = []
        self.normals: list[tuple] = []
        self.uvs: list[tuple] = []
        self.joint_indices: list[tuple] = []
        self.weights: list[tuple] = []
        for _ in range(vertex_count):
            self.positions.append(reader.vec3f())
            self.uvs.append(reader.vec2f())
            self.normals.append(reader.vec3f())
            self.joint_indices.append(reader.vec4ub())
            self.weights.append(reader.vec4ub())

        reader.seek(base + index_offset)
        self.indices: list[int] = [reader.ushort() for _ in range(index_count)]

        self.morph_names: list[str] = []
        for i in range(morph_count):
            reader.seek(base + morph_name_offset + 16 * i)
            self.morph_names.append(reader.read_fixed_string(16).split("\0")[0])
        reader.seek(base + morph_map_offset)
        self.morph_map: list[int] = [reader.ushort() for _ in range(morph_vertex_count)]
        self.morph_deltas: list[list[tuple]] = []
        """Per morph, per morph vertex: the first three floats of the 32-byte record, read as a position delta (untraced)."""
        for m in range(morph_count):
            deltas = []
            for v in range(morph_vertex_count):
                reader.seek(base + morph_offset + 32 * (m * morph_vertex_count + v))
                deltas.append(reader.vec3f())
            self.morph_deltas.append(deltas)

# ------------------------------------------------------------------------------------------
# MESH
# ------------------------------------------------------------------------------------------

class LGMMMesh:
    """A parsed AI mesh."""
    def __init__(self, data: bytes):
        reader = Reader(data)
        if reader.read_raw(4) != MAGIC: raise ValueError("Not an AI mesh (LGMM magic missing)")
        self.version: int = reader.uint32()
        self.radius: float = reader.float32()
        self.flags: int = reader.uint32()
        self.app_data: int = reader.uint32()
        self.layout, segment_count, material_count, material_segment_count = reader.ubyte(), reader.ubyte(), reader.ubyte(), reader.ubyte()
        polygon_count, vertex_count, weight_count, _ = reader.ushort(), reader.ushort(), reader.ushort(), reader.ushort()
        (map_offset, segment_offset, material_offset, material_segment_offset, polygon_offset, normal_offset,
         position_offset, uvn_offset, weight_offset) = [reader.uint32() for _ in range(9)]

        reader.seek(map_offset)
        self.map: list[int] = [reader.ubyte() for _ in range(max(0, segment_offset - map_offset))]

        reader.seek(segment_offset)
        self.segments: list[LGMMSegment] = [LGMMSegment(reader) for _ in range(segment_count)]
        reader.seek(material_offset)
        self.materials: list[LGMMMaterial] = [LGMMMaterial(reader, self.version) for _ in range(material_count)]
        reader.seek(material_segment_offset)
        self.material_segments: list[LGMMMaterialSegment] = [LGMMMaterialSegment(reader) for _ in range(material_segment_count)]

        reader.seek(polygon_offset)
        self.polygons: list[tuple[tuple[int, int, int], int, int]] = []
        """((v0, v1, v2), material, plane normal index)."""
        for _ in range(polygon_count):
            corners = (reader.ushort(), reader.ushort(), reader.ushort())
            material = reader.ushort()
            reader.skip(4)
            normal = reader.ushort()
            reader.skip(2)
            self.polygons.append((corners, material, normal))

        reader.seek(normal_offset)
        self.plane_normals: list[tuple] = [reader.vec3f() for _ in range(max(0, (position_offset - normal_offset) // 12))]

        reader.seek(position_offset)
        self.positions: list[tuple] = [reader.vec3f() for _ in range(vertex_count)]
        reader.seek(uvn_offset)
        self.uvs: list[tuple] = []
        self.normals: list[tuple] = []
        for _ in range(vertex_count):
            self.uvs.append(reader.vec2f())
            self.normals.append(unpack_normal(reader.uint32()))
        reader.seek(weight_offset)
        self.weights: list[float] = [reader.float32() for _ in range(weight_count)]

        self.vertex_segments: list[int] = [-1] * vertex_count
        """Segment of each vertex, from the material-segments' vertex ranges."""
        self.vertex_weights: list[float] = [1.0] * vertex_count
        """A stretchy segment's per-vertex weight (1.0 for rigid segments)."""
        for material_segment in self.material_segments:
            segment = self.segments[material_segment.segment] if material_segment.segment < len(self.segments) else None
            for i in range(material_segment.vertex_count):
                v = material_segment.vertex_start + i
                if v >= vertex_count: break
                self.vertex_segments[v] = material_segment.segment
                if segment is not None and segment.stretchy and material_segment.weight_start + i < len(self.weights):
                    self.vertex_weights[v] = self.weights[material_segment.weight_start + i]

        self.skinned: PMNMBlock | None = None
        """The remaster's skinned mesh, when the file has one."""
        if len(data) >= 80 and reader.seek(68).uint32() == REMASTER_MARKER:
            base = reader.uint32()
            if 0 < base < len(data): self.skinned = PMNMBlock(reader, base)

    def vertex_joint(self, vertex: int) -> int:
        """The joint a vertex's position is relative to (-1 when no segment claims it)."""
        segment = self.vertex_segments[vertex]
        return self.segments[segment].joint if 0 <= segment < len(self.segments) else -1
