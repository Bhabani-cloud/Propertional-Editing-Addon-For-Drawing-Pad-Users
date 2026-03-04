bl_info = {
    "name": "Tablet Proportional Editing",
    "author": "Bhabani Claude",
    "version": (1, 0, 0),
    "blender": (5, 0, 0),
    "location": "View3D > Sidebar > Tablet PE",
    "description": "Proportional editing circle overlay for drawing tablet users",
    "category": "3D View",
}

import bpy
import gpu
import blf
import mathutils
from gpu_extras.batch import batch_for_shader
from math import cos, sin, pi
from bpy.props import FloatProperty, EnumProperty
from bpy_extras import view3d_utils

# ─── Global state ─────────────────────────────────────────────────────────────

_handle_pixel = None
_modal_active = False
_mouse_x      = 0
_mouse_y      = 0
_pixel_radius = 100.0   # updated every MOUSEMOVE


# ─── Core radius computation ──────────────────────────────────────────────────
#
# Blender's native circle is drawn in PIXEL space.
# Its radius = the screen-pixel distance between:
#   • the mouse position projected onto the mesh surface (or at view_distance depth)
#   • a point that is `prop_size` world-units away from that hit point,
#     measured PERPENDICULAR to the view direction, then projected back to screen.
#
# We replicate this by:
#   1. Get the 3D point under the cursor (ray_cast onto mesh, or fallback to view_distance depth).
#   2. Offset it by prop_size along screen-right in world space.
#   3. Project both to 2D and take the pixel distance.

def _hit_point_under_cursor(context):
    """
    Return the 3D world-space point under the cursor.
    Uses depsgraph ray_cast against visible geometry first;
    falls back to view_distance depth if nothing is hit.
    """
    region  = context.region
    rv3d    = context.region_data
    mouse   = (_mouse_x, _mouse_y)

    origin    = view3d_utils.region_2d_to_origin_3d(region, rv3d, mouse)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, mouse)

    if origin is None or direction is None:
        return rv3d.view_matrix.inverted().translation.copy()

    # Try ray_cast against the scene
    depsgraph = context.evaluated_depsgraph_get()
    result, loc, _normal, _idx, _obj, _mat = context.scene.ray_cast(
        depsgraph, origin, direction)

    if result:
        return loc

    # Fallback: point at view_distance depth along the ray
    return origin + direction * rv3d.view_distance


def _compute_pixel_radius(context):
    """
    Compute pixel radius that exactly matches Blender's native circle.
    """
    region   = context.region
    rv3d     = context.region_data
    ts       = context.tool_settings
    prop_size = ts.proportional_size

    hit = _hit_point_under_cursor(context)

    # Screen-right vector in world space (perpendicular to view)
    vm_inv = rv3d.view_matrix.inverted()
    right  = vm_inv.col[0].to_3d().normalized()

    # Second world point, prop_size away along screen-right
    hit2 = hit + right * prop_size

    # Project both to 2D
    s1 = view3d_utils.location_3d_to_region_2d(region, rv3d, hit)
    s2 = view3d_utils.location_3d_to_region_2d(region, rv3d, hit2)

    if s1 is None or s2 is None:
        return max(4.0, _pixel_radius)   # keep last known

    px = (s2 - s1).length
    return max(4.0, min(px, 6000.0))


# ─── POST_PIXEL draw ──────────────────────────────────────────────────────────

def _draw_circle_pixel():
    global _modal_active, _mouse_x, _mouse_y, _pixel_radius
    if not _modal_active:
        return

    cx = float(_mouse_x)
    cy = float(_mouse_y)
    r  = float(_pixel_radius)

    SEGS  = 128
    verts = [(cx + r * cos(2*pi*i/SEGS),
              cy + r * sin(2*pi*i/SEGS)) for i in range(SEGS + 1)]

    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')

    # dark shadow ring for contrast
    gpu.state.line_width_set(3.5)
    b = batch_for_shader(shader, 'LINE_STRIP', {"pos": verts})
    shader.bind()
    shader.uniform_float("color", (0.0, 0.0, 0.0, 0.4))
    b.draw(shader)

    # white ring — same colour as Blender's native circle
    gpu.state.line_width_set(1.8)
    b2 = batch_for_shader(shader, 'LINE_STRIP', {"pos": verts})
    shader.uniform_float("color", (1.0, 1.0, 1.0, 1.0))
    b2.draw(shader)

    gpu.state.line_width_set(1.0)
    gpu.state.blend_set('NONE')

    # size label
    try:
        ts = bpy.context.tool_settings
        blf.size(0, 13)
        blf.color(0, 1.0, 1.0, 1.0, 1.0)
        blf.position(0, cx + r + 6, cy - 6, 0)
        blf.draw(0, f"Ø {ts.proportional_size:.3f}")
    except Exception:
        pass


