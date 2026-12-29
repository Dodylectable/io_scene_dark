# ==========================================================================================
#   DARK ENGINE SKY (the sky chunks of a mission)
#       Thief II draws its sky in layers instead of the older box of six textures: a color
#       gradient, stars, up to three celestial objects (moons), a cloud deck and a ring of
#       distant art (the skyline). Each layer has a chunk of its own; SKYOBJVAR switches the
#       whole thing on. Textures are in fam\\skyhw.
#
#   Directions: latitude is counted from straight up (0) down, longitude about Z, both in degrees: +Z turned about Y by the
#   latitude, then about Z by the longitude. "Method" fields: 0 adds a color, 1 blends towards it.
#
#   SKYOBJVAR (124 bytes): i32 use new sky, i32 fog, f32 atmosphere radius, f32 earth radius, i32 latitudes, i32 longitudes,
#       f32 horizon dip (degrees below level), vec3 colors[5] (pole, 45, 70, 90 degrees, dip), vec3 glow color,
#       f32 glow latitude, longitude, angle, scale, i32 glow method, f32 clip latitude
#   STAROBJVAR (20): i32 use, i32 fog, f32 density, f32 offset, f32 sky intensity that hides the stars
#   stars.bin: i32 count, then {vec3 direction, f32 magnitude} per star
#   CELOBJVAR1 -> 3 (304): i32 use, i32 fog, i32 alpha texture, char texture[256], f32 alpha, offset, angular size, latitude,
#       longitude, rotation, vec3 color
#   CLOUDOBJVAR: i32 use, i32 fog, i32 alpha texture, char texture[256], f32 alpha, height, tile size, i32 tiles per side,
#       i32 subtiles, vec3 wind, vec3 color, vec3 east color, i32 east method, f32 east scale, vec3 west color, i32 west method,
#       f32 west scale, f32 turn about Z, i32 subtiles the edge fade takes, vec3 glow color, i32 glow method, f32 glow scale,
#       latitude, longitude, angle, i32 glow tiles
#   DISTOBJVAR: i32 use, i32 fog, char texture[256] twice, vec3 color, f32 distance, top latitude, bottom latitude,
#       i32 panels, i32 panels per texture, f32 alpha
# ==========================================================================================

from ..io import Reader, ReadError

METHOD_ADD, METHOD_BLEND = 0, 1
SKY_COLOR_LATITUDES = (0.0, 45.0, 70.0, 90.0)
"""Where the gradient's first four colors sit; the fifth is at the horizon dip."""

def read_texture_name(reader: Reader) -> str:
    return reader.read_fixed_string(256).split("\0")[0]

class SkyGradient:
    def __init__(self, data: bytes):
        reader = Reader(data)
        self.enabled: bool = reader.int32() != 0
        reader.skip(20)
        self.dip: float = reader.float32()
        self.colors: list[tuple] = [reader.vec3f() for _ in range(5)]
        self.glow_color: tuple = reader.vec3f()
        self.glow_latitude, self.glow_longitude, self.glow_angle, self.glow_scale = reader.vec4f()
        self.glow_method: int = reader.int32()

class SkyStars:
    def __init__(self, data: bytes):
        reader = Reader(data)
        self.enabled: bool = reader.int32() != 0
        reader.skip(4)
        self.density, _, self.maximum_intensity = reader.vec3f()

class SkyCelestial:
    def __init__(self, data: bytes):
        reader = Reader(data)
        self.enabled: bool = reader.int32() != 0
        reader.skip(4)
        self.alpha_texture: bool = reader.int32() != 0
        self.texture: str = read_texture_name(reader)
        self.alpha, _ = reader.vec2f()
        self.angle, self.latitude, self.longitude, self.rotation = reader.vec4f()
        self.color: tuple = reader.vec3f()

class SkyClouds:
    def __init__(self, data: bytes):
        reader = Reader(data)
        self.enabled: bool = reader.int32() != 0
        reader.skip(4)
        self.alpha_texture: bool = reader.int32() != 0
        self.texture: str = read_texture_name(reader)
        self.alpha, self.height, self.tile_size = reader.vec3f()
        self.tiles, self.subtiles = reader.int32(), reader.int32()
        self.wind: tuple = reader.vec3f()
        self.color: tuple = reader.vec3f()
        self.east = (reader.vec3f(), reader.int32(), reader.float32())
        """(color, method, scale) of the tint towards the glow's side."""
        self.west = (reader.vec3f(), reader.int32(), reader.float32())
        reader.skip(4)
        self.fade_subtiles: int = reader.int32()
        self.glow = (reader.vec3f(), reader.int32(), reader.float32())
        self.glow_latitude, self.glow_longitude, self.glow_angle = reader.vec3f()

class SkyDistantArt:
    def __init__(self, data: bytes):
        reader = Reader(data)
        self.enabled: bool = reader.int32() != 0
        reader.skip(4)
        self.textures: list[str] = [name for name in (read_texture_name(reader), read_texture_name(reader)) if name]
        self.color: tuple = reader.vec3f()
        _, self.top_latitude, self.bottom_latitude = reader.vec3f()
        self.panels, self.panels_per_texture = reader.int32(), reader.int32()
        self.alpha: float = reader.float32()

class NewSky:
    """A mission's layered sky."""
    def __init__(self, tag_file):
        def layer(tag, kind):
            data = tag_file.chunk(tag)
            if not data: return None
            try: result = kind(data)
            except ReadError: return None
            return result if result.enabled else None
        self.gradient: SkyGradient | None = layer("SKYOBJVAR", SkyGradient)
        self.stars: SkyStars | None = layer("STAROBJVAR", SkyStars)
        self.celestials: list[SkyCelestial] = [c for c in (layer(f"CELOBJVAR{i}", SkyCelestial) for i in (1, 2, 3)) if c]
        self.clouds: SkyClouds | None = layer("CLOUDOBJVAR", SkyClouds)
        self.distant: SkyDistantArt | None = layer("DISTOBJVAR", SkyDistantArt)

    @property
    def enabled(self) -> bool:
        return self.gradient is not None

def read_star_catalog(data: bytes) -> list[tuple]:
    """stars.bin -> (x, y, z, magnitude) per star."""
    reader = Reader(data)
    count = min(reader.int32(), (len(data) - 4) // 16)
    return [reader.vec4f() for _ in range(max(count, 0))]
