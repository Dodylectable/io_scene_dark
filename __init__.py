# ======================>--------------------------------------------<====================== #
#                                                                                            #
#                       D A R K   E N G I N E   M O D D I N G   T O O L K I T                #
#                                                                                            #
#   LOOKING GLASS STUDIOS' DARK ENGINE FOR BLENDER 4.X+ | BY DODYLECTABLE                    #
#   THIEF: THE DARK PROJECT, THIEF GOLD, THIEF II, SYSTEM SHOCK 2 AND THE REMASTERS           #
# ======================>--------------------------------------------<====================== #

import bpy.utils.previews, os, time, traceback
from bpy.props import BoolProperty, CollectionProperty, FloatProperty, StringProperty
from bpy.types import Operator, OperatorFileListElement
from bpy_extras.io_utils import ImportHelper
from .dark_common import FEET_TO_METERS
from .data_handlers.level_handler import import_level
from .data_handlers.model_handler import import_model
from .data_handlers.animation_handler import import_motion
from .dark_ui import register_ui, unregister_ui
from . import utilities

custom_icons = None

MENU_ICON = "tdp_remastered"
"""The picture in icons\\ the menus show."""

# ========================================================================================================================================

bl_info = {
    "name": "Looking Glass Studios Dark Engine Modding Toolkit",
    "description": "Import models, creatures, motions and missions of Thief: The Dark Project, Thief Gold, Thief II: The Metal Age, System Shock 2 and their remasters.",
    "author": "Dodylectable",
    "blender": (4, 0, 0),
    "version": (0, 1, 0),
    "location": "File > Import-Export",
    "doc_url": "https://github.com/Dodylectable/io_scene_dark/wiki",
    "support": "COMMUNITY",
    "category": "Import-Export"
}

def register():
    """Entry point for enabling the addon."""
    print("io_scene_dark: Initializing the plugin...")
    register_plugin()

def unregister():
    """Entry point for disabling the addon."""
    print("io_scene_dark: Tearing down the plugin...")
    unregister_plugin()

if __name__ == "__main__": register()

# ------------------------
# SHARED CLASS PROPERTIES
# ------------------------

class DarkImportMixin:
    """Shared properties for every importer (Blender orientation and scale first, then the toggles)."""
    blender_orientation: BoolProperty(
        name="Blender Orientation + Scale",
        description="Put the import under a root empty that turns the game's units into meters and its forward axis to Blender's front. Exporters work relative to that empty",
        default=True,
    ) # type: ignore

    scale: FloatProperty(
        name="Scale",
        description="Meters per game unit (the games' units are taken as feet)",
        default=FEET_TO_METERS, min=0.0001, max=100.0,
    ) # type: ignore

    game_folder: StringProperty(
        name="Game Folder",
        description="The game's install folder, for files imported from somewhere else (a mission taken out of the remaster's thief.kpf, "
                    "a model copied out of a CRF). Left empty, the importer looks for the game root above the file",
        default="",
    ) # type: ignore

    custom_normals: BoolProperty(
        name="Use Custom Normals",
        description="Rather than using the original normals, re-calculate them when the meshes are created. (Looks smoother)",
        default=False,
    ) # type: ignore

    assign_material_colors: BoolProperty(
        name="Assign Material Colors",
        description="Assign random colors to the model's materials to help with distinguishing submeshes",
        default=True,
    ) # type: ignore

    zero_transparent: BoolProperty(
        name="Palette Index 0 Transparent",
        description="Treat palette color 0 of the original GIF / PCX textures as see-through, the way the engine draws it",
        default=True,
    ) # type: ignore

    use_remaster: BoolProperty(
        name="Use Remastered Assets",
        description="Prefer the remaster's textures and models when they are there. A remastered creature holds the original mesh too: a model import "
                    "brings both in, in an Original (hidden) and a Remastered collection",
        default=True,
    ) # type: ignore

    def draw_with_value(self, layout, toggle: str, value: str, enabled: bool = True):
        """A toggle with the value that only counts while it's on right under it."""
        row = layout.row()
        row.enabled = enabled
        row.prop(self, toggle)
        row = layout.row()
        row.enabled = enabled and getattr(self, toggle)
        row.prop(self, value)

    def draw_model_options(self, layout):
        for name in ("custom_normals", "assign_material_colors", "zero_transparent", "use_remaster"): layout.prop(self, name)

    def draw(self, context):
        layout = self.layout
        self.draw_with_value(layout, "blender_orientation", "scale")
        for name in self.extra_props: layout.prop(self, name)
        self.draw_model_options(layout)
        utilities.draw_path_field(layout, self, "game_folder", "Game Folder", folder=True)

    extra_props = ()

