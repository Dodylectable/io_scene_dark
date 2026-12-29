# ==========================================================================================
#   DARK ENGINE PARTICLE EFFECTS (P$ParticleG and P$PGLaunchI of a mission or gamesys)
#       Flames, smoke, steam, sparks, bug clouds: an object whose model is "fx_particle" has a
#       particle group (what the particles look like and how the group moves) and launch info
#       (where they start, how fast and for how long they live).
#
#   P$ParticleG: 324 bytes (Thief, Thief Gold, System Shock 2), 328 (Thief II), 380 (the community-updated engine and the Thief
#   remaster). It's the engine's working structure saved whole, so it starts with stale pointers. The 380-byte form has
#   8 more bytes among them, which moves everything from 0x58 on by 8, and a block of its own at the end. Offsets of the short form:
#       0x28  i32 render type, i32 group motion, i32 animation (PARTICLE_RENDER_* / PARTICLE_MOTION_* / PARTICLE_LAUNCH_*, etc.)
#       0x3C  i32 particles
#       0x58  vec3 group velocity, vec3 gravity (added to the particles' speed, so a flame's points up)
#       0x70  u8 color, u8 second color, u8 third color (indices into the game palette), u8 alpha
#       0x80  vec3 spin (value * 256 per second, 65536 = 360 degrees), i32 pulse period in ms, f32 pulse size (0 -> 1), f32 group scale
#       0x98  u8 starts launched, u8 spins (scale, spin and pulse only count with it), u8, u8, u8, u8 in world space, u8, u8 active
#       0xA0  i32 animation offset in ms, f32 particle size (half its width)
#       0xBC  f32 how fast the group scale grows
#       0x100 char bitmap[16], i32, fixed fade time (16.16 seconds): a particle fades out over the last of its life
#   After the short form, 380 bytes only (0x150 of the file):
#       vec3 bitmap rotation, fixed frame time, u32 flags (BITMAP_*), fixed birth time, f32 growth per second, i32,
#       3 colors of 4 bytes (R, G, B, unused) used in place of the palette with BITMAP_RGB
#
#   P$PGLaunchI (140 bytes): i32 shape (LAUNCH_*), vec3 start min, max, vec3 velocity min, max, f32 radius min, max (sphere and
#       cylinder), f32 life min, max (seconds), i32 velocity ignores the object's facing, i32 start ignores it, then the same ranges
#       again as fixed-point numbers
#
#   Colors over a particle's life: one color, or (with a fade time and a second or third color) from the first to the second to
#   the third as the particle ages. The time is counted from the shortest life, so longer-lived ones start on the first color.
# ==========================================================================================

from ..io import Reader

GROUP_SIZE_EXTENDED = 380
LAUNCH_SIZE = 140
FIXED_ONE = 65536.0

(PARTICLE_RENDER_PIXEL, PARTICLE_RENDER_COLORED_PIXEL, PARTICLE_RENDER_SQUARE, PARTICLE_RENDER_COLORED_SQUARE, PARTICLE_RENDER_DISC,
 PARTICLE_RENDER_BITMAP, PARTICLE_RENDER_BITMAP_DISC) = range(7)
(PARTICLE_MOTION_NONE, PARTICLE_MOTION_VELOCITY, PARTICLE_MOTION_GRAVITY, PARTICLE_MOTION_TRAILING, PARTICLE_MOTION_ATTACHED,
 PARTICLE_MOTION_FIRE_AND_FORGET) = range(6)
(PARTICLE_LAUNCH_ONCE, PARTICLE_LAUNCH_CONTINUOUS, PARTICLE_HOLLOW_SPHERE, PARTICLE_SPHERE, PARTICLE_HOLLOW_CUBE, PARTICLE_CUBE,
 PARTICLE_DISC, PARTICLE_CIRCLE, PARTICLE_PYRAMID) = range(9)
"""Animations: particles are launched and die, or (from the hollow sphere on) sit in a fixed arrangement that spins and pulses."""
LAUNCH_BOX, LAUNCH_SPHERE, LAUNCH_CYLINDER = range(3)

BITMAP_RGB, BITMAP_FADE_TO_SECOND, BITMAP_FADE_TO_THIRD = 0x20, 0x40, 0x80
"""Flags of the 380-byte form's extra block: use the RGB colors, and fade through two or three of them."""

