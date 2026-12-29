# ==========================================================================================
#   DARK ENGINE TAG FILES (*.mis missions, *.gam gamesys, *.cow, *.sav)
#       Every saved database of the engine is a tag file: a table of named chunks. A mission
#       holds the world geometry (WR / WRRGB / WREXT), the texture list and the concrete objects;
#       the gamesys (dark.gam, shock2.gam) holds the archetype tree the objects inherit from.
#
#   File header: u32 table offset, u32 version major, u32 version minor, 256 bytes padding, the bytes DE AD BE EF.
#   Table: u32 count, then per chunk {char tag[12], u32 offset, u32 size}.
#   Each chunk starts with {char tag[12], u32 major, u32 minor, u32 zero} (24 bytes); the size excludes that header.
#
#   Chunks read here:
#       OBJ_MAP      {i32 object, u32 length, char name[length]} per named object (archetypes are negative)
#       P$<name>     a property: {i32 object, u32 size, data[size]} per object that has it
#       L$<name>     a link: {u32 link id, i32 source, i32 destination, u16 flavor} per link (14 bytes)
#       LD$<name>    link data: u32 data size, then {u32 link id, data[size]} per link
#       TXLIST       u32 size, u32 textures, u32 families, char family[16] per family,
#                    {u8 in use (1, 0 on the "null" entry), u8 family (1-based), u16 0, char name[16]} per texture
#       GAM_FILE     char gamesys name[256]
#       FAMILY       i32 size per name (16), i32 count, then count names: sky, water, then the texture families
#       SKYMODE      i32: 0 the sky textures (a box of <sky>t / b / e / n / w / s in fam\sky), 1 stars
#   Property data used:
#       P$Position (22 bytes): vec3 location, u16 cell, u16 hint, u16 bank, pitch, heading (65536 = 360 degrees)
#       P$ModelName (16): char name[16], the obj\ model without extension
#       P$Scale (12): vec3
#       P$SymName: u32 length, char name[length]
#       P$RenderTyp (4): u32 0 normal, 1 not rendered, 2 unlit, 3 editor only
#       P$Light (20 / 28): f32 brightness, vec3 offset (object space), f32 radius (0 infinite); 28 adds u32 quad lit,
#           f32 inner radius (Thief II, NewDark)
#       P$AnimLight (68 / 76 / 80): f32 brightness, vec3 offset, then the animation: u32 refresh, u16 first light-to-cell,
#           u16 cells reached, i16 light data index, i16 mode, i32 ms to brighten, i32 ms to dim, f32 min brightness,
#           f32 max brightness, f32 current brightness, u32 rising, i32 countdown, u32 inactive; f32 radius, i32 notify
#           script; 76 adds u32 quad lit, f32 inner radius; NewDark's 80 has 4 more bytes (unknown)
#       P$ExtraLight (8): f32 value, u32 additive (0: the object gets the ambient light and this, no other lights)
#       P$LightColor (8): f32 hue, f32 saturation (0 white)
#       P$HasRefs (4): u32, 0 while the object is out of the world (brought in later by an emitter or a script)
#       L$Contains, LD$Contains (i32 type): what an object holds. Type 0 and up: inside, not drawn; -1: on the creature's belt;
#           -3: in its second place (a quiver, the left hand)
#       P$BeltLink, P$AltLink (28), on the creature: where it carries those two. u32 mesh joint, i32 bank, pitch, heading
#           (65536 = 360 degrees), vec3 offset, all in the joint's frame
#       L$ParticleA: particle effect -> the object it's attached to
#       P$ParticleG, P$PGLaunchI: particle effects, see dark_particles
#       P$Spotlight / P$SpotAmb (12): f32 inner angle, f32 outer angle (degrees), f32 ambient brightness (SpotAmb only)
#   Inheritance: an object's MetaProp links point at its archetype and at meta-properties; link data is the priority. A property
#   missing on the object comes from its donors, highest priority first, then recursively from theirs.
#   A gamesys can hold leftovers of a mission it was saved with: names, links and properties of concrete objects (positive ids).
#   They would land on the unrelated objects of the same id in this mission, so only archetypes (negative ids) are taken from it.
#   Scale, Light and AnimLight are the exception: the engine copies them onto an object when it's created and afterwards
#   reads only the object's own value (NOT_INHERITED below).
# ==========================================================================================

import math
from ..io import Reader, ReadError

