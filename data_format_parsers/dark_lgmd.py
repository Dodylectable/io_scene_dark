# ==========================================================================================
#   DARK ENGINE OBJECT MODEL (obj\*.bin, magic "LGMD")
#       The rigid models placed in levels: doors, loot, furniture, weapons. One file is a tree of
#       subobjects (joints for doors, levers, the bow's limbs) that share one vertex table.
#
#   Header (little-endian), offsets from the file start:
#       char  id[4] "LGMD", u32 version (2 for OPBOX only, 3 originals, 4 Gold / II / Shock 2 / the remaster, 6 seven remaster models)
#       char  name[8]
#       f32   radius, max polygon radius, vec3 bbox max, vec3 bbox min, vec3 center
#       u16   polygons, vertices, parameters
#       u8    materials, vcalls, vhots, subobjects
#       u32   offsets: subobjects, materials, uvs, vhots, vertices, lights, normals, polygons, nodes, file size
#       (v4+) u32 material flags, aux material offset, aux material size
#       v6 adds 32 bytes (unknown); the tables are found through the offsets, so they don't matter here.
#
#   Subobject (93 bytes): name[8], u8 type (0 none, 1 rotating, 2 sliding joint), i32 joint parameter, f32 min, max,
#       transform 3x3 rotation + vec3 offset (relative to the parent), i16 child, i16 next sibling,
#       u16 (start, count) of vhots, vertices, lights, normals and nodes.
#   Material (26 bytes): name[16], u8 type (0 texture, 1 color), u8 slot, then 8 bytes: u32 texture handle + f32 uv scale, or
#       u8 R, G, B, 0 + u32 the same color as 15-bit RGB555 (every color material of every install).
#   Aux material (v4+, aux size bytes each, 8 in every shipped file): f32 translucency, f32 self-illumination.
#   UV: vec2 floats. Vertex: vec3. Light (8 bytes): u16 material, u16 vertex, u32 packed normal. Normal: vec3 (polygon planes).
#   Polygon: u16 index, u16 data, u8 type, u8 vertex count n, u16 normal, f32 plane distance,
#       u16 vertices[n], u16 lights[n], u16 uvs[n] when (type & 7) == 3 (textured), u8 material (v4+).
#       v6 polygons are the same records, back to back; an unknown block (up to ~340 KB) sits between the last polygon and the
#       node table.
#       Polygon data (v3) / the trailing u8 (v4+) is the material: v3 matches it against the material slot, v4 is an index.
#   Nodes: a BSP of polygon lists, walked from the start of the node table:
#       0 raw    type, sphere(16), u16 n, u16 polygon offsets[n]                                        (19 + 2n bytes)
#       1 split  type, sphere, u16 before, u16 normal, f32 d, u16 behind, u16 front, u16 after, offsets  (31 + 2n)
#       2 call   type, sphere, u16 before, u16 node, u16 after, offsets                                  (23 + 2n)
#       3 vcall  type, sphere, u16 before, u16 subobject, u16 after, offsets                             (23 + 2n)
#       4 subobj type, u16 subobject                                                                     (3)
#       Polygon offsets are relative to the polygon table. Polygons aren't always stored back to back and a few files list
#       stale polygons the tree never reaches, so the tree is what decides which polygons a model has.
# ==========================================================================================

from ..io import Reader, ReadError
from ..dark_common import unpack_normal

# ------------------------------------------------------------------------------------------
# CONSTANTS
# ------------------------------------------------------------------------------------------

MAGIC = b"LGMD"
POLYGON_TEXTURED = 3
"""(type & 7) of a polygon that carries uvs."""

MATERIAL_TEXTURE, MATERIAL_COLOR = 0, 1

NODE_RAW, NODE_SPLIT, NODE_CALL, NODE_VCALL, NODE_SUBOBJECT = 0, 1, 2, 3, 4

# ------------------------------------------------------------------------------------------
# RECORDS
# ------------------------------------------------------------------------------------------

