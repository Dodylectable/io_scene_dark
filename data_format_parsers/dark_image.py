# ==========================================================================================
#   DARK ENGINE TEXTURES (GIF and PCX)
#       The original games keep object and mesh textures as 8-bit GIF (obj\txt16, mesh\txt16)
#       and world textures as PCX (fam\<family>\). Blender reads neither, so they're decoded
#       here to RGBA. The remaster's DDS textures load through Blender itself.
#
#   GIF: "GIF87a" / "GIF89a", logical screen, optional global palette, extensions (a graphic control extension can name a
#       transparent index), then the first image: descriptor, optional local palette, LZW data in sub-blocks (interlace honored).
#   PCX: 128-byte header (manufacturer 10, version, encoding 1 = RLE, bits per pixel, window x0 y0 x1 y1, etc., planes at 65,
#       bytes per line at 66), RLE scan lines; 8-bit single-plane files end with 0x0C and a 768-byte palette, 24-bit files
#       store three planes per line.
#   TGA: 18-byte header (id length, color map, type 2 uncompressed / 10 RLE, etc., u16 width, height at 12, bits at 16, descriptor
#       at 17: bit 5 set = top row first), then B, G, R(, A) texels. Thief II's moons are 32-bit ones.
#   Palette index 0 is the engine's transparent color; the importer decides whether to honor it.
# ==========================================================================================

from ..io import Reader

class DecodedImage:
    """An image as RGBA bytes, top row first."""
    def __init__(self, width: int, height: int, rgba: bytes, has_transparency: bool, indices: bytes = b""):
        self.width = width
        self.height = height
        self.rgba = rgba
        self.has_transparency = has_transparency
        self.indices = indices
        """The palette indices of a paletted PCX, one byte per texel (the clouds use them as opacity)."""

def expand_palette(indices: bytes, palette: list[tuple[int, int, int]], transparent: set[int]) -> tuple[bytes, bool]:
    """Indexed pixels -> RGBA, and whether any pixel came out transparent."""
    lookup = []
    for i in range(256):
        r, g, b = palette[i] if i < len(palette) else (0, 0, 0)
        lookup.append(bytes((r, g, b, 0 if i in transparent else 255)))
    out = b"".join(lookup[i] for i in indices)
    used = set(indices)
    return out, any(i in used for i in transparent)

# ------------------------------------------------------------------------------------------
# GIF
# ------------------------------------------------------------------------------------------

def read_palette(reader: Reader, count: int) -> list[tuple[int, int, int]]:
    raw = reader.read_raw(3 * count)
    return [(raw[3 * i], raw[3 * i + 1], raw[3 * i + 2]) for i in range(count)]

def read_sub_blocks(reader: Reader) -> bytes:
    """Concatenate data sub-blocks up to the zero-length terminator."""
    parts = []
    while True:
        size = reader.ubyte()
        if size == 0: break
        parts.append(reader.read_raw(size))
    return b"".join(parts)

def lzw_decode(data: bytes, minimum_code_size: int, pixel_count: int) -> bytes:
    """GIF's variable-width LZW."""
    clear = 1 << minimum_code_size
    end = clear + 1
    code_size = minimum_code_size + 1
    table = [bytes((i,)) for i in range(clear)] + [b"", b""]
    out = bytearray()
    previous = None
    bit_buffer = bit_count = 0
    position = 0
    while len(out) < pixel_count:
        while bit_count < code_size:
            if position >= len(data): return bytes(out[:pixel_count]).ljust(pixel_count, b"\0")
            bit_buffer |= data[position] << bit_count
            position += 1
            bit_count += 8
        code = bit_buffer & ((1 << code_size) - 1)
        bit_buffer >>= code_size
        bit_count -= code_size
        if code == clear:
            table = table[:clear + 2]
            code_size = minimum_code_size + 1
            previous = None
            continue
        if code == end: break
        if previous is None:
            entry = table[code] if code < len(table) else b""
            out += entry
            previous = entry
            continue
        if code < len(table): entry = table[code]
        elif code == len(table): entry = previous + previous[:1]
        else: break
        out += entry
        if len(table) < 4096:
            table.append(previous + entry[:1])
            if len(table) == (1 << code_size) and code_size < 12: code_size += 1
        previous = entry
    return bytes(out[:pixel_count]).ljust(pixel_count, b"\0")

def decode_gif(data: bytes, zero_transparent: bool) -> DecodedImage:
    reader = Reader(data)
    if reader.read_raw(6)[:3] != b"GIF": raise ValueError("Not a GIF")
    reader.ushort(); reader.ushort()
    flags = reader.ubyte()
    reader.ubyte(); reader.ubyte()
    palette = read_palette(reader, 2 << (flags & 7)) if flags & 0x80 else []
    transparent = {0} if zero_transparent else set()
    while reader.remaining() > 0:
        block = reader.ubyte()
        if block == 0x21:
            label = reader.ubyte()
            payload = read_sub_blocks(reader)
            if label == 0xF9 and len(payload) >= 4 and payload[0] & 1: transparent.add(payload[3])
        elif block == 0x2C:
            reader.ushort(); reader.ushort()
            width, height = reader.ushort(), reader.ushort()
            image_flags = reader.ubyte()
            if image_flags & 0x80: palette = read_palette(reader, 2 << (image_flags & 7))
            minimum_code_size = reader.ubyte()
            indices = lzw_decode(read_sub_blocks(reader), minimum_code_size, width * height)
            if image_flags & 0x40:
                rows = [indices[y * width:(y + 1) * width] for y in range(height)]
                order = list(range(0, height, 8)) + list(range(4, height, 8)) + list(range(2, height, 4)) + list(range(1, height, 2))
                fixed = [b""] * height
                for source, target in enumerate(order): fixed[target] = rows[source]
                indices = b"".join(fixed)
            rgba, has_alpha = expand_palette(indices, palette, transparent)
            return DecodedImage(width, height, rgba, has_alpha)
        elif block == 0x3B: break
        else: raise ValueError(f"Bad GIF block {block:#x}")
    raise ValueError("GIF without an image")

