# ==========================================================================================
#   GAME LIGHTING
#       The engine has no physically based lighting: a wall shows its texture times its
#       lightmap, an object its texture times a light worked out per vertex from the lights
#       that reach the cell it stands in. The materials built here do the same with an
#       Emission shader, so a level looks like the game without a single Blender light.
#
#   World:   color = texture * (static lightmap + animated layers) * light factor
#   Objects: color = texture * clamp(ambient + sum of light color * max(dot(normal, to light), 0) / distance + illumination)
#
#   The game multiplies the colors as stored (sRGB). In Blender's linear colors that's the texture times the light raised to
#   2.2; an sRGB lightmap image gets that from its color space.
#
#   Objects share their materials and models, so each placement carries its own light in custom properties, which the "Dark
#   Object Light" node group reads: light_ambient, and direction + color of the three strongest lights (EEVEE allows a material
#   eight such attributes). Weaker lights go into the ambient light at half strength. A model placed by hand has none of
#   these properties and shows at full brightness.
# ==========================================================================================

import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from ..data_format_parsers.dark_worldrep import WorldRep

DISPLAY_GAMMA = 2.2
OBJECT_LIGHT_GROUP = "Dark Object Light"
DIRECTIONAL_LIGHTS = 3
SUN_DISTANCE = 125.0
"""The engine lights objects by the sun as if it were a light this far away."""
RAY_MARGIN = 0.5
"""How far from the object a wall may be and still not count as shadowing it (torches sit on their wall)."""
CELL_OFFSETS = ((0, 0, 0), (0, 0, 0.5), (0, 0, -0.5), (0.5, 0, 0), (-0.5, 0, 0), (0, 0.5, 0), (0, -0.5, 0), (0, 0, 2), (0, 0, -2),
                (1.5, 0, 0), (-1.5, 0, 0), (0, 1.5, 0), (0, -1.5, 0))
"""An object's origin can sit in the floor or the wall it's on: where to look for its cell, nearest first."""

# ------------------------------------------------------------------------------------------
# MATERIALS
# ------------------------------------------------------------------------------------------

def math_node(nodes, operation: str, location: tuple, value: float | None = None):
    node = nodes.new("ShaderNodeVectorMath")
    node.operation = operation
    node.location = location
    if value is not None: node.inputs[1].default_value = (value, value, value)
    return node

def object_light_group() -> bpy.types.NodeTree:
    """The node group that turns a placement's light properties into the light on the surface (see the banner)."""
    group = bpy.data.node_groups.get(OBJECT_LIGHT_GROUP)
    if group: return group
    group = bpy.data.node_groups.new(OBJECT_LIGHT_GROUP, "ShaderNodeTree")
    group.interface.new_socket("Illumination", in_out='INPUT', socket_type='NodeSocketFloat')
    group.interface.new_socket("Light", in_out='OUTPUT', socket_type='NodeSocketColor')
    nodes, links = group.nodes, group.links
    def attribute(name, location):
        node = nodes.new("ShaderNodeAttribute")
        node.attribute_type = 'INSTANCER'
        node.attribute_name = name
        node.location = location
        return node
    source = nodes.new("NodeGroupInput")
    source.location = (-300, 500)
    geometry = nodes.new("ShaderNodeNewGeometry")
    geometry.location = (-900, 100)
    ambient = attribute("light_ambient", (-300, 300))
    total = ambient.outputs["Vector"]
    for i in range(1, DIRECTIONAL_LIGHTS + 1):
        y = 100 - 350 * i
        direction, color = attribute(f"light_dir_{i}", (-900, y)), attribute(f"light_color_{i}", (-900, y - 170))
        dot = math_node(nodes, 'DOT_PRODUCT', (-650, y))
        links.new(geometry.outputs["Normal"], dot.inputs[0])
        links.new(direction.outputs["Vector"], dot.inputs[1])
        facing = nodes.new("ShaderNodeMath")
        facing.operation = 'MAXIMUM'
        facing.location = (-450, y)
        facing.inputs[1].default_value = 0.0
        links.new(dot.outputs["Value"], facing.inputs[0])
        scale = math_node(nodes, 'SCALE', (-250, y))
        links.new(color.outputs["Vector"], scale.inputs[0])
        links.new(facing.outputs[0], scale.inputs["Scale"])
        add = math_node(nodes, 'ADD', (0, 100 - 150 * i))
        links.new(total, add.inputs[0])
        links.new(scale.outputs[0], add.inputs[1])
        total = add.outputs[0]
    # No light properties at all: full brightness.
    lit = nodes.new("ShaderNodeMix")
    lit.data_type = 'VECTOR'
    lit.location = (200, 100)
    links.new(ambient.outputs["Alpha"], lit.inputs[0])
    lit.inputs[4].default_value = (1.0, 1.0, 1.0)
    links.new(total, lit.inputs[5])
    glow = math_node(nodes, 'ADD', (400, 100))
    links.new(lit.outputs[1], glow.inputs[0])
    links.new(source.outputs["Illumination"], glow.inputs[1])
    low = math_node(nodes, 'MAXIMUM', (550, 100), 0.0)
    high = math_node(nodes, 'MINIMUM', (700, 100), 1.0)
    power = math_node(nodes, 'POWER', (850, 100), DISPLAY_GAMMA)
    links.new(glow.outputs[0], low.inputs[0])
    links.new(low.outputs[0], high.inputs[0])
    links.new(high.outputs[0], power.inputs[0])
    output = nodes.new("NodeGroupOutput")
    output.location = (1050, 100)
    links.new(power.outputs[0], output.inputs["Light"])
    return group

