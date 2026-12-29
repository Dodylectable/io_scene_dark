# ==========================================================================================
#   DARK ENGINE WORLD GEOMETRY (the WR / WRRGB / WREXT chunk of a mission)
#       The level's architecture as the editor compiled it: convex cells joined by portals.
#       Each cell lists its vertices, its polygons (rendered walls and portals to the
#       neighboring cells), each rendered polygon's texture mapping and its lightmaps.
#
#   Chunk versions: WR 0.23 (Thief: The Dark Project / Gold, 8-bit lightmaps), WRRGB 0.24 (Thief II, System Shock 2, 16-bit
#   lightmaps), WREXT 0.30 (NewDark, 32-bit lightmaps, float texture bases).
#   WREXT starts with u32 header size (20), u32 version (<= 5), u32 flags, u32 lightmap format, i32 lightmap scale.
#   Then, for all three: u32 data size, u32 cell count, and per cell:
#       Header (31 bytes): u8 vertices, polygons, render polygons, portal polygons, planes, medium, flags,
#           i32 portal vertex list, u16 vertex list count, u8 animated lights, u8 motion, vec3 sphere center, f32 radius
#       vec3 vertices[vertices]
#       Polygon (8 bytes) per polygon: u8 flags, u8 vertex count, u8 plane, u8 clut, u16 destination cell, u8 motion, u8 pad.
#           The first `render polygons` are drawn; the last `portal polygons` are portals (a water surface is both).
#       Render polygon per render polygon:
#           WR / WRRGB (48 bytes): vec3 u axis, vec3 v axis, u16 u base, u16 v base, u8 texture, u8 anchor, u16 cached surface,
#               f32 scale, vec3 center
#           WREXT (52 bytes): vec3 u axis, vec3 v axis, f32 u base, f32 v base, u16 texture, u16 (unknown), f32 scale, vec3 center
#       u32 index count, u8 vertex indices (each polygon's vertex count in a row)
#       Plane (16 bytes) per plane: vec3 normal, f32 distance
#       u16 animated light per animated light
#       Lightmap info (20 bytes) per render polygon: i16 u, i16 v, u16 row bytes, u8 height, u8 width, u32 data, u32 dynamic,
#           u32 animated light mask
#       Lightmap pixels: height * width * bytes per pixel * (1 + lights in the mask) per render polygon: the static lightmap
#           first, then one per animated light in the mask. Row length = width in every shipped mission.
#       u32 light index count, u16 light indices
#           The light indices start with their own count, then name entries of the light table: the lights that reach the cell.
#   After the cells:
#       u32 count, extra planes (16 bytes); u32 count, BSP nodes (20 bytes); WREXT version 3 and 5: one byte per cell
#       i32 static lights, i32 dynamic lights, the light table: 768 records in WR, WRRGB and WREXT up to version 2,
#           else static + dynamic records
#           Record: vec3 position, vec3 direction, brightness (WR f32, others vec3 RGB), f32 inner, outer, radius.
#           inner is -1 for a light that shines all around, else inner and outer are the cone's cosines; radius 0 is infinite.
#       32 more records, u32 count, one u32 per cell an animated light reaches (not read here)
#
#   Lighting as the game does it: a polygon's light is its static lightmap plus, for each set bit k of its animated light mask,
#   layer k times the current brightness (0 to 1) of the light in entry k of the cell's animated light list. The picture is the
#   texture times that light times a factor, both as stored (no linear light): WREXT lightmap format 2 doubles it, 4 takes it
#   four times, every other case is 1.
#
#   Texture coordinates, as the remaster computes them: with axes U and V and d = vertex - first vertex of the polygon,
#   solve d = a * U + b * V in the plane (Gram matrix of U and V), then u = k * (u base + a), v = k * (v base + b). The
#   bases of WR / WRRGB are unsigned 1/4096 fractions and k is 1; WREXT stores float bases and k is 1 / lightmap scale.
#   A coordinate of 1 spans 64 texels, so a texture of width w repeats every w / 64 units.
#
#   Lightmaps: one lightmap texel covers 16 texture texels, 4 per coordinate unit. With u taken before k (the WREXT factor
#   belongs to the texture, the lightmap keeps the stored scale), texel x = 4 * (u base + a) - lightmap u, y the same with v;
#   x = 0 is the first texel's center. Every rendered polygon of WR and WRRGB missions lands inside its lightmap, 99.2% of
#   WREXT ones. Texels: WR 8-bit gray, WRRGB 16-bit with red in bits 0-4, green 5-9, blue 10-14, WREXT 32-bit (lightmap
#   format 1, taken as R, G, B, unused like the 2000 editor's 24-bit lighting) or the 16-bit form (format 0).
#   The texture anchor byte of WR / WRRGB is 0 on every shipped polygon.
#
#   Special texture numbers: 247 / 248 water seen from above / below (the mission's water textures, FAMILY), 249 sky.
# ==========================================================================================