class BatchImportHelper:
    """Run an importer over every file selected in the file browser."""
    files: CollectionProperty(type=OperatorFileListElement, options={'SKIP_SAVE'}) # type: ignore
    directory: StringProperty(subtype='DIR_PATH') # type: ignore

    asset_kind = "model"
    """What the messages call the imported file."""

    def selected_paths(self) -> list[str]:
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] if self.directory else []
        return paths or ([self.filepath] if self.filepath else [])

    def run_batch(self, import_one) -> set[str]:
        """Call import_one(path) for every selected file, reporting each one; FINISHED when at least one import finished."""
        utilities.leave_edit_mode()
        paths = self.selected_paths()
        if not any(os.path.basename(path) for path in paths): # Import pressed with only a folder open
            self.report({'ERROR'}, "No file selected.")
            return {'CANCELLED'}
        failures, warnings = utilities.import_failures, utilities.import_warnings
        finished, failed, batch_start = 0, [], time.time()
        for path in paths:
            name, start_time = os.path.basename(path), time.time()
            failures.clear(); warnings.clear()
            try: result = import_one(path)
            except Exception as error:
                traceback.print_exc()
                result = utilities.fail_import(str(error) or type(error).__name__)
            for warning in warnings: self.report({'WARNING'}, warning if len(paths) == 1 else f"{name}: {warning}")
            if 'FINISHED' in result:
                finished += 1
                message = f'Successfully imported {self.asset_kind}: "{name}" in {utilities.format_elapsed(start_time)}.'
                print(f"\n{message}")
                if len(paths) > 1: continue
                if warnings: self.report({'WARNING'}, f"{message} {utilities.count_of(len(warnings), 'warning')}; See the System Console.")
                else: self.report({'INFO'}, message)
            else: failed.append(f"Failed to import {name}: {' '.join(failures) or 'see the System Console.'}")
        if len(paths) > 1: self.report({'INFO'}, f"Successfully imported {finished} of {len(paths)} files in {utilities.format_elapsed(batch_start)}.")
        for message in failed: self.report({'WARNING'} if finished else {'ERROR'}, message)
        return {'FINISHED'} if finished else {'CANCELLED'}

# =================
# IMPORTER CLASSES
# =================

class ImportDarkModel(Operator, ImportHelper, BatchImportHelper, DarkImportMixin):
    """Import a Dark Engine object model (obj\\*.bin) or creature mesh (mesh\\*.bin, with its .cal skeleton)"""
    bl_idname = "import_dark.model"
    bl_label = "Import Static Model / Creature (.bin)"
    bl_options = {'REGISTER', 'UNDO'}
    filename_ext = ".bin"
    filter_glob: StringProperty(default="*.bin", options={'HIDDEN'}, maxlen=1024) # type: ignore

    with_armature: BoolProperty(
        name="Creature Armature",
        description="Build the creature's skeleton from its .cal and bind the mesh to it",
        default=True,
    ) # type: ignore

    extra_props = ("with_armature",)

    def execute(self, context):
        return self.run_batch(lambda path: import_model(self, context, path, self.blender_orientation, self.scale, self.custom_normals,
                                                        self.assign_material_colors, self.zero_transparent, self.use_remaster,
                                                        self.with_armature, self.game_folder))

class ImportDarkLevel(Operator, ImportHelper, BatchImportHelper, DarkImportMixin):
    """Import a Dark Engine mission (.mis): world geometry and placed objects"""
    bl_idname = "import_dark.level"
    bl_label = "Import Level / Mission (.mis)"
    bl_options = {'REGISTER', 'UNDO'}
    filename_ext = ".mis"
    filter_glob: StringProperty(default="*.mis;*.cow", options={'HIDDEN'}, maxlen=1024) # type: ignore

    light_power: FloatProperty(
        name="Light Power",
        description="Blender watts per unit of a light's game brightness (the engine's falloff differs from Blender's, so tune to taste)",
        default=1.0, min=0.0, max=1000.0,
    ) # type: ignore
    import_world: BoolProperty(name="World Geometry", description="Import the mission's architecture, its sky and its water", default=True) # type: ignore
    import_lightmaps: BoolProperty(
        name="Lightmaps",
        description="Pack the lighting the editor baked into the world into one image and multiply the world textures by it",
        default=True,
    ) # type: ignore
    game_lighting: BoolProperty(
        name="Game Lighting",
        description="Light the level the way the game does: walls by their lightmaps, objects by the lights that reach them, without any Blender light. "
                    "Sets the scene's view transform to Standard. Off: regular materials for Blender's own lights",
        default=True,
    ) # type: ignore
    import_objects: BoolProperty(
        name="Objects",
        description="Import the placed objects (characters, loot, lights, doors, etc.) and the remaster's decorations",
        default=True,
    ) # type: ignore
    import_effects: BoolProperty(
        name="Effects",
        description="Import the flames, smoke, steam, sparks, etc. as moving particles (play the timeline). Off: only their positions, as empties",
        default=True,
    ) # type: ignore
    import_lights: BoolProperty(
        name="Lights",
        description="Give objects with a game light a Blender light. With Game Lighting on they start out hidden",
        default=True,
    ) # type: ignore

    asset_kind = "level"

    def draw(self, context):
        layout = self.layout
        self.draw_with_value(layout, "blender_orientation", "scale")
        box = layout.box()
        box.label(text="World", icon='WORLD')
        box.prop(self, "import_world")
        row = box.row()
        row.enabled = self.import_world
        row.prop(self, "import_lightmaps")
        box = layout.box()
        box.label(text="Objects", icon='OBJECT_DATA')
        box.prop(self, "import_objects")
        row = box.row()
        row.enabled = self.import_objects
        row.prop(self, "import_effects")
        box = layout.box()
        box.label(text="Lighting", icon='LIGHT')
        box.prop(self, "game_lighting")
        self.draw_with_value(box, "import_lights", "light_power", self.import_objects)
        box = layout.box()
        box.label(text="Models & Textures", icon='MATERIAL')
        self.draw_model_options(box)
        utilities.draw_path_field(layout, self, "game_folder", "Game Folder", folder=True)

    def execute(self, context):
        return self.run_batch(lambda path: import_level(self, context, path, self.blender_orientation, self.scale, self.light_power,
                                                        self.import_world, self.import_lightmaps, self.game_lighting, self.import_objects,
                                                        self.import_lights, self.import_effects, self.custom_normals, self.assign_material_colors,
                                                        self.zero_transparent, self.use_remaster, self.game_folder))