def multiply_base_color(material: bpy.types.Material, light_socket, location: tuple) -> bpy.types.Node:
    """A Multiply node of the material's base color (its texture, or its plain color) and light_socket."""
    nodes, links = material.node_tree.nodes, material.node_tree.links
    base = nodes["Principled BSDF"].inputs["Base Color"]
    multiply = nodes.new("ShaderNodeMix")
    multiply.data_type = 'RGBA'
    multiply.blend_type = 'MULTIPLY'
    multiply.inputs[0].default_value = 1.0
    multiply.label = "Texture x Light"
    multiply.location = location
    if base.is_linked: links.new(base.links[0].from_socket, multiply.inputs[6])
    else: multiply.inputs[6].default_value = base.default_value
    links.new(light_socket, multiply.inputs[7])
    return multiply

def replace_principled(material: bpy.types.Material, light_socket, strength: float = 1.0) -> None:
    """Swap the material's Principled BSDF for an Emission of its base color times light_socket, keeping its transparency."""
    nodes, links = material.node_tree.nodes, material.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    output = next((node for node in nodes if node.type == 'OUTPUT_MATERIAL'), None)
    if bsdf is None or output is None: return
    alpha = bsdf.inputs["Alpha"]
    multiply = multiply_base_color(material, light_socket, (-100, 200))
    emission = nodes.new("ShaderNodeEmission")
    emission.location = (100, 200)
    emission.inputs["Strength"].default_value = strength
    links.new(multiply.outputs[2], emission.inputs["Color"])
    surface = emission.outputs[0]
    if alpha.is_linked or alpha.default_value < 1.0:
        transparent = nodes.new("ShaderNodeBsdfTransparent")
        transparent.location = (100, 50)
        mix = nodes.new("ShaderNodeMixShader")
        mix.location = (300, 200)
        if alpha.is_linked: links.new(alpha.links[0].from_socket, mix.inputs[0])
        else: mix.inputs[0].default_value = alpha.default_value
        links.new(transparent.outputs[0], mix.inputs[1])
        links.new(surface, mix.inputs[2])
        surface = mix.outputs[0]
    nodes.remove(bsdf)
    output.location = (500, 200)
    links.new(surface, output.inputs["Surface"])
    material["dark_game_lighting"] = True

def full_light(material: bpy.types.Material):
    """The light of a material the game draws at full brightness."""
    node = material.node_tree.nodes.new("ShaderNodeRGB")
    node.label = "Unshaded"
    node.location = (-350, 0)
    node.outputs[0].default_value = (1.0, 1.0, 1.0, 1.0)
    return node.outputs[0]

def light_object_material(material: bpy.types.Material) -> None:
    """An object material lit the way the engine lights objects."""
    if material.node_tree is None or material.get("dark_game_lighting") or material.node_tree.nodes.get("Principled BSDF") is None: return
    if material.get("dark_unshaded"):
        replace_principled(material, full_light(material))
        return
    node = material.node_tree.nodes.new("ShaderNodeGroup")
    node.node_tree = object_light_group()
    node.name = node.label = OBJECT_LIGHT_GROUP
    node.location = (-350, 0)
    node.inputs["Illumination"].default_value = material.dark.self_illumination
    replace_principled(material, node.outputs["Light"])

def add_lightmap_nodes(material: bpy.types.Material, image: bpy.types.Image):
    """The lightmap atlas read through the "Lightmap" UV map; returns its color output."""
    nodes, links = material.node_tree.nodes, material.node_tree.links
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = "Lightmap"
    uv.location = (-700, -200)
    texture = nodes.new("ShaderNodeTexImage")
    texture.name = texture.label = "Lightmap"
    texture.image = image
    texture.location = (-450, -200)
    links.new(uv.outputs["UV"], texture.inputs["Vector"])
    texture.select = False
    return texture.outputs["Color"]

