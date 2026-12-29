# ==========================================================================================
#   WATER (chunks CELL_MOTION and WATERBANKS of a mission, property WaterColo)
#       How a mission's water looks and moves. A water surface is a portal polygon between an air
#       and a water cell that is drawn (see dark_worldrep), one polygon for each side of it.
#
#       CELL_MOTION (8,960 bytes): 256 flow groups, a polygon's motion number names one (0: none)
#           256 x 21 bytes: vec3 center, i16 angle, i32 moving, u8 axis the texture is projected along (0 X, 1 Y, 2 Z), u8[2]
#           256 x 14 bytes: vec3 center movement per second, i16 turn per second
#           Angles are 1/65536 turns.
#       WATERBANKS (32 bytes): 4 x { u8 r, g, b, unused, f32 opacity }. The first one is the water's; its color tints the view
#           under water and the see-through texels of a water texture, which no shipped one has.
#       P$WaterColo (8 bytes, on a texture's archetype): one bank of its own (lava's opacity is 1)
#
#   The surface of a moving group ignores the polygon's texture axes: the texture lies on the plane across the group's axis, 64
#   texels over 4 units, turned about the center, and goes where the center goes. Still water uses the axes like any wall.
#   The frames of a water texture are played like any animated texture's (see AnimTex in dark_tagfile).
# ==========================================================================================

import math
from ..io import Reader

FLOW_GROUPS = 256
FLOW_CHUNK_SIZE = FLOW_GROUPS * (21 + 14)
TEXELS_PER_UNIT = 16.0
"""Texture size on moving water."""
DEFAULT_WATER_OPACITY = 0.35
STEEP = 0.005
"""A surface this close to parallel with the group's axis (the cosine) is projected along another one."""

class WaterFlow:
    """One flow group."""
    def __init__(self, reader: Reader):
        self.center: tuple[float, float, float] = reader.vec3f()
        self.angle: float = reader.short() * math.tau / 65536.0
        self.moving: bool = reader.int32() != 0
        """Off: the group's surfaces are textured like still ones."""
        self.axis: int = reader.ubyte()
        reader.skip(2)
        self.velocity: tuple[float, float, float] = (0.0, 0.0, 0.0)
        """Units per second."""
        self.turn: float = 0.0
        """Radians per second."""

    def read_movement(self, reader: Reader) -> None:
        self.velocity = reader.vec3f()
        self.turn = reader.short() * math.tau / 65536.0

    def projection_axis(self, normal: tuple) -> int:
        """The axis the texture is projected along onto a surface with this normal."""
        axis = self.axis if self.axis < 3 else 2
        return axis if abs(normal[axis]) >= STEEP else max(range(3), key=lambda i: abs(normal[i]))

    def on_plane(self, vector: tuple, axis: int) -> tuple[float, float]:
        """A vector's part on the texture's plane."""
        return vector[(axis + 1) % 3], vector[(axis + 2) % 3]

    def place(self, point: tuple, axis: int) -> tuple[float, float]:
        """Where a point is on the texture's plane, from the center, in units."""
        return self.on_plane(tuple(value - center for value, center in zip(point, self.center)), axis)

def read_water_flows(raw: bytes | None) -> list[WaterFlow]:
    """CELL_MOTION -> the flow groups, empty without a complete chunk."""
    if raw is None or len(raw) < FLOW_CHUNK_SIZE: return []
    reader = Reader(raw)
    flows = [WaterFlow(reader) for _ in range(FLOW_GROUPS)]
    for flow in flows: flow.read_movement(reader)
    return flows

def decode_water_opacity(raw: bytes | None) -> float:
    """The opacity in a water color: the first bank of WATERBANKS, or a texture's own."""
    if raw is None or len(raw) < 8: return DEFAULT_WATER_OPACITY
    reader = Reader(raw)
    reader.skip(4)
    return min(max(reader.float32(), 0.0), 1.0)
