# ==================================================================================================
#   DARK ENGINE PROPERTIES & UI
#
#   The game data the importers capture that Blender has no place for, as property groups on the
#   data they belong to, and the panels that show them:
#
#       Material -> material.dark  (texture name, translucency, self-illumination)
#       Object   -> object.dark    (object id, archetype, model, level category, subobject joint)
#       Bone     -> bone.dark      (creature joint id)
#       Light    -> light.dark     (the game light's brightness, radii, animation and color)
# ==================================================================================================

import bpy
from bpy.props import BoolProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import PropertyGroup

# ==================================================================================================
# PROPERTY GROUPS
# ==================================================================================================

class DarkMaterialProperties(PropertyGroup):
    texture: StringProperty(name="Texture", description="The texture name the model or the mission's texture list gives", default="") # type: ignore
    translucency: FloatProperty(name="Translucency", description="How see-through the material is (0 opaque)", default=0.0, min=0.0, max=1.0) # type: ignore
    self_illumination: FloatProperty(name="Self-Illumination", description="How much the material lights itself", default=0.0, min=0.0) # type: ignore

class DarkObjectProperties(PropertyGroup):
    object_id: IntProperty(name="Object ID", description="The object's number in the mission (archetypes are negative)", default=0) # type: ignore
    archetype: StringProperty(name="Archetype", description="The archetype the object inherits from", default="") # type: ignore
    model: StringProperty(name="Model", description="The model the object shows (its own or inherited ModelName)", default="") # type: ignore
    category: StringProperty(name="Category", description="The level subcollection the importer put it in", default="") # type: ignore
    joint_type: IntProperty(name="Joint Type", description="Subobject joint: 0 none, 1 rotating, 2 sliding", default=0) # type: ignore
    joint_parameter: IntProperty(name="Joint Parameter", description="The object's joint slot that drives this subobject (-1 none)", default=-1) # type: ignore
    joint_min: FloatProperty(name="Joint Min", default=0.0) # type: ignore
    joint_max: FloatProperty(name="Joint Max", default=0.0) # type: ignore

class DarkBoneProperties(PropertyGroup):
    joint_id: IntProperty(name="Joint ID", description="The creature joint this bone stands for", default=-1) # type: ignore

class DarkLightProperties(PropertyGroup):
    brightness: FloatProperty(name="Brightness", description="The game's brightness (the Blender power is this times the import's Light Power)", default=0.0) # type: ignore
    radius: FloatProperty(name="Radius", description="How far the light reaches in game units (0 infinite)", default=0.0) # type: ignore
    inner_radius: FloatProperty(name="Inner Radius", description="Full brightness within this distance (0 none)", default=0.0) # type: ignore
    hue: FloatProperty(name="Hue", description="The game's light hue (0 to 1)", default=0.0) # type: ignore
    saturation: FloatProperty(name="Saturation", description="The game's light saturation (0 white)", default=0.0) # type: ignore
    spot_inner: FloatProperty(name="Spot Inner Angle", description="Half-angle of the full-brightness cone, degrees", default=0.0) # type: ignore
    spot_outer: FloatProperty(name="Spot Outer Angle", description="Half-angle of the cone, degrees", default=0.0) # type: ignore
    animated: BoolProperty(name="Animated", description="The light comes from an AnimLight property", default=False) # type: ignore
    mode: StringProperty(name="Mode", description="How the animated light changes", default="") # type: ignore
    min_brightness: FloatProperty(name="Min Brightness", default=0.0) # type: ignore
    max_brightness: FloatProperty(name="Max Brightness", default=0.0) # type: ignore
    time_rising_ms: IntProperty(name="Brighten (ms)", default=0) # type: ignore
    time_falling_ms: IntProperty(name="Dim (ms)", default=0) # type: ignore
    inactive: BoolProperty(name="Inactive", description="The animated light starts switched off", default=False) # type: ignore

# ==================================================================================================
# PANELS
# ==================================================================================================

class DARK_PT_material(bpy.types.Panel):
    bl_label = "Dark Engine: Material"
    bl_idname = "DARK_PT_material"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "material"

    @classmethod
    def poll(cls, context): return context.object is not None and context.object.active_material is not None

    def draw(self, context):
        props = context.object.active_material.dark
        layout = self.layout
        layout.prop(props, "texture")
        layout.prop(props, "translucency")
        layout.prop(props, "self_illumination")

class DARK_PT_object(bpy.types.Panel):
    bl_label = "Dark Engine: Object"
    bl_idname = "DARK_PT_object"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "object"

    @classmethod
    def poll(cls, context): return context.object is not None

    def draw(self, context):
        props = context.object.dark
        layout = self.layout
        for name in ("object_id", "archetype", "model", "category"): layout.prop(props, name)
        box = layout.box()
        box.label(text="Subobject Joint")
        for name in ("joint_type", "joint_parameter", "joint_min", "joint_max"): box.prop(props, name)

class DARK_PT_bone(bpy.types.Panel):
    bl_label = "Dark Engine: Joint"
    bl_idname = "DARK_PT_bone"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "bone"

    @classmethod
    def poll(cls, context): return context.bone is not None

    def draw(self, context): self.layout.prop(context.bone.dark, "joint_id")

class DARK_PT_light(bpy.types.Panel):
    bl_label = "Dark Engine: Light"
    bl_idname = "DARK_PT_light"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "data"

    @classmethod
    def poll(cls, context): return context.light is not None

    def draw(self, context):
        props = context.light.dark
        layout = self.layout
        for name in ("brightness", "radius", "inner_radius", "hue", "saturation", "spot_inner", "spot_outer"): layout.prop(props, name)
        box = layout.box()
        box.prop(props, "animated")
        for name in ("mode", "min_brightness", "max_brightness", "time_rising_ms", "time_falling_ms", "inactive"): box.prop(props, name)

CLASSES = (DarkMaterialProperties, DarkObjectProperties, DarkBoneProperties, DarkLightProperties, DARK_PT_material, DARK_PT_object, DARK_PT_bone,
           DARK_PT_light)

def register_ui():
    """Register the property groups and panels. Call this from the plugin's register_plugin()."""
    for cls in CLASSES: bpy.utils.register_class(cls)
    bpy.types.Material.dark = PointerProperty(type=DarkMaterialProperties)
    bpy.types.Object.dark = PointerProperty(type=DarkObjectProperties)
    bpy.types.Bone.dark = PointerProperty(type=DarkBoneProperties)
    bpy.types.Light.dark = PointerProperty(type=DarkLightProperties)

def unregister_ui():
    """Tear down everything register_ui() created."""
    for owner in (bpy.types.Material, bpy.types.Object, bpy.types.Bone, bpy.types.Light):
        if hasattr(owner, "dark"): del owner.dark
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except RuntimeError: pass