def light_world_material(material: bpy.types.Material, image: bpy.types.Image, factor: float, game_lighting: bool) -> None:
    """A world material times the lightmap: emissive like the game, or on the Principled BSDF's base color without Game Lighting."""
    if material.node_tree is None or material.node_tree.nodes.get("Lightmap"): return
    nodes, links = material.node_tree.nodes, material.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    if bsdf is None: return
    diffuse = next((node for node in nodes if node.type == 'TEX_IMAGE'), None)
    if game_lighting and material.get("dark_unshaded"):
        replace_principled(material, full_light(material))
        if diffuse is not None: nodes.active = diffuse
        return
    light = add_lightmap_nodes(material, image)
    if game_lighting: replace_principled(material, light, factor ** DISPLAY_GAMMA)
    else: links.new(multiply_base_color(material, light, (-180, 100)).outputs[2], bsdf.inputs["Base Color"])
    # Solid view's Texture color shows the active image node: the wall, not the lightmap.
    if diffuse is not None: nodes.active = diffuse

def use_game_view(scene: bpy.types.Scene) -> None:
    """The game shows its colors as they are; Blender's default AgX view washes them out."""
    view = scene.view_settings
    if view.view_transform == 'Standard' and view.look == 'None': return
    print(f'NOTE: Game Lighting set the scene\'s View Transform from "{view.view_transform}" to "Standard" (Render Properties > Color Management).')
    view.view_transform = 'Standard'
    view.look = 'None'

# ------------------------------------------------------------------------------------------
# LIGHT ON OBJECTS
# ------------------------------------------------------------------------------------------

class ObjectLighting:
    """Works out the light each placement gets, from the world's cells and light table."""
    def __init__(self, world: WorldRep, ambient: tuple, sun: tuple | None, anim_factors: dict[int, float], walls: tuple[list, list], rotation: Matrix):
        """sun: (direction, color) when the mission has sunlight; walls: (vertices, faces) that cast shadows; rotation: game
        space to Blender space (the root empty's)."""
        self.world = world
        self.ambient = ambient
        self.sun = sun
        self.anim_factors = anim_factors
        """Light table entry -> current brightness over full brightness."""
        self.rotation = rotation
        self.tree = BVHTree.FromPolygons(*walls) if walls[1] else None

    def blocked(self, start: Vector, end: Vector) -> bool:
        offset = end - start
        distance = offset.length - RAY_MARGIN
        if self.tree is None or distance <= 0.0: return False
        return self.tree.ray_cast(start, offset.normalized(), distance)[0] is not None

    def lights_at(self, point: Vector) -> list[tuple[Vector, Vector]]:
        """(direction to the light, light color there) of every light that reaches a point, strongest first."""
        cell = None
        for offset in CELL_OFFSETS:
            place = point + Vector(offset)
            cell = self.world.find_cell(place)
            if cell: point = place; break
        if cell is None: return []
        out = []
        for index in cell.lights:
            if index >= len(self.world.lights): continue
            light = self.world.lights[index]
            if index == 0 and self.world.tag != "WR":
                if self.sun is None or self.blocked(point, point + self.sun[0] * SUN_DISTANCE): continue
                out.append((self.sun[0], self.sun[1] / SUN_DISTANCE))
                continue
            position = Vector(light.position)
            offset = position - point
            distance = offset.length
            if light.radius > 0.0 and distance > light.radius or distance < 1e-4: continue
            strength = self.anim_factors.get(index, 1.0) / max(distance, 1.0)
            direction = offset / distance
            if light.inner != -1.0:
                angle = -direction.dot(Vector(light.direction))
                if angle <= light.outer: continue
                if angle < light.inner: strength *= (angle - light.outer) / (light.inner - light.outer)
            color = Vector(light.brightness) * strength
            if max(color) < 0.002 or self.blocked(point, position): continue
            out.append((direction, color))
        out.sort(key=lambda entry: -max(entry[1]))
        return out

    def apply(self, objects: list, location: tuple, unlit: bool = False, extra: float = 0.0, extra_only: bool = False) -> None:
        """Put the light at `location` on objects as the custom properties the materials read."""
        ambient = Vector((1.0, 1.0, 1.0)) if unlit else Vector(self.ambient) + Vector((extra, extra, extra))
        lights = [] if unlit or extra_only else self.lights_at(Vector(location))
        for _, color in lights[DIRECTIONAL_LIGHTS:]: ambient += color * 0.5
        properties = {"light_ambient": ambient}
        for i, (direction, color) in enumerate(lights[:DIRECTIONAL_LIGHTS], 1):
            properties[f"light_dir_{i}"] = self.rotation @ direction
            properties[f"light_color_{i}"] = color
        for obj in objects:
            for name, value in properties.items(): obj[name] = tuple(value)