class LGMDSubobject:
    """One joint of the model tree."""
    def __init__(self, reader: Reader):
        self.name: str = reader.read_fixed_string(8).split("\0")[0]
        self.joint_type: int = reader.ubyte()
        """0 none, 1 rotating, 2 sliding."""
        self.joint_parameter: int = reader.int32()
        """The object property slot that drives the joint (-1 none)."""
        self.joint_min: float = reader.float32()
        self.joint_max: float = reader.float32()
        self.rotation: tuple = (reader.vec3f(), reader.vec3f(), reader.vec3f())
        """The three stored vectors: the columns of the rotation (they fit the models' bounding boxes that way, not as rows)."""
        self.offset: tuple = reader.vec3f()
        self.child: int = reader.short()
        self.next: int = reader.short()
        self.vhot_start, self.vhot_count = reader.ushort(), reader.ushort()
        self.vertex_start, self.vertex_count = reader.ushort(), reader.ushort()
        self.light_start, self.light_count = reader.ushort(), reader.ushort()
        self.normal_start, self.normal_count = reader.ushort(), reader.ushort()
        self.node_start, self.node_count = reader.ushort(), reader.ushort()

class LGMDMaterial:
    """A texture or a flat color."""
    def __init__(self, reader: Reader):
        self.name: str = reader.read_fixed_string(16).split("\0")[0]
        self.material_type: int = reader.ubyte()
        self.slot: int = reader.ubyte()
        raw = reader.read_raw(8)
        self.color: tuple[int, int, int] = (raw[0], raw[1], raw[2])
        """RGB of a color material (the first three bytes of the union)."""
        self.color16: int = raw[4] | raw[5] << 8
        """The same color as RGB555 (5 bits each, red highest)."""
        self.translucency: float = 0.0
        self.self_illumination: float = 0.0

class LGMDPolygon:
    """One convex polygon."""
    def __init__(self, reader: Reader, version: int):
        self.offset: int = reader.tell()
        self.index: int = reader.ushort()
        self.data: int = reader.ushort()
        self.polygon_type: int = reader.ubyte()
        count = reader.ubyte()
        self.normal: int = reader.ushort()
        self.distance: float = reader.float32()
        self.vertices: list[int] = [reader.ushort() for _ in range(count)]
        self.lights: list[int] = [reader.ushort() for _ in range(count)]
        self.uvs: list[int] = [reader.ushort() for _ in range(count)] if (self.polygon_type & 7) == POLYGON_TEXTURED else []
        self.material: int = reader.ubyte() if version >= 4 else -1
        """The material index (v4+); v3 keeps the material slot in `data`."""

# ------------------------------------------------------------------------------------------
# MODEL
# ------------------------------------------------------------------------------------------