def _add_handler():
    global _handle_pixel
    if _handle_pixel is None:
        _handle_pixel = bpy.types.SpaceView3D.draw_handler_add(
            _draw_circle_pixel, (), 'WINDOW', 'POST_PIXEL')


def _remove_handler():
    global _handle_pixel
    if _handle_pixel is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle_pixel, 'WINDOW')
        _handle_pixel = None


# ─── Core modal ───────────────────────────────────────────────────────────────

class TPE_OT_modal(bpy.types.Operator):
    bl_idname  = "tpe.modal"
    bl_label   = "TPE Modal"
    bl_options = {'INTERNAL'}

    def modal(self, context, event):
        global _modal_active, _mouse_x, _mouse_y, _pixel_radius
        ts    = context.tool_settings
        prefs = context.scene.tpe_settings

        if event.type == 'MOUSEMOVE':
            _mouse_x = event.mouse_region_x
            _mouse_y = event.mouse_region_y
            _pixel_radius = _compute_pixel_radius(context)
            if context.area:
                context.area.tag_redraw()

        elif event.type in {'RIGHT_BRACKET', 'WHEELUPMOUSE'} and event.value == 'PRESS':
            ts.proportional_size = min(ts.proportional_size * prefs.step_multiplier, 10000.0)
            _pixel_radius = _compute_pixel_radius(context)
            if context.area:
                context.area.tag_redraw()
            return {'RUNNING_MODAL'}

        elif event.type in {'LEFT_BRACKET', 'WHEELDOWNMOUSE'} and event.value == 'PRESS':
            ts.proportional_size = max(ts.proportional_size / prefs.step_multiplier, 0.00001)
            _pixel_radius = _compute_pixel_radius(context)
            if context.area:
                context.area.tag_redraw()
            return {'RUNNING_MODAL'}

        elif event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value in {'PRESS', 'RELEASE'}:
            _modal_active = False
            _remove_handler()
            if context.area:
                context.area.tag_redraw()
            return {'FINISHED'}

        elif event.type in {'RIGHTMOUSE', 'ESC'} and event.value == 'PRESS':
            _modal_active = False
            _remove_handler()
            if context.area:
                context.area.tag_redraw()
            return {'CANCELLED'}

        return {'PASS_THROUGH'}

    def invoke(self, context, event):
        global _modal_active, _mouse_x, _mouse_y, _pixel_radius
        _mouse_x = event.mouse_region_x
        _mouse_y = event.mouse_region_y
        _pixel_radius = _compute_pixel_radius(context)
        _modal_active = True
        _add_handler()
        context.window_manager.modal_handler_add(self)
        if context.area:
            context.area.tag_redraw()
        return {'RUNNING_MODAL'}


# ─── Preview modal ────────────────────────────────────────────────────────────

class TPE_OT_preview(bpy.types.Operator):
    """Show circle without transforming — move pen, tap to exit"""
    bl_idname = "tpe.preview_circle"
    bl_label  = "Show Circle Preview"

    def modal(self, context, event):
        global _modal_active, _mouse_x, _mouse_y, _pixel_radius
        ts    = context.tool_settings
        prefs = context.scene.tpe_settings

        if event.type == 'MOUSEMOVE':
            _mouse_x = event.mouse_region_x
            _mouse_y = event.mouse_region_y
            _pixel_radius = _compute_pixel_radius(context)
            if context.area:
                context.area.tag_redraw()

        elif event.type in {'RIGHT_BRACKET', 'WHEELUPMOUSE'} and event.value == 'PRESS':
            ts.proportional_size = min(ts.proportional_size * prefs.step_multiplier, 10000.0)
            _pixel_radius = _compute_pixel_radius(context)
            if context.area:
                context.area.tag_redraw()
            return {'RUNNING_MODAL'}

        elif event.type in {'LEFT_BRACKET', 'WHEELDOWNMOUSE'} and event.value == 'PRESS':
            ts.proportional_size = max(ts.proportional_size / prefs.step_multiplier, 0.00001)
            _pixel_radius = _compute_pixel_radius(context)
            if context.area:
                context.area.tag_redraw()
            return {'RUNNING_MODAL'}

        elif event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            # Confirm size -> immediately enter Grab
            _modal_active = False
            _remove_handler()
            if context.area:
                context.area.tag_redraw()
            bpy.ops.transform.translate('INVOKE_DEFAULT')
            bpy.ops.tpe.modal('INVOKE_DEFAULT')
            return {'FINISHED'}

        elif event.type in {'RIGHTMOUSE', 'ESC'} and event.value == 'PRESS':
            # Cancel - just dismiss the circle
            _modal_active = False
            _remove_handler()
            if context.area:
                context.area.tag_redraw()
            return {'FINISHED'}
        return {'PASS_THROUGH'}

    def invoke(self, context, event):
        global _modal_active, _mouse_x, _mouse_y, _pixel_radius
        _mouse_x = event.mouse_region_x
        _mouse_y = event.mouse_region_y
        _pixel_radius = _compute_pixel_radius(context)
        _modal_active = True
        _add_handler()
        context.window_manager.modal_handler_add(self)
        if context.area:
            context.area.tag_redraw()
        return {'RUNNING_MODAL'}