# ------------------------------------------------------------------------------------------
# PCX
# ------------------------------------------------------------------------------------------

def decode_tga(data: bytes) -> DecodedImage | None:
    """An uncompressed 24 or 32-bit TGA; None for the other kinds."""
    reader = Reader(data)
    id_length, color_map, kind = reader.ubyte(), reader.ubyte(), reader.ubyte()
    width, height, bits, descriptor = reader.seek(12).ushort(), reader.ushort(), reader.ubyte(), reader.ubyte()
    size = bits // 8
    if color_map or kind != 2 or size not in (3, 4) or not width or not height or 18 + id_length + width * height * size > len(data): return None
    reader.seek(18 + id_length)
    texels = reader.read_raw(width * height * size)
    rgba = bytearray(b"\xff" * (width * height * 4))
    rgba[0::4], rgba[1::4], rgba[2::4] = texels[2::size], texels[1::size], texels[0::size]
    if size == 4: rgba[3::4] = texels[3::4]
    if not descriptor & 0x20: rgba = b"".join(rgba[y * width * 4:(y + 1) * width * 4] for y in range(height - 1, -1, -1))
    return DecodedImage(width, height, bytes(rgba), size == 4)

def decode_pcx(data: bytes, zero_transparent: bool) -> DecodedImage:
    reader = Reader(data)
    if reader.ubyte() != 10: raise ValueError("Not a PCX")
    reader.ubyte()
    encoding, bits = reader.ubyte(), reader.ubyte()
    x0, y0, x1, y1 = reader.ushort(), reader.ushort(), reader.ushort(), reader.ushort()
    width, height = x1 - x0 + 1, y1 - y0 + 1
    planes = data[65]
    line_bytes = Reader(data).seek(66).ushort()
    total = line_bytes * planes * height
    out = bytearray()
    position = 128
    end = len(data) - 769 if bits == 8 and planes == 1 and len(data) >= 769 and data[-769] == 0x0C else len(data)
    while len(out) < total and position < end:
        value = data[position]; position += 1
        if encoding == 1 and value & 0xC0 == 0xC0:
            count = value & 0x3F
            if position >= len(data): break
            out += bytes((data[position],)) * count
            position += 1
        else: out.append(value)
    out = bytes(out[:total]).ljust(total, b"\0")
    if bits == 8 and planes == 1:
        palette_raw = data[-768:] if end != len(data) else bytes(range(256)) * 3
        palette = [(palette_raw[3 * i], palette_raw[3 * i + 1], palette_raw[3 * i + 2]) for i in range(256)]
        indices = b"".join(out[y * line_bytes:y * line_bytes + width] for y in range(height))
        rgba, has_alpha = expand_palette(indices, palette, {0} if zero_transparent else set())
        return DecodedImage(width, height, rgba, has_alpha, indices)
    if bits == 8 and planes >= 3:
        rgba = bytearray()
        for y in range(height):
            row = out[y * line_bytes * planes:(y + 1) * line_bytes * planes]
            for x in range(width):
                rgba += bytes((row[x], row[line_bytes + x], row[2 * line_bytes + x], row[3 * line_bytes + x] if planes > 3 else 255))
        return DecodedImage(width, height, bytes(rgba), planes > 3)
    raise ValueError(f"Unsupported PCX ({bits} bits, {planes} planes)")

# ------------------------------------------------------------------------------------------
# ENTRY POINTS
# ------------------------------------------------------------------------------------------

def decode_image(data: bytes, zero_transparent: bool = True) -> DecodedImage | None:
    """Decode a GIF or PCX texture by its content, not its extension: a few ".gif" files are really PCX, TIFF or PSD. None for
    anything else (DDS, PNG, TIFF, PSD), which Blender loads itself, and for the 1-bit EGA PCX of two Thief II sky images."""
    if data[:3] == b"GIF": return decode_gif(data, zero_transparent)
    if data[:1] == b"\x0a" and len(data) > 128 and data[3] == 8: return decode_pcx(data, zero_transparent)
    return None

DDS_REQUIRED_FLAGS = 0x1 | 0x2 | 0x4 | 0x1000
"""Header flags every DDS has to set: caps, height, width, pixel format."""

def repair_dds(data: bytes) -> bytes:
    """System Shock 2's remaster leaves the caps and pixel format flags out of its DDS headers, although both fields are filled
    in; Blender refuses such a file. Returns the same data object when nothing needs repairing."""
    if data[:4] != b"DDS " or len(data) < 128: return data
    reader = Reader(data)
    reader.seek(8)
    flags = reader.uint32()
    if flags & DDS_REQUIRED_FLAGS == DDS_REQUIRED_FLAGS: return data
    return data[:8] + (flags | DDS_REQUIRED_FLAGS).to_bytes(4, "little") + data[12:]

def image_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from a GIF / PCX header without decoding it (the original texel size the world coordinates are
    based on)."""
    reader = Reader(data)
    if data[:3] == b"GIF" and len(data) >= 10: return reader.seek(6).ushort(), reader.ushort()
    if data[:1] == b"\x0a" and len(data) >= 12:
        x0, y0, x1, y1 = reader.seek(4).ushort(), reader.ushort(), reader.ushort(), reader.ushort()
        return x1 - x0 + 1, y1 - y0 + 1
    if data[:4] == b"DDS " and len(data) >= 20: return reader.seek(16).uint32(), reader.seek(12).uint32()
    return None