class ImportDarkMotion(Operator, ImportHelper, BatchImportHelper):
    """Import a Dark Engine creature motion (motions\\<name>.mi with its <name>_.mc) onto the selected creature armature"""
    bl_idname = "import_dark.motion"
    bl_label = "Import Creature Motion (.mi)"
    bl_options = {'REGISTER', 'UNDO'}
    filename_ext = ".mi"
    asset_kind = "animation"
    filter_glob: StringProperty(default="*.mi;*.mc", options={'HIDDEN'}, maxlen=1024) # type: ignore

    game_folder: StringProperty(
        name="Game Folder",
        description="The game's install folder, for a motion taken out of an archive: its other half (.mi or .mc) is looked up in the "
                    "game's motions. Left empty, the importer looks for the game root above the file",
        default="",
    ) # type: ignore

    use_frame_rate: BoolProperty(
        name="Use Motion Frame Rate",
        description="Set the scene's frame rate to the motion's (30 frames per second for nearly every motion)",
        default=True,
    ) # type: ignore

    def draw(self, context):
        self.layout.prop(self, "use_frame_rate")
        utilities.draw_path_field(self.layout, self, "game_folder", "Game Folder", folder=True)

    def execute(self, context):
        return self.run_batch(lambda path: import_motion(self, context, path, self.game_folder, self.use_frame_rate))

IMPORTER_CLASSES = (
    ImportDarkModel,
    ImportDarkLevel,
    ImportDarkMotion,
)

# ==============================================================================
# UI MENUS
# ==============================================================================

class DARK_MT_import_menu(bpy.types.Menu):
    bl_label = "Looking Glass Studios Modding"
    def draw(self, context): add_import_options(self.layout)

# ==============================================================================
# ICON MANAGEMENT
# ==============================================================================

def register_icons():
    global custom_icons
    icon_dir = os.path.join(os.path.dirname(__file__), "icons")
    pcoll = bpy.utils.previews.new()
    if os.path.exists(icon_dir):
        for image in os.listdir(icon_dir):
            if image.endswith(".png"): pcoll.load(os.path.splitext(image)[0], os.path.join(icon_dir, image), 'IMAGE')
    custom_icons = pcoll

def unregister_icons():
    global custom_icons
    if custom_icons:
        bpy.utils.previews.remove(custom_icons)
        custom_icons = None

def get_icon_by_id(icon_name):
    if custom_icons and icon_name in custom_icons: return custom_icons[icon_name].icon_id
    return 0

# ==============================================================================
# MENU APPEND FUNCTIONS
# ==============================================================================

def add_import_sub_menu(self, context): self.layout.menu("DARK_MT_import_menu", text="Looking Glass Studios' Dark Engine", icon_value=get_icon_by_id(MENU_ICON))

def add_import_options(layout):
    layout.operator("import_dark.model", text="Static Model / Creature (.bin)", icon_value=get_icon_by_id(MENU_ICON))
    layout.operator("import_dark.level", text="Level / Mission (.mis)", icon_value=get_icon_by_id(MENU_ICON))
    layout.operator("import_dark.motion", text="Creature Motion (.mi)", icon_value=get_icon_by_id(MENU_ICON))

# ==============================================================================
# PLUGIN REGISTRATION
# ==============================================================================

CLASSES = (
    utilities.DARK_OT_pick_browser_file,
    DARK_MT_import_menu,
    *IMPORTER_CLASSES,
)

def register_plugin():
    """Register all components of the plugin."""
    register_ui()
    register_icons()
    for cls in CLASSES: bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(add_import_sub_menu)

def unregister_plugin():
    """Unregister all components of the plugin."""
    bpy.types.TOPBAR_MT_file_import.remove(add_import_sub_menu)
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except RuntimeError: pass
    unregister_ui()
    unregister_icons()

# ===================================================================================================================================================