# ─── Transform wrappers ───────────────────────────────────────────────────────

class TPE_OT_grab(bpy.types.Operator):
    bl_idname = "tpe.grab"; bl_label = "Grab (Tablet)"; bl_options = {'REGISTER','UNDO'}
    def invoke(self, context, event):
        bpy.ops.transform.translate('INVOKE_DEFAULT')
        bpy.ops.tpe.modal('INVOKE_DEFAULT')
        return {'FINISHED'}

class TPE_OT_rotate(bpy.types.Operator):
    bl_idname = "tpe.rotate"; bl_label = "Rotate (Tablet)"; bl_options = {'REGISTER','UNDO'}
    def invoke(self, context, event):
        bpy.ops.transform.rotate('INVOKE_DEFAULT')
        bpy.ops.tpe.modal('INVOKE_DEFAULT')
        return {'FINISHED'}

class TPE_OT_scale(bpy.types.Operator):
    bl_idname = "tpe.scale"; bl_label = "Scale (Tablet)"; bl_options = {'REGISTER','UNDO'}
    def invoke(self, context, event):
        bpy.ops.transform.resize('INVOKE_DEFAULT')
        bpy.ops.tpe.modal('INVOKE_DEFAULT')
        return {'FINISHED'}


# ─── Panel operators ──────────────────────────────────────────────────────────

class TPE_OT_increase(bpy.types.Operator):
    bl_idname = "tpe.increase_falloff"; bl_label = "Larger"
    def execute(self, context):
        ts = context.tool_settings
        ts.proportional_size = min(ts.proportional_size * context.scene.tpe_settings.step_multiplier, 10000.0)
        return {'FINISHED'}

class TPE_OT_decrease(bpy.types.Operator):
    bl_idname = "tpe.decrease_falloff"; bl_label = "Smaller"
    def execute(self, context):
        ts = context.tool_settings
        ts.proportional_size = max(ts.proportional_size / context.scene.tpe_settings.step_multiplier, 0.00001)
        return {'FINISHED'}

class TPE_OT_reset(bpy.types.Operator):
    bl_idname = "tpe.reset_falloff"; bl_label = "Reset Size"
    def execute(self, context):
        context.tool_settings.proportional_size = context.scene.tpe_settings.default_size
        return {'FINISHED'}

class TPE_OT_toggle(bpy.types.Operator):
    bl_idname = "tpe.toggle_proportional"; bl_label = "Toggle Proportional"; bl_options = {'REGISTER','UNDO'}
    def execute(self, context):
        ts = context.tool_settings; mode = context.mode
        if mode in {'EDIT_MESH','EDIT_CURVE','EDIT_SURFACE','EDIT_LATTICE','EDIT_TEXT'}:
            ts.use_proportional_edit = not ts.use_proportional_edit
            state = "ON" if ts.use_proportional_edit else "OFF"
        elif mode == 'OBJECT':
            ts.use_proportional_edit_objects = not ts.use_proportional_edit_objects
            state = "ON" if ts.use_proportional_edit_objects else "OFF"
        else:
            self.report({'WARNING'}, "Not available in this mode"); return {'CANCELLED'}
        self.report({'INFO'}, f"Proportional Editing: {state}")
        return {'FINISHED'}

class TPE_OT_falloff_type(bpy.types.Operator):
    bl_idname = "tpe.set_falloff_type"; bl_label = "Set Falloff Type"; bl_options = {'REGISTER','UNDO'}
    falloff_type: EnumProperty(name="Type", items=[
        ('SMOOTH','Smooth',''),('SPHERE','Sphere',''),('ROOT','Root',''),
        ('INVERSE_SQUARE','Inv Sq',''),('SHARP','Sharp',''),('LINEAR','Linear',''),
        ('CONSTANT','Constant',''),('RANDOM','Random',''),
    ], default='SMOOTH')
    def execute(self, context):
        context.tool_settings.proportional_edit_falloff = self.falloff_type
        return {'FINISHED'}


# ─── Settings ─────────────────────────────────────────────────────────────────

class TPE_Settings(bpy.types.PropertyGroup):
    step_multiplier: FloatProperty(name="Step ×", default=1.3, min=1.01, max=5.0,
        description="Resize factor per [ or ] press")
    default_size: FloatProperty(name="Default Size", default=1.0, min=0.00001, max=10000.0)


