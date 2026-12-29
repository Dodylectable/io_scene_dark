# ----------------------------------------
#   BLENDER PYTHON UTILITY FUNCTIONS
#       Blender helpers (materials, collections,
#       the space root, import reports) and the
#       generic data helpers every plugin shares.
# ----------------------------------------

import bpy, os, random, time
from typing import cast

# -------------------------------------------------------
# DETERMINE BLENDER VERSION TO HANDLE THINGS DIFFERENTLY
# -------------------------------------------------------

APP_VERSION    = bpy.app.version
IS_BLENDER_4_1 = APP_VERSION >= (4, 1, 0)
IS_BLENDER_4_2 = APP_VERSION >= (4, 2, 0)

XRM_SPACE_ROOT = "xrm_space_root"
"""Custom property on the root empty an importer puts a model or level under to show it in Blender's orientation and scale.
Exporters work relative to it so the file keeps the game's own coordinates. Shared with the other add-ons."""

# =================================================================================================================================================================================

# ------------------------------
# DATA CONVERSIONS / INVERSIONS
# ------------------------------

def invert_uv_map(uv_set: tuple[float, float]) -> tuple[float, float]:
    """UV Map's V component inverter for import and export purposes."""
    return (uv_set[0], 1.0 - uv_set[1])

def reverse_vector(vector: list | tuple) -> tuple:
    """The same corners in the opposite order (flips a polygon's winding)."""
    return tuple(reversed(vector))

# ----------
# MATERIALS
# ----------

def random_material_color() -> tuple[float, float, float, float]:
    """A viewport color that tells a material apart from its neighbors."""
    return (random.uniform(0.4, 1.0), random.uniform(0.4, 1.0), random.uniform(0.4, 1.0), 1.0)

def add_material(mat: bpy.types.Material, model_obj: bpy.types.Object) -> int:
    """Credit: REDxEYE, Modified by Dodylectable | Quickly add a material to a Blender object."""
    model_data = cast(bpy.types.Mesh, model_obj.data)

    # Check if material is already assigned to avoid duplicate slots
    for idx, slot_mat in enumerate(model_data.materials):
        if slot_mat == mat: return idx

    model_data.materials.append(mat)
    return len(model_data.materials) - 1

def set_material_alpha_clip(material: bpy.types.Material) -> None:
    """Show a texture's transparent texels as holes (cut-out), in both the 4.2+ and the older EEVEE settings."""
    if IS_BLENDER_4_2:
        material.surface_render_method = 'DITHERED'
    else:
        material.blend_method = 'CLIP'
        material.shadow_method = 'CLIP'

def set_material_alpha_blend(material: bpy.types.Material) -> None:
    """Show a partly see-through material (glass, sprites) blended over what is behind it, so it stays visible in the
    viewport instead of dithering away, in both the 4.2+ and the older EEVEE settings."""
    if IS_BLENDER_4_2:
        material.surface_render_method = 'BLENDED'
    else:
        material.blend_method = 'BLEND'
        material.shadow_method = 'HASHED'
    material.use_backface_culling = False

# ------------
# COLLECTIONS
# ------------

def get_or_create_collection(name: str, parent: bpy.types.Collection | None = None) -> bpy.types.Collection:
    """A collection by name, created and linked to `parent` (the scene's collection by default) if it doesn't exist yet."""
    collection = bpy.data.collections.get(name)
    if not collection:
        collection = bpy.data.collections.new(name)
        (parent or bpy.context.scene.collection).children.link(collection)
    return collection

def find_layer_collection(layer: bpy.types.LayerCollection, collection: bpy.types.Collection) -> bpy.types.LayerCollection | None:
    """The view layer entry of a collection (where exclude / hide live)."""
    if layer.collection == collection: return layer
    for child in layer.children:
        found = find_layer_collection(child, collection)
        if found: return found
    return None