TAG_FILE_MARKER = 0xEFBEADDE
"""The bytes DE AD BE EF after the header padding."""
ANGLE_TO_RADIANS = 2.0 * math.pi / 65536.0

NOT_INHERITED = ("Scale", "Light", "AnimLight")
"""Properties the engine never takes from an object's donors (see the banner)."""
SKY_MODE_TEXTURES, SKY_MODE_STARS = 0, 1
SKY_BOX_SIDES = ("t", "b", "e", "n", "w", "s")
"""The suffixes of a sky's six textures: top, bottom, east, north, west, south."""
DEFAULT_ATTACHMENT_JOINT = 8
DEFAULT_ATTACHMENT_ANGLES = (0.0, 0x4000 * ANGLE_TO_RADIANS, 9000 * ANGLE_TO_RADIANS)
DEFAULT_ATTACHMENT_OFFSET = (0.24, 0.75, 0.0)
"""Where a creature without a BeltLink / AltLink property carries an item (every one in Thief and Thief Gold)."""
ANIM_LIGHT_MODES = ("flip between min & max", "slide smoothly", "random", "minimum brightness", "maximum brightness",
                    "zero brightness", "smoothly brighten", "smoothly dim", "random but coherent", "flicker min/max")

# ------------------------------------------------------------------------------------------
# TAG FILE
# ------------------------------------------------------------------------------------------