class LGMDModel:
    """A parsed object model."""
    def __init__(self, data: bytes):
        reader = Reader(data)
        if reader.read_raw(4) != MAGIC: raise ValueError("Not an object model (LGMD magic missing)")
        self.version: int = reader.uint32()
        self.name: str = reader.read_fixed_string(8).split("\0")[0]
        self.radius: float = reader.float32()
        self.max_polygon_radius: float = reader.float32()
        self.bbox_max: tuple = reader.vec3f()
        self.bbox_min: tuple = reader.vec3f()
        self.center: tuple = reader.vec3f()
        self.polygon_count, self.vertex_count, self.parameter_count = reader.ushort(), reader.ushort(), reader.ushort()
        self.material_count, self.vcall_count, self.vhot_count, self.subobject_count = reader.ubyte(), reader.ubyte(), reader.ubyte(), reader.ubyte()
        (self.subobject_offset, self.material_offset, self.uv_offset, self.vhot_offset, self.vertex_offset, self.light_offset,
         self.normal_offset, self.polygon_offset, self.node_offset, self.model_size) = [reader.uint32() for _ in range(10)]
        self.material_flags = self.aux_offset = self.aux_size = 0
        if self.version >= 4: self.material_flags, self.aux_offset, self.aux_size = reader.uint32(), reader.uint32(), reader.uint32()
        end = min(self.model_size, len(data)) if self.model_size else len(data)

        reader.seek(self.subobject_offset)
        self.subobjects: list[LGMDSubobject] = [LGMDSubobject(reader) for _ in range(self.subobject_count)]

        reader.seek(self.material_offset)
        self.materials: list[LGMDMaterial] = [LGMDMaterial(reader) for _ in range(self.material_count)]
        if self.version >= 4 and self.aux_size >= 8:
            for i, material in enumerate(self.materials):
                reader.seek(self.aux_offset + i * self.aux_size)
                material.translucency, material.self_illumination = reader.float32(), reader.float32()

        # Table sizes come from the gaps between offsets (the header's counts don't cover the uv or light tables).
        uv_count = max(0, (self.vhot_offset - self.uv_offset) // 8)
        reader.seek(self.uv_offset)
        self.uvs: list[tuple[float, float]] = [reader.vec2f() for _ in range(uv_count)]

        reader.seek(self.vhot_offset)
        self.vhots: list[tuple[int, tuple]] = [(reader.uint32(), reader.vec3f()) for _ in range(self.vhot_count)]
        """(vhot id, position): attachment points such as a torch's flame or a weapon's grip."""

        vertex_total = max(self.vertex_count, (self.light_offset - self.vertex_offset) // 12)
        reader.seek(self.vertex_offset)
        self.vertices: list[tuple] = [reader.vec3f() for _ in range(vertex_total)]

        reader.seek(self.light_offset)
        self.lights: list[tuple[int, int, tuple]] = []
        """(material, vertex, normal): the per-corner normals the game lights the model with."""
        for _ in range(max(0, (self.normal_offset - self.light_offset) // 8)):
            material, vertex, packed = reader.ushort(), reader.ushort(), reader.uint32()
            self.lights.append((material, vertex, unpack_normal(packed)))

        reader.seek(self.normal_offset)
        self.normals: list[tuple] = [reader.vec3f() for _ in range(max(0, (self.polygon_offset - self.normal_offset) // 12))]

        self.nodes: list[tuple[int, int, int, list[int]]] = []
        """(offset in the node table, type, extra value, polygon offsets)."""
        self.node_walk_failed = False
        try: self.read_nodes(reader, end)
        except (ReadError, ValueError): self.node_walk_failed = True

        self.polygons: list[LGMDPolygon] = []
        if not self.node_walk_failed:
            seen = set()
            for _, _, _, offsets in self.nodes:
                for offset in offsets:
                    if offset in seen: continue
                    seen.add(offset)
                    self.polygons.append(LGMDPolygon(reader.seek(self.polygon_offset + offset), self.version))
            self.polygons.sort(key=lambda polygon: polygon.offset)
        else:
            # A broken tree (three of the originals' files): fall back to reading the polygons back to back.
            reader.seek(self.polygon_offset)
            while len(self.polygons) < self.polygon_count and reader.tell() < self.node_offset:
                try: self.polygons.append(LGMDPolygon(reader, self.version))
                except ReadError: break

    def read_nodes(self, reader: Reader, end: int) -> None:
        """Walk the node table from its start to the end of the model."""
        reader.seek(self.node_offset)
        while reader.tell() < end:
            start = reader.tell() - self.node_offset
            node_type = reader.ubyte()
            if node_type == NODE_SUBOBJECT:
                self.nodes.append((start, node_type, reader.ushort(), []))
                continue
            reader.skip(16)
            if node_type == NODE_RAW:
                count, extra = reader.ushort(), None
            elif node_type == NODE_SPLIT:
                before, _normal, _distance, behind, front, after = reader.ushort(), reader.ushort(), reader.float32(), reader.ushort(), reader.ushort(), reader.ushort()
                count, extra = before + after, (behind, front)
            elif node_type in (NODE_CALL, NODE_VCALL):
                before, extra, after = reader.ushort(), reader.ushort(), reader.ushort()
                count = before + after
            else: raise ValueError(f"Unknown node type {node_type}")
            self.nodes.append((start, node_type, extra, [reader.ushort() for _ in range(count)]))

    def polygon_material(self, polygon: LGMDPolygon) -> int:
        """The material index a polygon uses (-1 when it has none)."""
        if self.version >= 4: return polygon.material if polygon.material < len(self.materials) else -1
        for index, material in enumerate(self.materials):
            if material.slot == polygon.data: return index
        return -1

    def subobject_of_polygon(self, polygon: LGMDPolygon) -> int:
        """The subobject whose vertex range holds the polygon's first vertex."""
        if not polygon.vertices: return 0
        first = polygon.vertices[0]
        for index, subobject in enumerate(self.subobjects):
            if subobject.vertex_start <= first < subobject.vertex_start + subobject.vertex_count: return index
        return 0

    def parents(self) -> list[int]:
        """Each subobject's parent index (-1 for the root), from the child / next links."""
        parent = [-1] * len(self.subobjects)
        for index, subobject in enumerate(self.subobjects):
            child = subobject.child
            guard = 0
            while 0 <= child < len(self.subobjects) and guard < len(self.subobjects):
                parent[child] = index
                child = self.subobjects[child].next
                guard += 1
        return parent