def collapse_outliner_after_import(depth: int = 2) -> None:
    """Fold every Outliner down to `depth` levels once it has redrawn (Scene Collection, then its collections): a level's parent collection
    shows its sub-collections (world, objects, characters, etc.) folded instead of every object in them. Blender keeps the open / closed
    state out of Python's reach, so this runs the Outliner's own "one level" operator: fold everything, then open `depth` levels.
    Nothing happens without a UI (background runs)."""
    if bpy.app.background: return
    def fold():
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type != 'OUTLINER': continue
                region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                if region is None: continue
                try:
                    with bpy.context.temp_override(window=window, area=area, region=region):
                        for _ in range(12): bpy.ops.outliner.show_one_level(open=False)
                        for _ in range(depth): bpy.ops.outliner.show_one_level(open=True)
                except RuntimeError as error: print(f"WARNING: Could not fold the Outliner: {error}")
                area.tag_redraw()
        return None
    bpy.app.timers.register(fold, first_interval=0.2)

def exclude_collection(collection: bpy.types.Collection) -> None:
    """Leave a collection and everything in it out of the view layer. Collections that were built elsewhere and moved in
    keep their own state, so excluding the parent alone leaves them visible."""
    def exclude(layer):
        layer.exclude = True
        for child in layer.children: exclude(child)
    layer = find_layer_collection(bpy.context.view_layer.layer_collection, collection)
    if layer: exclude(layer)

def hide_collection(collection: bpy.types.Collection) -> None:
    """Switch a collection's eye off in the Outliner, and its camera: the eye alone doesn't keep it out of renders."""
    collection.hide_render = True
    layer = find_layer_collection(bpy.context.view_layer.layer_collection, collection)
    if layer: layer.hide_viewport = True

# -----------
# SPACE ROOT
# -----------

def create_space_root(name: str, collection: bpy.types.Collection, scale: float, rotate_z: float) -> bpy.types.Object:
    """A `<name>_Root` empty that turns game units into Blender ones (and the game's forward axis into Blender's front), marked
    XRM_SPACE_ROOT so exporters can write the original coordinates back."""
    root = bpy.data.objects.new(f"{name}_Root", None)
    root.empty_display_type, root.empty_display_size = 'ARROWS', 0.25
    root.scale = (scale, scale, scale)
    root.rotation_euler = (0.0, 0.0, rotate_z)
    root[XRM_SPACE_ROOT] = True
    collection.objects.link(root)
    return root

# --------
# REPORTS
# --------