from ..io import Reader, ReadError

WORLD_CHUNKS = ("WREXT", "WRRGB", "WR")
"""Newest first: a mission has one of them."""

TEXTURE_SKY = 249
"""The texture number of sky polygons: the engine draws the sky (stars or a sky box) where they are."""
TEXTURE_WATER_IN, TEXTURE_WATER_OUT = 247, 248
"""Water surfaces seen from above and from below: the mission's water textures, not TXLIST entries."""
POLYGON_WATER_SURFACE = 16
"""Polygon flag of a drawn portal between air and water. A wall can have a water texture too, without this flag."""
LIGHTMAP_TEXELS_PER_UNIT = 4.0

# ------------------------------------------------------------------------------------------
# RECORDS
# ------------------------------------------------------------------------------------------

class WorldPolygon:
    """One polygon of a cell."""
    def __init__(self, reader: Reader):
        self.flags: int = reader.ubyte()
        self.vertex_count: int = reader.ubyte()
        self.plane: int = reader.ubyte()
        self.clut: int = reader.ubyte()
        self.destination: int = reader.ushort()
        """The cell a portal leads to."""
        self.motion: int = reader.ubyte()
        reader.skip(1)
        self.indices: list[int] = []
        """Cell vertex indices, filled from the cell's index list."""
        self.u_axis: tuple = (0.0, 0.0, 0.0)
        self.v_axis: tuple = (0.0, 0.0, 0.0)
        self.u_base: float = 0.0
        self.v_base: float = 0.0
        self.texture: int = -1
        """TXLIST number (-1 for a portal that isn't drawn)."""
        self.rendered: bool = False
        self.portal: bool = False
        self.lightmap: tuple | None = None
        """(u, v, width, height) of the polygon's lightmap, None when it has none."""
        self.lightmap_data: bytes = b""
        """The static lightmap: width * height texels, row by row."""
        self.animated_layers: list[tuple[int, bytes]] = []
        """(light table entry, texels) of each animated light that reaches the polygon."""