SPIN_TO_DEGREES = 256.0 * 360.0 / 65536.0
"""The spin is stored in 256ths of the engine's angle unit (65536 = 360 degrees)."""

class ParticleGroup:
    """P$ParticleG: how a particle effect looks and moves."""
    def __init__(self, data: bytes):
        self.extended: bool = len(data) >= GROUP_SIZE_EXTENDED
        shift = 8 if self.extended else 0
        reader = Reader(data).seek(0x28)
        self.render_type: int = reader.int32()
        self.motion: int = reader.int32()
        self.animation: int = reader.int32()
        self.count: int = reader.seek(0x3C).int32()
        reader.seek(0x58 + shift)
        self.velocity: tuple = reader.vec3f()
        self.gravity: tuple = reader.vec3f()
        self.colors: tuple[int, int, int] = (reader.ubyte(), reader.ubyte(), reader.ubyte())
        """Palette indices; 0 in the second and third for none."""
        self.alpha: float = reader.ubyte() / 256.0
        reader.seek(0x80 + shift)
        self.spin: tuple = tuple(value * SPIN_TO_DEGREES for value in reader.vec3f())
        """Degrees per second about X, Y, Z."""
        self.pulse_seconds: float = reader.int32() / 1000.0
        self.pulse_size: float = reader.float32()
        self.group_scale: float = reader.float32()
        self.starts_launched: bool = reader.ubyte() != 0
        self.spins: bool = reader.ubyte() != 0
        self.active: bool = reader.seek(0x9F + shift).ubyte() != 0
        """Off: the effect waits for a script to switch it on."""
        self.size: float = reader.seek(0xA4 + shift).float32()
        self.scale_velocity: float = reader.seek(0xBC + shift).float32()
        self.bitmap: str = reader.seek(0x100 + shift).read_fixed_string(16).split("\0")[0]
        self.fade_seconds: float = reader.seek(0x114 + shift).int32() / FIXED_ONE
        self.flags: int = 0
        self.growth: float = 0.0
        self.rgb_colors: list[tuple[int, int, int]] = []
        """The RGB colors that replace the palette's (380-byte form, bitmap discs with BITMAP_RGB)."""
        if self.extended and self.render_type == PARTICLE_RENDER_BITMAP_DISC:
            self.flags = reader.seek(0x160).uint32()
            self.growth = reader.seek(0x168).float32()
            reader.seek(0x170)
            stored = [tuple(reader.ubyte() for _ in range(4))[:3] for _ in range(3)]
            if self.flags & BITMAP_RGB: self.rgb_colors = stored[:3 if self.flags & BITMAP_FADE_TO_THIRD else 2 if self.flags & BITMAP_FADE_TO_SECOND else 1]

    @property
    def launched(self) -> bool:
        """Particles come and go, rather than sitting in a fixed arrangement."""
        return self.animation <= PARTICLE_LAUNCH_CONTINUOUS

    @property
    def world_space(self) -> bool:
        """The particles stay where they were launched when the object moves, and only turn with it when the group spins."""
        return self.motion == PARTICLE_MOTION_TRAILING and self.launched

    def color_steps(self) -> int:
        """How many of the palette colors a particle goes through."""
        if not self.launched or self.fade_seconds <= 0.0 or self.render_type != PARTICLE_RENDER_DISC: return 1
        if self.colors[1] and self.colors[2]: return 3
        return 2 if self.colors[1] or self.colors[2] else 1

class ParticleLaunch:
    """P$PGLaunchI: where new particles start, how they move and how long they live."""
    def __init__(self, data: bytes):
        reader = Reader(data)
        self.shape: int = reader.int32()
        self.start_min: tuple = reader.vec3f()
        self.start_max: tuple = reader.vec3f()
        self.velocity_min: tuple = reader.vec3f()
        self.velocity_max: tuple = reader.vec3f()
        self.radius: tuple[float, float] = (reader.float32(), reader.float32())
        self.life: tuple[float, float] = (reader.float32(), reader.float32())
        """Shortest and longest, in seconds."""
        self.velocity_unrotated: bool = reader.int32() != 0
        self.start_unrotated: bool = reader.int32() != 0
