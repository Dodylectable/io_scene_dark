# ==========================================================================================
#   SKY
#       The engine draws the sky around the camera, wherever a sky polygon is in view: a box of
#       six textures, stars on black, or Thief II's layered sky (gradient, stars, moons, clouds,
#       skyline). All three are painted here into one image of the whole sky (longitude across,
#       latitude up), which the sky polygons show by view direction, so they look like the
#       windows onto the sky they are in the game from any spot.
#
#   Sky box, seen from the middle of a cube of half-size 1, image row 0 on top:
#       t (+Z): u = (x + 1) / 2, v = (y + 1) / 2        b (-Z): u = (x + 1) / 2, v = (1 - y) / 2
#       e (+Y): u = (x + 1) / 2                          w (-Y): u = (1 - x) / 2
#       n (-X): u = (y + 1) / 2                          s (+X): u = (1 - y) / 2        sides: v = (1 - z) / 2
# ==========================================================================================

import bpy, math, random
import numpy as np
from ..data_format_parsers.dark_image import decode_image, decode_tga
from ..data_format_parsers.dark_sky import METHOD_ADD, NewSky, SKY_COLOR_LATITUDES, read_star_catalog
from ..data_format_parsers.dark_tagfile import SKY_BOX_SIDES
from .texture_handler import TextureCache

SKY_FOLDERS = ["fam/skyhw", "fam/sky"]
STAR_SIZE = math.radians(0.16)
"""Radius of a star dot: about three pixels on the screens of the day."""
STAR_SKY_COUNT = 1500
"""Stars of the plain star sky. The game scatters its own at random each time, so theirs can't be matched one by one."""

# ------------------------------------------------------------------------------------------
# IMAGE HELPERS
# ------------------------------------------------------------------------------------------

def sky_directions(width: int, height: int) -> np.ndarray:
    """The unit direction of every texel (height, width, 3), bottom row first, as Blender's Environment Texture maps them."""
    longitude = -((np.arange(width) + 0.5) / width - 0.5) * 2.0 * np.pi
    latitude = ((np.arange(height) + 0.5) / height - 0.5) * np.pi
    flat = np.cos(latitude)[:, None]
    out = np.empty((height, width, 3), dtype=np.float32)
    out[:, :, 0] = flat * np.cos(longitude)
    out[:, :, 1] = flat * np.sin(longitude)
    out[:, :, 2] = np.sin(latitude)[:, None]
    return out

def image_pixels(image: bpy.types.Image) -> np.ndarray:
    """An image as (height, width, 4) floats, top row first."""
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return pixels.reshape(height, width, 4)[::-1]

def sample(pixels: np.ndarray, u: np.ndarray, v: np.ndarray, wrap: bool = False) -> np.ndarray:
    """Bilinear texels at u, v (0 to 1, v down)."""
    height, width = pixels.shape[:2]
    x, y = u * width - 0.5, v * height - 0.5
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    def texel(ix, iy):
        if wrap: return pixels[iy % height, ix % width]
        return pixels[np.clip(iy, 0, height - 1), np.clip(ix, 0, width - 1)]
    top = texel(x0, y0) * (1 - fx) + texel(x0 + 1, y0) * fx
    bottom = texel(x0, y0 + 1) * (1 - fx) + texel(x0 + 1, y0 + 1) * fx
    return top * (1 - fy) + bottom * fy

def direction_vector(latitude: float, longitude: float) -> np.ndarray:
    """Straight up turned about Y by the latitude, then about Z by the longitude (degrees)."""
    a, b = math.radians(latitude), math.radians(longitude)
    return np.array((math.sin(a) * math.cos(b), math.sin(a) * math.sin(b), math.cos(a)), dtype=np.float32)

def tint(colors: np.ndarray, color: tuple, degree: np.ndarray, method: int) -> np.ndarray:
    """Add a color to colors or blend them towards it, by degree (0 to 1)."""
    color = np.array(color, dtype=np.float32)
    degree = degree[..., None]
    if method == METHOD_ADD: return 1.0 - (1.0 - colors) * (1.0 - color * degree)
    return colors * (1.0 - degree) + color * degree

def blend(canvas: np.ndarray, mask: np.ndarray, colors: np.ndarray, alpha: np.ndarray) -> None:
    """Lay colors over the texels a mask picks."""
    canvas[mask] = canvas[mask] * (1.0 - alpha[..., None]) + colors * alpha[..., None]

# ------------------------------------------------------------------------------------------
# LAYERS
# ------------------------------------------------------------------------------------------