# ─── Panel ────────────────────────────────────────────────────────────────────

class TPE_PT_panel(bpy.types.Panel):
    bl_label = "Tablet Prop. Edit"; bl_idname = "TPE_PT_panel"
    bl_space_type = 'VIEW_3D'; bl_region_type = 'UI'; bl_category = "Tablet PE"

    def draw(self, context):
        layout = self.layout
        ts     = context.tool_settings
        prefs  = context.scene.tpe_settings
        mode   = context.mode

        box = layout.box()
        is_on = (
            (mode in {'EDIT_MESH','EDIT_CURVE','EDIT_SURFACE','EDIT_LATTICE','EDIT_TEXT'} and ts.use_proportional_edit) or
            (mode == 'OBJECT' and ts.use_proportional_edit_objects)
        )
        r = box.row(); r.scale_y = 1.4
        r.operator("tpe.toggle_proportional",
                   text="● Proportional  ON" if is_on else "○ Proportional  OFF",
                   depress=is_on)

        box = layout.box()
        box.label(text="Circle Preview", icon='PROP_ON')
        r = box.row(); r.scale_y = 1.4
        r.operator("tpe.preview_circle", text="Show Circle  (Alt+C)", icon='PROP_CON')
        sub = box.row(); sub.scale_y = 0.7
        sub.label(text="[ ] resize  |  Click = Grab  |  Esc = cancel")

        box = layout.box()
        box.label(text="Transform + Circle", icon='ORIENTATION_GLOBAL')
        r = box.row(align=True); r.scale_y = 1.6
        r.operator("tpe.grab",   text="Grab",   icon='OBJECT_ORIGIN')
        r.operator("tpe.rotate", text="Rotate", icon='FILE_REFRESH')
        r.operator("tpe.scale",  text="Scale",  icon='FULLSCREEN_ENTER')
        sub = box.row(); sub.scale_y = 0.7
        sub.label(text="[ / ] to resize during transform")

        box = layout.box()
        box.label(text="Falloff Size", icon='PROP_CON')
        r = box.row(align=True); r.scale_y = 1.8
        r.operator("tpe.decrease_falloff", text="－ Smaller", icon='REMOVE')
        r.operator("tpe.increase_falloff", text="＋ Larger",  icon='ADD')
        box.prop(ts, "proportional_size", text="Size")
        box.operator("tpe.reset_falloff", text="Reset", icon='LOOP_BACK')
        box.prop(prefs, "step_multiplier")
        box.prop(prefs, "default_size")

        box = layout.box()
        box.label(text="Falloff Curve", icon='SMOOTHCURVE')
        box.prop(ts, "proportional_edit_falloff", text="")
        grid = box.grid_flow(columns=2, align=True)
        for ftype, label in [('SMOOTH','Smooth'),('SPHERE','Sphere'),
                              ('ROOT','Root'),('INVERSE_SQUARE','Inv Sq'),
                              ('SHARP','Sharp'),('LINEAR','Linear')]:
            op = grid.operator("tpe.set_falloff_type", text=label,
                               depress=(ts.proportional_edit_falloff == ftype))
            op.falloff_type = ftype


# ─── Keymaps ──────────────────────────────────────────────────────────────────

_keymaps = []

def _register_keymaps():
    wm = bpy.context.window_manager
    kc = wm.keyconfigs.addon
    if not kc:
        return
    km = kc.keymaps.new(name='3D View', space_type='VIEW_3D')
    for key, op in [('G','tpe.grab'),('R','tpe.rotate'),('S','tpe.scale')]:
        kmi = km.keymap_items.new(op, type=key, value='PRESS')
        _keymaps.append((km, kmi))
    kmi = km.keymap_items.new("tpe.toggle_proportional", type='O', value='PRESS')
    _keymaps.append((km, kmi))
    kmi = km.keymap_items.new("tpe.preview_circle", type='C', value='PRESS', alt=True)
    _keymaps.append((km, kmi))

def _unregister_keymaps():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()


# ─── Register ─────────────────────────────────────────────────────────────────

classes = (
    TPE_Settings,
    TPE_OT_modal, TPE_OT_preview,
    TPE_OT_grab, TPE_OT_rotate, TPE_OT_scale,
    TPE_OT_increase, TPE_OT_decrease, TPE_OT_reset,
    TPE_OT_toggle, TPE_OT_falloff_type,
    TPE_PT_panel,
)

def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.tpe_settings = bpy.props.PointerProperty(type=TPE_Settings)
    _register_keymaps()

def unregister():
    global _modal_active
    _modal_active = False
    _remove_handler()
    _unregister_keymaps()
    del bpy.types.Scene.tpe_settings
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

if __name__ == "__main__":
    register()