def format_elapsed(start_time: float) -> str:
    """'3 minutes and 12.40 seconds', or just '4.21 seconds'."""
    elapsed = time.time() - start_time
    minutes, seconds = int(elapsed // 60), elapsed % 60
    if minutes > 0: return f"{minutes} minute{'s' if minutes > 1 else ''} and {seconds:.2f} seconds"
    return f"{seconds:.2f} seconds"

import_failures: list[str] = []
import_warnings: list[str] = []
"""Why the import that's running failed (fail_import) and what it went on without (warn_import), for the operator to report."""

def fail_import(message: str) -> set[str]:
    """An importer's way out: the reason goes to the console and to the operator's report."""
    print(f"ERROR: {message}")
    import_failures.append(message)
    return {'CANCELLED'}

def warn_import(message: str) -> None:
    """Something the import goes on without, printed once however often it comes up."""
    if message in import_warnings: return
    import_warnings.append(message)
    print(f"WARNING: {message}")

def count_of(count: int, singular: str, plural: str = "") -> str:
    """'1 part', '3 parts' (plural: for words that don't just take an s)."""
    return f"{count} {singular if count == 1 else plural or singular + 's'}"

def leave_edit_mode() -> None:
    """The importers build their objects in Object Mode."""
    obj = bpy.context.active_object
    if obj is not None and obj.mode == 'EDIT': bpy.ops.object.mode_set(mode='OBJECT')

# =================================================================================================================================================================================

# ==========================================================================================
#   PATH FIELDS
#       Blender can't open a second file browser while an import or export browser is open, so
#       a path field has no folder button: it is a text field (type or paste a path) with an
#       eyedropper. Click the eyedropper, then the file in the browser's list: the field gets
#       that file and the browser goes back to the file it had, so the main path stays. For a
#       folder field, click the eyedropper, then the folder (which opens it): the field gets
#       that folder and the browser goes back to where it was.
# ==========================================================================================

class DARK_OT_pick_browser_file(bpy.types.Operator):
    """Pick this field's file or folder: click here, then it in the list (Esc or right-click cancels)"""
    bl_idname = "dark.pick_browser_file"
    bl_label = "Pick a File"
    bl_options = {'INTERNAL'}
    target: bpy.props.StringProperty(options={'HIDDEN'}) # type: ignore
    extensions: bpy.props.StringProperty(options={'HIDDEN'}, description="Accepted endings, separated by ';'") # type: ignore
    folder: bpy.props.BoolProperty(options={'HIDDEN'}, description="The field takes a folder") # type: ignore

    def invoke(self, context, event):
        space = context.space_data
        operator = getattr(space, "active_operator", None) if space and space.type == 'FILE_BROWSER' else None
        if operator is None or not hasattr(operator, self.target):
            self.report({'ERROR'}, "Use it from the import or export file browser."); return {'CANCELLED'}
        self.space, self.operator = space, operator
        self.main_file, self.main_directory = space.params.filename, space.params.directory
        self.endings = tuple(e for e in self.extensions.lower().split(";") if e)
        self.timer = context.window_manager.event_timer_add(0.05, window=context.window)
        context.window_manager.modal_handler_add(self)
        context.window.cursor_modal_set('EYEDROPPER')
        if self.folder: self.report({'INFO'}, "Click the folder to use (Esc cancels).")
        else: self.report({'INFO'}, f"Click the {' / '.join(self.endings) or ''} file to use (Esc cancels).")
        return {'RUNNING_MODAL'}

    def finish(self, context) -> None:
        context.window_manager.event_timer_remove(self.timer)
        context.window.cursor_modal_restore()

    def restore_main_file(self) -> None:
        if self.space.params.directory != self.main_directory: self.space.params.directory = self.main_directory
        self.space.params.filename = self.main_file
        try:
            self.space.deselect_all()
            if self.main_file: self.space.activate_file_by_relative_path(relative_path=self.main_file)
        except RuntimeError: pass  # the list of the folder just restored may not be loaded yet

    def modal(self, context, event):
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self.restore_main_file(); self.finish(context); return {'CANCELLED'}
        if event.type != 'TIMER': return {'PASS_THROUGH'}
        directory = self.space.params.directory
        if self.folder:
            # A click on a folder opens it: the folder the browser moved to is the pick.
            if directory == self.main_directory: return {'PASS_THROUGH'}
            if isinstance(directory, bytes): directory = directory.decode("utf-8", "replace")
            setattr(self.operator, self.target, bpy.path.abspath(directory))
        else:
            name = self.space.params.filename
            if not name or name == self.main_file: return {'PASS_THROUGH'}
            if self.endings and not name.lower().endswith(self.endings):
                self.report({'WARNING'}, f"{name} isn't a {' / '.join(self.endings)} file; pick another (Esc cancels).")
                self.restore_main_file()
                return {'PASS_THROUGH'}
            if isinstance(directory, bytes): directory = directory.decode("utf-8", "replace")
            setattr(self.operator, self.target, os.path.join(bpy.path.abspath(directory), name))
        self.restore_main_file()
        self.finish(context)
        return {'FINISHED'}

def draw_path_field(layout, operator, name: str, label: str, extensions: str = "", folder: bool = False) -> None:
    """A path field: its label (written here, not looked up from the operator), the text field and the eyedropper."""
    column = layout.column(align=True)
    column.label(text=label)
    row = column.row(align=True)
    row.prop(operator, name, text="")
    pick = row.operator(DARK_OT_pick_browser_file.bl_idname, text="", icon='EYEDROPPER')
    pick.target, pick.extensions, pick.folder = name, extensions, folder