class WorldCell:
    """A convex cell."""
    def __init__(self, reader: Reader, extended: bool, lightmap_bytes: int):
        (vertex_count, polygon_count, render_count, portal_count, plane_count, self.medium, self.flags) = [reader.ubyte() for _ in range(7)]
        reader.int32()
        reader.ushort()
        animated_light_count = reader.ubyte()
        reader.ubyte()
        self.center: tuple = reader.vec3f()
        self.radius: float = reader.float32()
        self.vertices: list[tuple] = [reader.vec3f() for _ in range(vertex_count)]
        self.polygons: list[WorldPolygon] = [WorldPolygon(reader) for _ in range(polygon_count)]
        for i in range(render_count):
            polygon = self.polygons[i] if i < polygon_count else WorldPolygon(Reader(bytes(8)))
            polygon.rendered = True
            polygon.u_axis, polygon.v_axis = reader.vec3f(), reader.vec3f()
            if extended:
                polygon.u_base, polygon.v_base = reader.float32(), reader.float32()
                polygon.texture = reader.ushort()
                reader.skip(2)
            else:
                polygon.u_base, polygon.v_base = reader.ushort() / 4096.0, reader.ushort() / 4096.0
                polygon.texture = reader.ubyte()
                reader.skip(3)
            reader.skip(16)
        render_polygons = [self.polygons[i] if i < polygon_count else None for i in range(render_count)]
        for i in range(max(0, polygon_count - portal_count), polygon_count): self.polygons[i].portal = True
        index_count = reader.uint32()
        indices = reader.read_raw(index_count)
        cursor = 0
        for polygon in self.polygons:
            polygon.indices = list(indices[cursor:cursor + polygon.vertex_count])
            cursor += polygon.vertex_count
        self.planes: list[tuple] = [(reader.vec3f(), reader.float32()) for _ in range(plane_count)]
        animated_lights = [reader.ushort() for _ in range(animated_light_count)]
        infos = [reader.read("hhHBBIII") for _ in range(render_count)]
        for polygon, (u, v, _, height, width, _, _, mask) in zip(render_polygons, infos):
            size = height * width * lightmap_bytes
            data = reader.read_raw(size)
            layers = []
            for bit in range(32):
                if not mask >> bit & 1: continue
                layers.append((animated_lights[bit] if bit < animated_light_count else -1, reader.read_raw(size)))
            if polygon is not None and size:
                polygon.lightmap = (u, v, width, height)
                polygon.lightmap_data = data
                polygon.animated_layers = layers
        light_count = reader.uint32()
        self.lights: list[int] = [reader.ushort() for _ in range(light_count)][1:]
        """Light table entries that reach the cell."""

    def contains(self, point: tuple, tolerance: float = 0.01) -> bool:
        """Whether a point is inside the cell (its planes face inwards)."""
        c = self.center
        if (point[0] - c[0]) ** 2 + (point[1] - c[1]) ** 2 + (point[2] - c[2]) ** 2 > (self.radius + tolerance) ** 2: return False
        return all(n[0] * point[0] + n[1] * point[1] + n[2] * point[2] + d >= -tolerance for n, d in self.planes)

class WorldLight:
    """An entry of the light table."""
    def __init__(self, reader: Reader, colored: bool):
        self.position: tuple = reader.vec3f()
        self.direction: tuple = reader.vec3f()
        self.brightness: tuple = reader.vec3f() if colored else (reader.float32(),) * 3
        self.inner: float = reader.float32()
        self.outer: float = reader.float32()
        self.radius: float = reader.float32()

# ------------------------------------------------------------------------------------------
# WORLD
# ------------------------------------------------------------------------------------------