class TagFile:
    """The chunks of one tag file, by tag."""
    def __init__(self, data: bytes):
        reader = Reader(data)
        table_offset = reader.uint32()
        self.version: tuple[int, int] = (reader.uint32(), reader.uint32())
        if reader.seek(268).uint32() != TAG_FILE_MARKER: raise ValueError("Not a Dark Engine tag file (DE AD BE EF marker missing)")
        self.data: bytes = data
        self.chunks: dict[str, tuple[int, int, int, int]] = {}
        """Tag -> (data offset, data size, major, minor)."""
        reader.seek(table_offset)
        for _ in range(reader.uint32()):
            tag = reader.read_fixed_string(12).split("\0")[0]
            offset, size = reader.uint32(), reader.uint32()
            if offset + 24 > len(data): continue
            major, minor = Reader(data).seek(offset + 12).read("II")
            self.chunks[tag] = (offset + 24, size, major, minor)

    def has(self, tag: str) -> bool:
        return tag in self.chunks

    def chunk(self, tag: str) -> bytes | None:
        """A chunk's data without its header."""
        entry = self.chunks.get(tag)
        if entry is None: return None
        return self.data[entry[0]:entry[0] + entry[1]]

    def properties(self, name: str) -> dict[int, bytes]:
        """Object id -> data of property P$<name>."""
        data = self.chunk("P$" + name)
        out: dict[int, bytes] = {}
        if not data: return out
        reader = Reader(data)
        try:
            while reader.remaining() >= 8:
                obj, size = reader.int32(), reader.uint32()
                if size > reader.remaining(): break
                out[obj] = reader.read_raw(size)
        except ReadError: pass
        return out

    def links(self, name: str) -> list[tuple[int, int, int, int]]:
        """(link id, source, destination, flavor) of every L$<name> link."""
        data = self.chunk("L$" + name)
        if not data: return []
        reader = Reader(data)
        return [reader.read("Iiih") for _ in range(len(data) // 14)]

    def link_data(self, name: str) -> dict[int, bytes]:
        """Link id -> data of LD$<name>."""
        data = self.chunk("LD$" + name)
        out: dict[int, bytes] = {}
        if not data or len(data) < 4: return out
        reader = Reader(data)
        size = reader.uint32()
        while reader.remaining() >= 4 + size:
            link = reader.uint32()
            out[link] = reader.read_raw(size)
        return out

    def object_names(self) -> dict[int, str]:
        """Object id -> name from OBJ_MAP."""
        data = self.chunk("OBJ_MAP")
        out: dict[int, str] = {}
        if not data: return out
        reader = Reader(data)
        try:
            while reader.remaining() >= 8:
                obj, length = reader.int32(), reader.uint32()
                if length > reader.remaining(): break
                out[obj] = reader.read_fixed_string(length).split("\0")[0]
        except ReadError: pass
        return out

    def gamesys_name(self) -> str:
        """The gamesys a mission was built against (GAM_FILE)."""
        data = self.chunk("GAM_FILE")
        return data.split(b"\0")[0].decode("latin-1") if data else ""

# ------------------------------------------------------------------------------------------
# PROPERTY DECODERS
# ------------------------------------------------------------------------------------------

def decode_position(raw: bytes) -> tuple[tuple, int, tuple]:
    """P$Position -> (location, cell, (bank, pitch, heading) in radians)."""
    reader = Reader(raw)
    location = reader.vec3f()
    cell = reader.ushort()
    reader.skip(2)
    bank, pitch, heading = reader.ushort(), reader.ushort(), reader.ushort()
    return location, cell, (bank * ANGLE_TO_RADIANS, pitch * ANGLE_TO_RADIANS, heading * ANGLE_TO_RADIANS)

def decode_name16(raw: bytes) -> str:
    """A fixed 16-byte name (P$ModelName)."""
    return raw[:16].split(b"\0")[0].decode("latin-1")

def decode_sized_string(raw: bytes) -> str:
    """u32 length + characters (P$SymName and other string properties)."""
    if len(raw) < 4: return ""
    return raw[4:].split(b"\0")[0].decode("latin-1")

def decode_vec3(raw: bytes) -> tuple:
    return Reader(raw).vec3f() if len(raw) >= 12 else (1.0, 1.0, 1.0)

def decode_u32(raw: bytes) -> int:
    return Reader(raw).uint32() if len(raw) >= 4 else 0

def decode_i32(raw: bytes) -> int:
    return Reader(raw).int32() if len(raw) >= 4 else 0

def decode_family(raw: bytes) -> tuple[str, str, list[str]]:
    """FAMILY -> (sky name, water name, texture families)."""
    reader = Reader(raw)
    size, count = reader.int32(), reader.int32()
    names = [reader.read_fixed_string(size).split("\0")[0] for _ in range(count)] if 0 < size <= 64 else []
    names += [""] * (2 - min(len(names), 2))
    return names[0], names[1], names[2:]

def decode_extra_light(raw: bytes) -> tuple[float, bool]:
    """P$ExtraLight -> (light added to the object, whether the lights around it still count)."""
    reader = Reader(raw)
    return reader.float32(), reader.uint32() != 0

def decode_ambient(raw: bytes) -> tuple[float, float, float]:
    """RENDPARAMS -> the mission's ambient light on objects: char palette[16], then one f32 (the 20-byte form of Thief and System
    Shock 2) or a vec3 (Thief II and later)."""
    reader = Reader(raw)
    if len(raw) < 20: return (0.0, 0.0, 0.0)
    reader.skip(16)
    if len(raw) < 28:
        value = reader.float32()
        return (value, value, value)
    return reader.vec3f()

def decode_palette_name(raw: bytes) -> str:
    """RENDPARAMS -> the palette the mission uses (pal\\<name>.pcx), "" for the game's own."""
    return decode_name16(raw)

def decode_sunlight(raw: bytes) -> tuple[tuple, tuple] | None:
    """RENDPARAMS (Thief II and later) -> (direction to the sun, its color on objects), None when the mission has no sun.
    After the ambient light: i32 use sunlight, i32 quad, vec3 direction, f32 hue, saturation, brightness, vec3 color, vec3
    scaled color."""
    if len(raw) < 84: return None
    reader = Reader(raw)
    reader.skip(28)
    if reader.int32() == 0: return None
    reader.skip(4)
    direction = reader.vec3f()
    reader.skip(24)
    color = reader.vec3f()
    length = math.sqrt(sum(c * c for c in direction))
    if length < 1e-6: return None
    return tuple(c / length for c in direction), color

class LightData:
    """P$Light or P$AnimLight: what Blender can show of a light."""
    def __init__(self):
        self.brightness: float = 0.0
        self.offset: tuple = (0.0, 0.0, 0.0)
        self.radius: float = 0.0
        """0 for infinite."""
        self.inner_radius: float = 0.0
        self.animated: bool = False
        self.mode: int = 0
        self.min_brightness: float = 0.0
        self.max_brightness: float = 0.0
        self.time_rising_ms: int = 0
        self.time_falling_ms: int = 0
        self.inactive: bool = False
        self.light_index: int = -1
        """An animated light's entry in the world's light table (also what a cell's animated light list names), -1 for none."""
        self.current_brightness: float = 0.0
        """An animated light's brightness when the mission was saved."""

def decode_light(raw: bytes) -> LightData:
    """P$Light (20 or 28 bytes)."""
    reader = Reader(raw)
    light = LightData()
    light.brightness, light.offset, light.radius = reader.float32(), reader.vec3f(), reader.float32()
    if reader.remaining() >= 8:
        reader.uint32()
        light.inner_radius = reader.float32()
    return light

def decode_anim_light(raw: bytes) -> LightData:
    """P$AnimLight (68, 76 or 80 bytes). The brightness used is the maximum."""
    reader = Reader(raw)
    light = LightData()
    light.animated = True
    reader.float32()
    light.offset = reader.vec3f()
    reader.uint32()
    reader.skip(4)
    light.light_index = reader.short()
    light.mode = reader.short()
    light.time_rising_ms, light.time_falling_ms = reader.int32(), reader.int32()
    light.min_brightness, light.max_brightness = reader.float32(), reader.float32()
    light.current_brightness = reader.float32()
    reader.uint32()
    reader.int32()
    light.inactive = reader.uint32() != 0
    light.radius = reader.float32()
    reader.int32()
    if reader.remaining() >= 8:
        reader.uint32()
        light.inner_radius = reader.float32()
    light.brightness = light.max_brightness
    return light

class Attachment:
    """Where a creature carries an item: P$BeltLink / P$AltLink (28 bytes) on the creature, or the engine's default."""
    def __init__(self, joint: int, angles: tuple[float, float, float], offset: tuple[float, float, float]):
        self.joint = joint
        """The mesh joint the item follows."""
        self.angles = angles
        """Bank, pitch and heading in the joint's frame, radians."""
        self.offset = offset
        """From the joint, in the joint's frame."""

def decode_attachment(raw: bytes | None) -> Attachment:
    """P$BeltLink / P$AltLink: joint, three angles (65536 to the full turn), offset. Without one: at the hips, on the left side."""
    if raw is None: return Attachment(DEFAULT_ATTACHMENT_JOINT, DEFAULT_ATTACHMENT_ANGLES, DEFAULT_ATTACHMENT_OFFSET)
    reader = Reader(raw)
    joint = reader.uint32()
    angles = tuple((reader.int32() & 0xFFFF) * ANGLE_TO_RADIANS for _ in range(3))
    return Attachment(joint, angles, reader.vec3f())

def decode_light_color(raw: bytes) -> tuple[float, float]:
    """P$LightColor -> (hue, saturation)."""
    reader = Reader(raw)
    return reader.float32(), reader.float32()

def decode_texture_list(raw: bytes) -> tuple[list[str], list[tuple[str, str]]]:
    """TXLIST -> (families, [(family, texture name)]) indexed like the world's texture numbers."""
    reader = Reader(raw)
    reader.uint32()
    texture_count, family_count = reader.uint32(), reader.uint32()
    families = [reader.read_fixed_string(16).split("\0")[0] for _ in range(family_count)]
    textures = []
    for _ in range(texture_count):
        # 4 bytes, then the name: byte 0 is 1 for every texture in use (0 on the "null" entry, untraced), byte 1 the
        # family counted from 1, the last two always 0 in the shipped missions.
        reader.ubyte()
        family = reader.ubyte()
        reader.skip(2)
        name = reader.read_fixed_string(16).split("\0")[0]
        textures.append((families[family - 1] if 0 < family <= len(families) else "", name))
    return families, textures

# ------------------------------------------------------------------------------------------
# OBJECT DATABASE
# ------------------------------------------------------------------------------------------

class ObjectDatabase:
    """The objects of a mission over its gamesys: names, properties with inheritance, and each object's donor chain."""
    def __init__(self, mission: TagFile, gamesys: TagFile | None):
        self.files = [f for f in (mission, gamesys) if f is not None]
        """Mission first: its values override the gamesys's."""
        self.gamesys = gamesys
        self.property_cache: dict[str, dict[int, bytes]] = {}
        self.names: dict[int, str] = {}
        """Object -> name: the gamesys names its archetypes through SymName only, a mission adds OBJ_MAP."""
        for obj, raw in self.property_table("SymName").items():
            name = decode_sized_string(raw)
            if name: self.names[obj] = name
        for tag_file in reversed(self.files): self.names.update(self.own_objects(tag_file, tag_file.object_names()))
        self.donors: dict[int, list[int]] = {}
        """Object -> donors (archetype and meta-properties), highest priority first."""
        weighted: dict[int, list[tuple[int, int]]] = {}
        for tag_file in self.files:
            priorities = tag_file.link_data("MetaProp")
            for link, source, destination, _ in tag_file.links("MetaProp"):
                if tag_file is self.gamesys and source > 0: continue
                raw = priorities.get(link)
                priority = decode_u32(raw) if raw else 0
                entry = weighted.setdefault(source, [])
                if not any(d == destination for _, d in entry): entry.append((priority, destination))
        for obj, entries in weighted.items(): self.donors[obj] = [d for _, d in sorted(entries, key=lambda e: -e[0])]
        self.archetype_ids: dict[str, int] = {name.lower(): obj for obj, name in self.names.items() if obj < 0}
        """Lower-case archetype name -> id."""

    def own_objects(self, tag_file: TagFile, table: dict) -> dict:
        """A file's {object: value} table, without the concrete objects left over in a gamesys (see the banner)."""
        if tag_file is not self.gamesys: return table
        return {obj: value for obj, value in table.items() if obj < 0}

    def property_table(self, name: str) -> dict[int, bytes]:
        """Object -> raw data of a property, mission over gamesys."""
        table = self.property_cache.get(name)
        if table is None:
            table = {}
            for tag_file in reversed(self.files): table.update(self.own_objects(tag_file, tag_file.properties(name)))
            self.property_cache[name] = table
        return table

    def lookup(self, obj: int, name: str, inherit: bool = True) -> bytes | None:
        """A property of an object, from the object or (with inherit) from its donors, depth first by priority. The
        properties in NOT_INHERITED always come from the object alone, as in the engine."""
        table = self.property_table(name)
        if not inherit or name in NOT_INHERITED: return table.get(obj)
        seen = set()
        stack = [obj]
        while stack:
            current = stack.pop(0)
            if current in seen: continue
            seen.add(current)
            if current in table: return table[current]
            stack[0:0] = self.donors.get(current, [])
        return None

    def ancestors(self, obj: int) -> list[int]:
        """Every donor of an object, nearest first."""
        out, seen, queue = [], {obj}, list(self.donors.get(obj, []))
        while queue:
            current = queue.pop(0)
            if current in seen: continue
            seen.add(current)
            out.append(current)
            queue.extend(self.donors.get(current, []))
        return out

    def archetype(self, obj: int) -> int:
        """The object's archetype: its lowest-priority donor (meta-properties sit above it), 0 when it has none."""
        donors = self.donors.get(obj, [])
        return donors[-1] if donors else 0

    def name(self, obj: int) -> str:
        """The object's name: its own OBJ_MAP / SymName name, else "<archetype> (<id>)"."""
        if obj in self.names: return self.names[obj]
        sym = self.property_table("SymName").get(obj)
        if sym: return decode_sized_string(sym)
        arch = self.archetype(obj)
        return f"{self.names.get(arch, 'Object')} ({obj})"

# ------------------------------------------------------------------------------------------
# TEXTURE ARCHETYPES
#   The gamesys has an archetype for every world texture, "t_fam/<family>/<texture>", for the properties a texture needs.
#   P$AnimTex (8 bytes): u32 milliseconds per frame, u32 flags (1 starts over at the end, else it runs back and forth, 2 random,
#   4 backwards). A texture is animated when <name>_1 exists; without the property it plays 250 ms per frame, over and over.
# ------------------------------------------------------------------------------------------

ANIMATION_WRAP, ANIMATION_REVERSE = 1, 4

class TextureArchetypes:
    """Finds the properties of world textures."""
    def __init__(self, db: ObjectDatabase):
        self.db = db
        self.numbers = {name.lower(): number for number, name in db.names.items() if name.lower().startswith("t_fam/")}

    def lookup(self, family: str, texture: str, prop: str) -> bytes | None:
        number = self.numbers.get(f"t_fam/{family}/{texture}".lower())
        return self.db.lookup(number, prop) if number is not None else None

def decode_animated_texture(raw: bytes) -> tuple[float, set[str]]:
    """AnimTex -> (seconds per frame, modes named like in the material scripts)."""
    reader = Reader(raw)
    milliseconds, flags = reader.uint32(), reader.uint32()
    modes = {"WRAP" if flags & ANIMATION_WRAP else "PINGPONG"}
    if flags & ANIMATION_REVERSE: modes.add("REVERSE")
    return max(milliseconds, 1) / 1000.0, modes