def paint_box(sky: str, textures: TextureCache) -> np.ndarray | None:
    images = {side: textures.find(SKY_FOLDERS, f"{sky}{side}")[0] for side in SKY_BOX_SIDES}
    faces = {side: image_pixels(image)[:, :, :3] for side, image in images.items() if image and image.size[0]}
    if not faces: return None
    print(f"Sky: box {sky} ({len(faces)} of 6 textures)")
    width = min(4096, max(1024, 4 * max(face.shape[1] for face in faces.values())))
    directions = sky_directions(width, width // 2)
    canvas = np.zeros(directions.shape, dtype=np.float32)
    size = np.abs(directions)
    x, y, z = np.moveaxis(directions / size.max(axis=2, keepdims=True), 2, 0)
    axis = size.argmax(axis=2)
    half = lambda value: (value + 1.0) * 0.5
    for side, mask, u, v in (("t", (axis == 2) & (z > 0), half(x), half(y)), ("b", (axis == 2) & (z < 0), half(x), half(-y)),
                             ("e", (axis == 1) & (y > 0), half(x), half(-z)), ("w", (axis == 1) & (y < 0), half(-x), half(-z)),
                             ("n", (axis == 0) & (x < 0), half(y), half(-z)), ("s", (axis == 0) & (x > 0), half(-y), half(-z))):
        if side in faces: canvas[mask] = sample(faces[side], u[mask], v[mask])
    for image in {image for image in images.values() if image}:
        if image.users == 0: textures.forget(image)
    return canvas

def paint_star(canvas: np.ndarray, directions: np.ndarray, star: np.ndarray, color: tuple, alpha: float) -> None:
    height, width = canvas.shape[:2]
    latitude = math.asin(max(-1.0, min(1.0, float(star[2]))))
    row = int((latitude / math.pi + 0.5) * height)
    column = int((0.5 - math.atan2(float(star[1]), float(star[0])) / (2.0 * math.pi)) * width)
    rows = max(1, int(STAR_SIZE / math.pi * height) + 1)
    columns = min(width // 2, max(1, int(STAR_SIZE / max(math.cos(latitude), 0.01) / (2.0 * math.pi) * width) + 1))
    ys = np.arange(max(0, row - rows), min(height, row + rows + 1))
    xs = np.arange(column - columns, column + columns + 1) % width
    window = np.ix_(ys, xs)
    distance = np.arccos(np.clip(directions[window] @ star, -1.0, 1.0))
    weight = np.clip(1.5 - distance / STAR_SIZE, 0.0, 1.0)[..., None] * alpha
    canvas[window] = canvas[window] * (1.0 - weight) + np.array(color, dtype=np.float32) * weight

def paint_star_sky() -> np.ndarray:
    print("Sky: stars")
    directions = sky_directions(4096, 2048)
    canvas = np.zeros(directions.shape, dtype=np.float32)
    scatter = random.Random(1998)
    for _ in range(STAR_SKY_COUNT):
        star = np.array([scatter.gauss(0.0, 1.0) for _ in range(3)], dtype=np.float32)
        length = float(np.linalg.norm(star))
        if length < 1e-3: continue
        paint_star(canvas, directions, star / length, (1.0, 1.0, 1.0), scatter.choice((0.35, 0.5, 0.7, 0.95)))
    return canvas

def read_sky_texture(textures: TextureCache, name: str):
    """A new sky texture decoded to a DecodedImage (stored names may lack their extension)."""
    stem = name.replace("\\", "/").split("/")[-1].rsplit(".", 1)[0]
    found = textures.find_file(SKY_FOLDERS, stem, (".tga", ".pcx", ".gif")) if stem else None
    if found is None:
        if stem: print(f"WARNING: Sky texture {stem} not found")
        return None
    return decode_tga(found[1]) if found[0].lower().endswith(".tga") else decode_image(found[1])

def paint_new_sky(sky: NewSky, textures: TextureCache) -> np.ndarray:
    directions = sky_directions(4096, 2048)
    x, y, z = np.moveaxis(directions, 2, 0)
    gradient = sky.gradient
    latitude = np.degrees(np.arccos(np.clip(z[:, 0], -1.0, 1.0)))
    stops = [*SKY_COLOR_LATITUDES, max(gradient.dip, 90.01)]
    canvas = np.empty(directions.shape, dtype=np.float32)
    for channel in range(3):
        canvas[:, :, channel] = np.interp(latitude, stops, [color[channel] for color in gradient.colors])[:, None]
    if gradient.glow_angle > 0.0 and max(gradient.glow_color) > 0.0:
        edge = math.cos(math.radians(gradient.glow_angle * 0.5))
        dot = directions @ direction_vector(gradient.glow_latitude, gradient.glow_longitude)
        canvas = tint(canvas, gradient.glow_color, np.clip((dot - edge) / max(1.0 - edge, 1e-6) * gradient.glow_scale, 0.0, 1.0), gradient.glow_method)
    layers = ["gradient"]

    if sky.stars:
        data = textures.locator.read("fam/skyhw/stars.bin")
        lowest = math.sin(math.radians(90.0 - gradient.dip))
        a, b = math.cos(math.radians(42.0)), math.sin(math.radians(42.0))
        full = max(sky.stars.maximum_intensity, 1e-6)
        shown = 0
        for sx, sy, sz, magnitude in read_star_catalog(data) if data else ():
            brightness = 1.0 - magnitude
            # The catalog's sky turned half around Y, then 42 degrees about X.
            sx, sy, sz = -sx, sy * a + sz * b, sy * b - sz * a
            if sz < lowest or brightness < 1.0 - sky.stars.density: continue
            length = math.sqrt(sx * sx + sy * sy + sz * sz) or 1.0
            star = np.array((sx / length, sy / length, sz / length), dtype=np.float32)
            row = min(2047, int((math.asin(float(star[2])) / math.pi + 0.5) * 2048))
            column = min(4095, int((0.5 - math.atan2(star[1], star[0]) / (2.0 * math.pi)) * 4096))
            behind = min(full, float(canvas[row, column].max()))
            paint_star(canvas, directions, star, (1.0, 1.0, 1.0), min(1.0, max(0.0, (64.0 + 191.0 * brightness * (1.0 - behind / full)) / 255.0)))
            shown += 1
        layers.append(f"{shown} stars")

    for celestial in sky.celestials:
        decoded = read_sky_texture(textures, celestial.texture)
        if decoded is None: continue
        # Into the frame where the object is straight up: undo the longitude, the latitude, then its own turn. Its quad's
        # corners sit on the axes there, half the angular size from the middle.
        a, b, c = math.radians(celestial.latitude), math.radians(celestial.longitude), math.radians(celestial.rotation + 45.0)
        px, py = x * math.cos(b) + y * math.sin(b), y * math.cos(b) - x * math.sin(b)
        px, pz = px * math.cos(a) - z * math.sin(a), px * math.sin(a) + z * math.cos(a)
        px, py = px * math.cos(c) + py * math.sin(c), py * math.cos(c) - px * math.sin(c)
        mask = pz > 0.01
        reach = math.tan(math.radians(max(celestial.angle, 0.01)) * 0.5)
        px, py = np.where(mask, px, 0) / np.where(mask, pz, 1) / reach, np.where(mask, py, 0) / np.where(mask, pz, 1) / reach
        u, v = (px + 1.0 - py) * 0.5, (px + 1.0 + py) * 0.5
        mask &= (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)
        pixels = np.frombuffer(decoded.rgba, dtype=np.uint8).reshape(decoded.height, decoded.width, 4).astype(np.float32) / 255.0
        texels = sample(pixels, u[mask], v[mask])
        color = np.array(celestial.color, dtype=np.float32)
        colors = np.broadcast_to(color, texels[:, :3].shape) if celestial.alpha_texture else texels[:, :3] * color
        blend(canvas, mask, colors, texels[:, 3] * celestial.alpha)
        layers.append(celestial.texture)

    clouds = sky.clouds
    decoded = read_sky_texture(textures, clouds.texture) if clouds and clouds.tile_size > 0 and clouds.tiles > 0 else None
    if decoded is not None:
        half = clouds.tiles * clouds.tile_size * 0.5
        up = np.maximum(z, 1e-4)
        px, py = x / up * clouds.height, y / up * clouds.height
        distance = np.hypot(px, py)
        mask = (z > 0) & (distance < half)
        # Full opacity in the middle, fading out over the outermost subtiles.
        fade = clouds.fade_subtiles * clouds.tile_size / max(clouds.subtiles, 1)
        opacity = np.clip((half - distance[mask]) / fade, 0.0, 1.0) if fade > 0 else np.ones(int(mask.sum()), dtype=np.float32)
        u, v = (px[mask] + half) / clouds.tile_size, -(py[mask] + half) / clouds.tile_size
        if clouds.alpha_texture and decoded.indices:
            # The palette index is the opacity, 0 to 15.
            index = np.frombuffer(decoded.indices, dtype=np.uint8).reshape(decoded.height, decoded.width, 1).astype(np.float32)
            opacity = opacity * sample(np.minimum(index, 15.0) / 15.0, u, v, True)[:, 0]
            colors = np.ones((len(u), 3), dtype=np.float32)
        else:
            pixels = np.frombuffer(decoded.rgba, dtype=np.uint8).reshape(decoded.height, decoded.width, 4).astype(np.float32) / 255.0
            texels = sample(pixels, u, v, True)
            colors, opacity = texels[:, :3], opacity * texels[:, 3]
        light = np.broadcast_to(np.array(clouds.color, dtype=np.float32), colors.shape)
        glow_color, glow_method, glow_scale = clouds.glow
        if clouds.glow_angle > 0.0 and max(glow_color) > 0.0:
            edge = (math.cos(math.radians(clouds.glow_angle)) + 1.0) * 0.5
            facing = (directions[mask] @ direction_vector(clouds.glow_latitude, clouds.glow_longitude) + 1.0) * 0.5
            light = tint(light, glow_color, np.clip((facing - edge) / max(1.0 - edge, 1e-6) * glow_scale, 0.0, 1.0), glow_method)
        blend(canvas, mask, colors * light, opacity * clouds.alpha)
        layers.append(clouds.texture)

    distant = sky.distant
    if distant and distant.textures and distant.panels > 0 and distant.panels_per_texture > 0:
        images = [image for image in (read_sky_texture(textures, name) for name in distant.textures) if image is not None]
        if images:
            panel = np.mod(-np.arctan2(y, x) / (2.0 * np.pi), 1.0) * distant.panels
            strip = np.floor(panel / distant.panels_per_texture).astype(np.int64) % len(images)
            u = np.mod(panel, distant.panels_per_texture) / distant.panels_per_texture
            slope = lambda degrees: 1.0 / math.tan(math.radians(min(max(degrees, 0.1), 179.9)))
            top, bottom = slope(distant.top_latitude), slope(distant.bottom_latitude)
            v = (top - z / np.maximum(np.hypot(x, y), 1e-6)) / max(top - bottom, 1e-6)
            for number, image in enumerate(images):
                mask = (strip == number) & (v >= 0) & (v <= 1)
                pixels = np.frombuffer(image.rgba, dtype=np.uint8).reshape(image.height, image.width, 4).astype(np.float32) / 255.0
                texels = sample(pixels, u[mask], v[mask])
                blend(canvas, mask, texels[:, :3] * np.array(distant.color, dtype=np.float32), texels[:, 3] * distant.alpha)
            layers.append("/".join(distant.textures))
    print(f"Sky: {', '.join(layers)}")
    return canvas

# ------------------------------------------------------------------------------------------
# MATERIAL
# ------------------------------------------------------------------------------------------

def build_sky_material(name: str, canvas: np.ndarray) -> bpy.types.Material:
    """The material of the sky polygons: the sky image looked up by the direction from the camera through the polygon, in the
    level's own space (so the sky turns with the level's root)."""
    height, width = canvas.shape[:2]
    pixels = np.ones((height, width, 4), dtype=np.float32)
    pixels[:, :, :3] = np.clip(canvas, 0.0, 1.0)
    image = bpy.data.images.new(f"{name}_Sky", width, height, alpha=False)
    image.pixels.foreach_set(pixels.ravel())
    image.pack()
    material = bpy.data.materials.new(f"{name}_Sky")
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    nodes.clear()
    geometry = nodes.new("ShaderNodeNewGeometry")
    geometry.location = (-700, 0)
    flip = nodes.new("ShaderNodeVectorMath")
    flip.operation = 'SCALE'
    flip.inputs["Scale"].default_value = -1.0
    flip.location = (-500, 0)
    transform = nodes.new("ShaderNodeVectorTransform")
    transform.vector_type, transform.convert_from, transform.convert_to = 'VECTOR', 'WORLD', 'OBJECT'
    transform.location = (-300, 0)
    texture = nodes.new("ShaderNodeTexEnvironment")
    texture.image = image
    texture.location = (-100, 0)
    emission = nodes.new("ShaderNodeEmission")
    emission.location = (200, 0)
    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)
    links.new(geometry.outputs["Incoming"], flip.inputs[0])
    links.new(flip.outputs[0], transform.inputs[0])
    links.new(transform.outputs[0], texture.inputs["Vector"])
    links.new(texture.outputs["Color"], emission.inputs["Color"])
    links.new(emission.outputs[0], output.inputs["Surface"])
    average = canvas.mean(axis=(0, 1))
    material.diffuse_color = (*(float(channel) ** 2.2 for channel in average), 1.0)
    return material

def build_sky(name: str, sky: str, stars: bool, new_sky: NewSky, textures: TextureCache) -> bpy.types.Material:
    """The sky material of a mission: Thief II's layered sky when it's on, else the box or the stars its sky mode names."""
    if new_sky.enabled: canvas = paint_new_sky(new_sky, textures)
    else:
        canvas = paint_box(sky, textures) if sky and not stars else None
        if canvas is None:
            if not stars: print(f"WARNING: No textures found for the sky {sky or '(unnamed)'}; stars are shown instead")
            canvas = paint_star_sky()
    return build_sky_material(name, canvas)