class WorldRep:
    """The cells of a mission's world chunk."""
    def __init__(self, data: bytes, tag: str):
        reader = Reader(data)
        self.tag: str = tag
        self.extended: bool = tag == "WREXT"
        self.uv_scale: float = 1.0
        """k of the texture coordinates (WREXT: 1 / lightmap scale)."""
        self.light_factor: float = 1.0
        """What the engine multiplies the lightmaps by."""
        lightmap_bytes = {"WR": 1, "WRRGB": 2}.get(tag, 4)
        self.lightmap_bytes: int = lightmap_bytes
        if self.extended:
            header_size = reader.uint32()
            fields = [reader.int32() for _ in range(max(0, header_size - 4) // 4)]
            self.ext_version = fields[0] if fields else 0
            lightmap_format = fields[2] if len(fields) > 2 else 1
            scale = fields[3] if len(fields) > 3 else 0
            lightmap_bytes = 2 if lightmap_format == 0 else 4
            self.lightmap_bytes = lightmap_bytes
            if lightmap_format in (2, 4): self.light_factor = float(lightmap_format)
            if scale > 1: self.uv_scale = 1.0 / scale
            elif scale < -1: self.uv_scale = float(-scale)
        reader.uint32()
        cell_count = reader.uint32()
        self.cells: list[WorldCell] = [WorldCell(reader, self.extended, lightmap_bytes) for _ in range(cell_count)]
        self.lights: list[WorldLight] = []
        """The light table: static lights first. Entry 0 of WRRGB and WREXT is the sun's."""
        self.static_light_count: int = 0
        try: self.read_lights(reader)
        except ReadError: self.lights = []

    def read_lights(self, reader: Reader) -> None:
        """The light table behind the cells, past the extra planes and the BSP tree."""
        version = getattr(self, "ext_version", 0) if self.extended else 0
        reader.skip(16 * reader.uint32())
        reader.skip(20 * reader.uint32())
        if version >= 3: reader.skip(len(self.cells))
        static, dynamic = reader.int32(), reader.int32()
        if static < 0 or dynamic < 0 or static + dynamic > 0xFFFF: return
        self.static_light_count = static
        self.lights = [WorldLight(reader, self.tag != "WR") for _ in range(768 if version <= 2 else static + dynamic)]

    def find_cell(self, point: tuple) -> WorldCell | None:
        """The cell a point is in (the cell number stored with an object's position isn't kept up to date in the files)."""
        return next((cell for cell in self.cells if cell.contains(point)), None)

    def polygon_uvs(self, cell: WorldCell, polygon: WorldPolygon) -> list[tuple[float, float]]:
        """Texture coordinates of a rendered polygon's vertices, in 64-texel units (see the banner)."""
        return [(self.uv_scale * u, self.uv_scale * v) for u, v in self.polygon_plane_coordinates(cell, polygon)]

    def polygon_lightmap_texels(self, cell: WorldCell, polygon: WorldPolygon) -> list[tuple[float, float]]:
        """Lightmap coordinates of a rendered polygon's vertices in texels of its own lightmap, 0 at the first texel's
        center (see the banner)."""
        if polygon.lightmap is None: return [(0.0, 0.0)] * len(polygon.indices)
        u0, v0 = polygon.lightmap[0], polygon.lightmap[1]
        return [(LIGHTMAP_TEXELS_PER_UNIT * u - u0, LIGHTMAP_TEXELS_PER_UNIT * v - v0)
                for u, v in self.polygon_plane_coordinates(cell, polygon)]

    def polygon_plane_coordinates(self, cell: WorldCell, polygon: WorldPolygon) -> list[tuple[float, float]]:
        """u base + a, v base + b of each vertex, before k."""
        U, V = polygon.u_axis, polygon.v_axis
        uu = U[0] * U[0] + U[1] * U[1] + U[2] * U[2]
        vv = V[0] * V[0] + V[1] * V[1] + V[2] * V[2]
        uv = U[0] * V[0] + U[1] * V[1] + U[2] * V[2]
        det = uu * vv - uv * uv
        # A few polygons carry degenerate or NaN axes; they get zero coordinates.
        if not polygon.indices or not abs(det) > 1e-20 or det != det: return [(0.0, 0.0)] * len(polygon.indices)
        anchor = cell.vertices[polygon.indices[0]]
        out = []
        for index in polygon.indices:
            p = cell.vertices[index]
            d = (p[0] - anchor[0], p[1] - anchor[1], p[2] - anchor[2])
            du = d[0] * U[0] + d[1] * U[1] + d[2] * U[2]
            dv = d[0] * V[0] + d[1] * V[1] + d[2] * V[2]
            a = (du * vv - dv * uv) / det
            b = (dv * uu - du * uv) / det
            out.append((polygon.u_base + a, polygon.v_base + b))
        return out

def find_world_chunk(tag_file) -> tuple[str, bytes] | None:
    """(tag, data) of a mission's world chunk."""
    for tag in WORLD_CHUNKS:
        data = tag_file.chunk(tag)
        if data: return tag, data
    return None
