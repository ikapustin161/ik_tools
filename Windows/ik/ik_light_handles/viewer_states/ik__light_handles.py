"""OBJ Redshift Area Light tool.

Custom OBJ area-light handles with hover feedback, surface aiming and an RMB
settings menu. Settings persist for the current Houdini session.
"""

import math
import time
from functools import lru_cache

import hou


__version__ = "0.3.0"
STATE_NAME = "ik::light_handles"
UNDO_PREFIX = "IK Light Handles: "
WIDTH_PARM = "areasize1"
HEIGHT_PARM = "areasize2"
MIN_SIZE = 0.001
AXIS_LENGTH = 0.35
# Handles scale with the geometric mean of the light's two half-sizes so they
# stay grabbable on huge lights (e.g. 30x30) without being blown up by a single
# long dimension (a wide-but-short light) or collapsing on a thin strip. Lights
# whose mean half-size is up to this keep the base handle size; beyond it,
# axes/rings/tolerances grow proportionally. See _handle_scale.
HANDLE_REF_HALF = 0.5
# Aim line length = AXIS_LENGTH * DIR_LENGTH_SCALE.
DIR_LENGTH_SCALE = 1.18
RING_RADIUS = 0.21
PICK_TOL = 0.07
RING_PICK_TOL = 0.08
RING_EXCLUSIVE_TOL = 0.045
SPHERE_PICK_SCALE = 1.25
TRACKBALL_SOFT_EDGE = 0.70710678
ARROW_SIZE = 0.045
COL_X = hou.Vector4(1.0, 0.15, 0.12, 1.0)
COL_Y = hou.Vector4(0.25, 0.9, 0.2, 1.0)
COL_Z = hou.Vector4(0.15, 0.4, 1.0, 1.0)
COL_SIZE = hou.Vector4(1.0, 0.85, 0.12, 1.0)
COL_CENTER = hou.Vector4(1.0, 1.0, 1.0, 1.0)
# Handle parts hidden behind scene geometry are drawn at this opacity
# (the drawable default 0 hides them completely).
OCCLUDED_FADE = 0.35
# A keyed channel uses these segment functions; any other expression drives
# the parameter, and a handle must not overwrite it.
CURVE_FUNCTIONS = frozenset((
    "bezier", "constant", "cubic", "ease", "easein", "easeinp", "easeout", "easeoutp",
    "easep", "linear", "qlinear", "quintic", "spline", "cycle", "cyclet", "cycleoffset",
    "cycleoffsett", "match", "matchin", "matchout", "repeat", "repeatt",
    "vmatch", "vmatchin", "vmatchout",
))
UNDO_LABELS = {
    "center": "Move", "axis_x": "Move", "axis_y": "Move", "axis_z": "Move",
    "rot_x": "Rotate", "rot_y": "Rotate", "rot_z": "Rotate", "trackball": "Rotate",
    "aim": "Aim", "aim_surface": "Aim",
}

DEFAULT_SETTINGS = {
    "gizmo_scale": "1", "opacity": "1", "ring_segments": "48",
    "surface_mode": "visible", "snap_degrees": "5", "preserve_roll": True,
}
MENU_CHOICES = {
    "gizmo_scale": ("Gizmo size", (("0.5", "50%"), ("1", "100%"), ("1.5", "150%"), ("2", "200%"))),
    "opacity": ("Opacity", (("0.35", "35%"), ("0.65", "65%"), ("1", "100%"))),
    "ring_segments": ("Ring segments", (("24", "24"), ("48", "48"), ("96", "96"))),
    "surface_mode": ("Surface aim", (("visible", "Visible OBJ geometry"), ("selected", "Selected geometry"), ("snapping", "Viewport snapping only"))),
    "snap_degrees": ("Rotation snap", (("1", "1 degree"), ("5", "5 degrees"), ("15", "15 degrees"), ("45", "45 degrees"))),
}


@lru_cache(maxsize=8)
def _unit_circle(segments):
    return tuple((math.cos(2.0 * math.pi * i / segments),
                  math.sin(2.0 * math.pi * i / segments)) for i in range(segments))


def _basis_matrix(axes, origin=(0.0, 0.0, 0.0)):
    return hou.Matrix4(tuple(tuple(axis) + (0.0,) for axis in axes)
                       + (tuple(origin) + (1.0,),))


def is_supported_light(node):
    if node is None:
        return False
    # A node the state still references can be deleted/recreated out from under
    # us (undo, rebuild, delete). Any access below then raises ObjectWasDeleted,
    # so treat a dead node as simply "not supported" instead of erroring.
    try:
        if node.type().category() != hou.objNodeTypeCategory():
            return False
        return node.parm(WIDTH_PARM) is not None and node.parm(HEIGHT_PARM) is not None
    except hou.ObjectWasDeleted:
        return False


def area_shape(node):
    """Return "rect", "disc" or None when the light has no size frame to drag.

    Redshift: light_type Area with RSL_areaShape Rectangle/Disc. Houdini
    light: grid/disk. Other nodes with areasize1/2 keep the rectangle.
    """
    try:
        light_type = node.parm("light_type")
        kind = light_type.evalAsString() if light_type is not None else "area"
        rs_shape = node.parm("RSL_areaShape")
        if rs_shape is not None:
            if kind != "area":
                return None
            return {"0": "rect", "1": "disc"}.get(rs_shape.evalAsString())
        return {"area": "rect", "grid": "rect", "disk": "disc"}.get(kind)
    except hou.ObjectWasDeleted:
        return None


def _auto_key():
    try:
        return bool(hou.ui.isAutoKey())
    except (AttributeError, hou.Error):
        return False  # hython: no UI, no Auto Key


def _source_parm(parm):
    """Follow a ch() reference to the parameter that holds the value."""
    try:
        return parm.getReferencedParm()
    except hou.Error:
        return parm


def _is_expression_driven(parm):
    for key in _source_parm(parm).keyframes():
        try:
            name = key.expression().strip().split("(")[0].strip()
        except hou.Error:
            continue
        if name not in CURVE_FUNCTIONS:
            return True
    return False


def _write_parms(pairs):
    """Write (parm, value) pairs the way Houdini's own handles do.

    A keyed parameter gets a key only with Auto Key on; otherwise the change
    is pending until the frame changes. A ch() reference writes its source.
    A parameter driven by an expression stops the edit instead of being
    overwritten (hou.Parm.set would add a key to its channel).
    """
    changed = [(parm, value) for parm, value in pairs if parm.eval() != value]
    for parm, _ in changed:
        # A drag can edit multiple axes or write through to an IK control.
        if parm.isLocked() or _source_parm(parm).isLocked():
            raise hou.OperationFailed(parm.name() + " is locked")
        if _is_expression_driven(parm):
            raise hou.OperationFailed(parm.name() + " is driven by an expression")
    auto_key = _auto_key()
    for parm, value in changed:
        source = _source_parm(parm)
        if source.keyframes() and not auto_key:
            source.setPending(value)
        else:
            source.set(value)


class State(object):
    def __init__(self, state_name, scene_viewer):
        self.state_name = state_name
        self.scene_viewer = scene_viewer
        self.node = None
        self._grab = None
        self._undo_open = False
        self._node_resolve_t = 0.0
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings.update(getattr(hou.session, "ik_light_handles_settings", {}))
        self._hover = None
        self._hover_geo_key = None
        self._surface_cache = None
        self._surface_status = ""
        self._last_prompt = None
        self._last_lookat_path = None

        # All lines (axes, rings, aim line, area rectangle) live in ONE Line
        # drawable, coloured per-point via a baked "Cd" attribute (use_cd). Points
        # are two drawables: the coloured/uniform handle points and the larger
        # white centre dot. Base geometry uses 3 draw calls; the cached hover
        # overlay adds 2 calls only while a control is highlighted.
        Line = hou.drawableGeometryType.Line
        Point = hou.drawableGeometryType.Point
        self.lines = hou.GeometryDrawable(scene_viewer, Line, "ik_light_handles_lines")
        self.point_size = hou.GeometryDrawable(scene_viewer, Point, "ik_light_handles_point_size")
        self.point_center = hou.GeometryDrawable(scene_viewer, Point, "ik_light_handles_point_center")
        self._drawables = [self.lines, self.point_size, self.point_center]
        self.highlight = hou.GeometryDrawable(scene_viewer, Line, "ik_light_handles_highlight")
        self.highlight_points = hou.GeometryDrawable(scene_viewer, Point, "ik_light_handles_highlight_points")
        self._all_drawables = self._drawables + [self.highlight, self.highlight_points]
        for drawable in self._drawables:
            drawable.show(True)

        # Handle geometry is built in the light's local space and cached; onDraw
        # only updates drawable transforms. Rebuilds happen only on size change.
        self._static_geos = None
        self._size_geo_key = None
        self._last_xform = None

        # With use_cd the drawable MULTIPLIES the per-point Cd by color1, so the
        # base colour must be white -- otherwise a tinted base (e.g. yellow, which
        # has almost no blue) would darken the blue Z handle into murky green.
        line_params = self._plain_line_params(hou.Vector4(1.0, 1.0, 1.0, 1.0), 1.8)
        line_params["use_cd"] = True
        self.lines.setParams(line_params)
        self.point_size.setParams(self._plain_point_params(COL_SIZE, 5.0))
        self.point_center.setParams(self._plain_point_params(COL_CENTER, 8.0))
        self.highlight.setParams(self._plain_line_params(COL_CENTER, 3.5))
        self.highlight_points.setParams(self._plain_point_params(COL_CENTER, 10.0))
        self.highlight.show(True)
        self.highlight_points.show(True)
        self._apply_opacity()

    def _apply_opacity(self):
        alpha = float(self.settings["opacity"])
        for drawable, color in ((self.lines, COL_CENTER), (self.point_size, COL_SIZE),
                                (self.point_center, COL_CENTER)):
            rgba = hou.Vector4(color[0], color[1], color[2], alpha)
            drawable.setParams({"color1": rgba, "color2": rgba})
        rgba = hou.Vector4(1.0, 1.0, 1.0, max(alpha, 0.65))
        for drawable in (self.highlight, self.highlight_points):
            drawable.setParams({"color1": rgba, "color2": rgba})

    def onMenuPreOpen(self, kwargs):
        menu = kwargs["menu"]
        if menu in MENU_CHOICES:
            kwargs["menu_states"]["value"] = menu + ":" + self.settings[menu]
        for name, state in kwargs["menu_item_states"].items():
            if name in self.settings:
                state["value"] = (name + ":" + self.settings[name]) if name in MENU_CHOICES else self.settings[name]
            state["enable"] = self._grab is None

    def onMenuAction(self, kwargs):
        name = kwargs["menu_item"]
        if self._grab is not None:
            return
        if name == "reset_settings":
            self.settings = dict(DEFAULT_SETTINGS)
        elif name in self.settings:
            value = kwargs[name]
            if name in MENU_CHOICES:
                value = value.removeprefix(name + ":")
            if name in MENU_CHOICES and value not in dict(MENU_CHOICES[name][1]):
                return
            self.settings[name] = value
        else:
            return
        hou.session.ik_light_handles_settings = dict(self.settings)
        self._size_geo_key = self._hover_geo_key = None
        self._surface_cache = None
        self._hover = None
        self._apply_opacity()
        self._set_prompt()
        self.scene_viewer.curViewport().draw()

    def _selected_light(self):
        nodes = hou.selectedNodes()
        # If the light we're already editing is still selected, keep it. With
        # several lights selected at once this stops the handle from hopping to
        # whichever light happens to be first in the selection each frame.
        if self.node is not None:
            try:
                if is_supported_light(self.node) and self.node in nodes:
                    return self.node
            except hou.ObjectWasDeleted:
                pass
        for node in nodes:
            if is_supported_light(node):
                return node
        return None

    def _resolve_node(self, kwargs=None):
        kwargs = kwargs or {}
        node = kwargs.get("node")
        if is_supported_light(node):
            return node
        selected = self._selected_light()
        if selected is not None:
            return selected
        return self.node if is_supported_light(self.node) else None

    def _resolve_node_cached(self):
        """Cheap per-frame node lookup. The full resolve (which calls
        hou.selectedNodes()) runs at most ~5x/sec; in between, the last known
        node is reused if it is still a valid light, keeping onDraw off the
        expensive selection query on every viewport redraw."""
        if self._grab is not None:
            return self.node if is_supported_light(self.node) else None
        now = time.monotonic()
        if (now - self._node_resolve_t) < 0.2 and self.node is not None:
            try:
                if is_supported_light(self.node):
                    return self.node
            except hou.ObjectWasDeleted:
                pass
        self._node_resolve_t = now
        return self._resolve_node()

    def onEnter(self, kwargs):
        self.node = self._resolve_node(kwargs)
        for drawable in self._all_drawables:
            drawable.show(True)
        if self.node is None:
            self.scene_viewer.setPromptMessage("IK Light Handles: select a light.")
        else:
            self._set_prompt()

    def onExit(self, kwargs):
        self._finish_drag()
        for drawable in self._all_drawables:
            drawable.show(False)
        self.scene_viewer.clearPromptMessage()
        self._last_prompt = None

    def _finish_drag(self):
        self._grab = None
        self._hover = None
        self._surface_cache = None
        if self._undo_open:
            self._undo_open = False
            self.scene_viewer.endStateUndo()

    def onInterrupt(self, kwargs):
        self._finish_drag()
        for drawable in self._all_drawables:
            drawable.show(False)

    def onResume(self, kwargs):
        self.onEnter(kwargs)

    def _set_prompt(self, action=None):
        label = "select a light"
        if is_supported_light(self.node):
            label = self.node.path() + " [" + self.node.type().description() + "]"
        lookat = self._lookat_path()
        if lookat:
            label += " | Look At: " + lookat + " (rotation/aim controlled by target)"
        size_hint = "yellow frame: size | " if area_shape(self.node) else ""
        hint = action or ("MMB/center: move | XYZ: move | " + size_hint + "RMB: settings" if lookat else
                          "MMB/center: move | XYZ: move | rings: rotate | Shift: surface aim / rotation snap | RMB: settings")
        text = "IK Light Handles | " + label + " | " + hint
        if text != self._last_prompt:
            self.scene_viewer.setPromptMessage(text)
            self._last_prompt = text

    def _lookat_path(self):
        """A nonempty native OBJ Look At path owns orientation, even if broken."""
        if self.node is None:
            return ""
        try:
            parm = self.node.parm("lookatpath")
            return parm.evalAsString().strip() if parm is not None else ""
        except hou.ObjectWasDeleted:
            return ""

    def _frame(self):
        node = self.node
        matrix = node.worldTransform()
        x_axis = hou.Vector3(matrix.at(0, 0), matrix.at(0, 1), matrix.at(0, 2)).normalized()
        y_axis = hou.Vector3(matrix.at(1, 0), matrix.at(1, 1), matrix.at(1, 2)).normalized()
        z_axis = hou.Vector3(matrix.at(2, 0), matrix.at(2, 1), matrix.at(2, 2)).normalized()
        origin = node.origin()
        if area_shape(node) is None:
            # No size frame: areasize means nothing, keep the base handle size.
            return origin, x_axis, y_axis, z_axis, HANDLE_REF_HALF, HANDLE_REF_HALF
        half_w = max(MIN_SIZE, node.parm(WIDTH_PARM).eval()) * 0.5
        half_h = max(MIN_SIZE, node.parm(HEIGHT_PARM).eval()) * 0.5
        return origin, x_axis, y_axis, z_axis, half_w, half_h

    def _plane_coords_on_frame(self, frame, ray_origin, ray_dir):
        origin, x_axis, y_axis, z_axis, _, _ = frame
        denom = ray_dir.dot(z_axis)
        if abs(denom) < 1e-7:
            return None

        t = (origin - ray_origin).dot(z_axis) / denom
        if t <= 0.0:
            return None

        hit = ray_origin + ray_dir * t
        delta = hit - origin
        return delta.dot(x_axis), delta.dot(y_axis)

    def _ray_plane_hit(self, ray_origin, ray_dir, plane_origin, plane_normal):
        denom = ray_dir.dot(plane_normal)
        if abs(denom) < 1e-7:
            return None

        t = (plane_origin - ray_origin).dot(plane_normal) / denom
        if t <= 0.0:
            return None
        return ray_origin + ray_dir * t

    def _ray_axis_param(self, ray_origin, ray_dir, axis_origin, axis_dir):
        w0 = axis_origin - ray_origin
        b = ray_dir.dot(axis_dir)
        d = ray_dir.dot(w0)
        e = axis_dir.dot(w0)
        denom = 1.0 - b * b
        if abs(denom) < 1e-7:
            return -e  # parallel: the axis point nearest the ray origin
        return (b * d - e) / denom

    def _ray_segment_distance(self, ray_origin, ray_dir, a, b):
        axis = b - a
        length = axis.length()
        if length <= 1e-7:
            return 1e9, 0.0

        axis_dir = axis / length
        param = self._ray_axis_param(ray_origin, ray_dir, a, axis_dir)
        param = min(length, max(0.0, param))
        point = a + axis_dir * param

        ray_t = (point - ray_origin).dot(ray_dir)
        if ray_t <= 0.0:
            return 1e9, param
        ray_point = ray_origin + ray_dir * ray_t
        return (point - ray_point).length(), param

    def _ray_point_distance(self, ray_origin, ray_dir, point):
        ray_t = (point - ray_origin).dot(ray_dir)
        if ray_t <= 0.0:
            return 1e9
        ray_point = ray_origin + ray_dir * ray_t
        return (point - ray_point).length()

    def _angle_on_plane(self, point, origin, u_axis, v_axis):
        delta = point - origin
        return math.degrees(math.atan2(delta.dot(v_axis), delta.dot(u_axis)))

    def _pick_handle(self, lx, ly, frame, shape="rect"):
        _, _, _, _, half_w, half_h = frame
        tol_x = max(0.16 * half_w, 0.06)
        tol_y = max(0.16 * half_h, 0.06)
        if shape is None:
            return None
        if shape == "disc":
            # An ellipse has no corners: only its four extreme points.
            for sx, sy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                if abs(lx - sx * half_w) <= tol_x and abs(ly - sy * half_h) <= tol_y:
                    return sx, sy
            return None

        for sx in (-1, 1):
            for sy in (-1, 1):
                if abs(lx - sx * half_w) <= tol_x and abs(ly - sy * half_h) <= tol_y:
                    return sx, sy

        for sx in (-1, 1):
            if abs(lx - sx * half_w) <= tol_x and -half_h <= ly <= half_h:
                return sx, 0

        for sy in (-1, 1):
            if abs(ly - sy * half_h) <= tol_y and -half_w <= lx <= half_w:
                return 0, sy

        return None

    def _handle_scale(self, half_w, half_h):
        # Scale with the GEOMETRIC MEAN of the two half-sizes. Plain max() lets a
        # single long dimension blow the handles up (a wide-but-short light);
        # plain min() collapses them to the base size on a thin "strip" light
        # where they look tiny against the long side. sqrt(w*h) sits between the
        # two -- a wide/short light stays reasonably compact, and a strip keeps
        # handles that still scale with the long dimension instead of bottoming
        # out at the minimum.
        return float(self.settings["gizmo_scale"]) * max(1.0, math.sqrt(max(half_w, MIN_SIZE) * max(half_h, MIN_SIZE)) / HANDLE_REF_HALF)

    def _control_metrics(self, half_w, half_h):
        scale = self._handle_scale(half_w, half_h)
        return AXIS_LENGTH * scale, RING_RADIUS * scale, PICK_TOL * scale

    def _pick_axis(self, frame, ray_origin, ray_dir):
        origin, x_axis, y_axis, z_axis, _, _ = frame
        axis_len, _, tol = self._control_metrics(frame[4], frame[5])
        choices = [
            ("axis_x", x_axis, origin + x_axis * axis_len),
            ("axis_y", y_axis, origin + y_axis * axis_len),
            ("axis_z", z_axis, origin + z_axis * axis_len),
        ]

        best = None
        best_dist = 1e9
        for name, axis, end in choices:
            dist, param = self._ray_segment_distance(ray_origin, ray_dir, origin, end)
            if dist < best_dist:
                best = (name, axis, self._ray_axis_param(ray_origin, ray_dir, origin, axis))
                best_dist = dist

        if best is not None and best_dist <= tol:
            return best
        return None

    def _pick_center(self, frame, ray_origin, ray_dir):
        origin, _, _, _, half_w, half_h = frame
        _, _, tol = self._control_metrics(half_w, half_h)
        return self._ray_point_distance(ray_origin, ray_dir, origin) <= tol * 1.25

    def _direction_tip(self, frame):
        origin, _, _, z_axis, half_w, half_h = frame
        axis_len, _, _ = self._control_metrics(half_w, half_h)
        return origin - z_axis * (axis_len * DIR_LENGTH_SCALE)

    def _pick_aim_tip(self, frame, ray_origin, ray_dir):
        origin, _, _, _, half_w, half_h = frame
        _, _, tol = self._control_metrics(half_w, half_h)
        return self._ray_point_distance(ray_origin, ray_dir, self._direction_tip(frame)) <= tol * 1.35

    def _ray_sphere_hit(self, ray_origin, ray_dir, center, radius):
        oc = ray_origin - center
        b = 2.0 * oc.dot(ray_dir)
        c = oc.dot(oc) - radius * radius
        disc = b * b - 4.0 * c
        if disc < 0.0:
            return None
        root = math.sqrt(disc)
        t0 = (-b - root) * 0.5
        t1 = (-b + root) * 0.5
        t = t0 if t0 > 0.0 else t1
        if t <= 0.0:
            return None
        return ray_origin + ray_dir * t

    def _pick_rotation_sphere(self, frame, ray_origin, ray_dir):
        origin, x_axis, y_axis, z_axis, half_w, half_h = frame
        _, radius, _ = self._control_metrics(half_w, half_h)
        hit = self._ray_sphere_hit(ray_origin, ray_dir, origin, radius * SPHERE_PICK_SCALE)
        if hit is None:
            return None
        return "trackball", hit

    def _ring_hit_from_ray(self, origin, normal, u_axis, v_axis, radius, ray_origin, ray_dir):
        # Pick the same polygon that is drawn. Segment distances work edge-on
        # as well as face-on; cached trig avoids 576 sin/cos calls per event.
        best = None
        best_dist = 1e9
        points = self._ring_points(origin, u_axis, v_axis, radius)
        for a, b in zip(points, points[1:] + points[:1]):
            dist, param = self._ray_segment_distance(ray_origin, ray_dir, a, b)
            if dist < best_dist:
                best = a + (b - a).normalized() * param
                best_dist = dist

        if best is None:
            return None
        return best, best_dist

    def _pick_ring(self, frame, ray_origin, ray_dir):
        origin, x_axis, y_axis, z_axis, half_w, half_h = frame
        _, radius, _ = self._control_metrics(half_w, half_h)
        if self._ray_point_distance(ray_origin, ray_dir, origin) > radius + RING_PICK_TOL * self._handle_scale(half_w, half_h):
            return None
        choices = [
            ("rot_x", x_axis, y_axis, z_axis),
            ("rot_y", y_axis, z_axis, x_axis),
            ("rot_z", z_axis, x_axis, y_axis),
        ]

        best = None
        best_dist = 1e9
        for name, normal, u_axis, v_axis in choices:
            hit = self._ring_hit_from_ray(origin, normal, u_axis, v_axis, radius, ray_origin, ray_dir)
            if hit is not None and hit[1] < best_dist:
                best = (name, normal, u_axis, v_axis, hit[0], hit[1])
                best_dist = hit[1]

        if best is not None and best_dist <= RING_PICK_TOL * self._handle_scale(half_w, half_h):
            return best
        return None

    def _set_world_origin(self, world_origin):
        # Do not invert/decompose the evaluated world matrix: OBJ Look At adds
        # a position-dependent orientation that setWorldTransform cannot undo
        # reliably. Solve only t from the *unconstrained* parameter transform.
        # World delta -> pretransform/parent space -> parameter translation,
        # retaining r/s/p/pr, Look At, and all six transform orders.
        start = self._grab["parm_transform"]
        delta = (world_origin - self._grab["origin"]).multiplyAsDir(self._grab["translation_inverse"])
        local_origin = hou.Vector3(tuple(start.at(3, j) for j in range(3))) + delta
        axes = [tuple(start.at(i, j) for j in range(3)) for i in range(3)]
        translated = _basis_matrix(axes, local_origin)
        values = translated.explode(**self._grab["transform_components"])["translate"]
        _write_parms(zip(self.node.parmTuple("t"), tuple(values)))

    def _write_world_transform(self, matrix):
        if self._lookat_path():
            raise hou.OperationFailed("Look At controls orientation; clear Look At to use rotation/aim handles.")
        if matrix == self._grab.get("last_written_transform"):
            return
        # setWorldTransform leaves keyed t/r/s pending, like a handle with
        # Auto Key off. With Auto Key on, turn those changes into keys.
        parms = [_source_parm(parm) for name in ("t", "r", "s") for parm in self.node.parmTuple(name)]
        before = [parm.eval() for parm in parms]
        self.node.setWorldTransform(matrix, fail_on_locked_parms=True)
        self._grab["last_written_transform"] = matrix
        if _auto_key():
            for parm, value in zip(parms, before):
                if parm.isPending() and parm.eval() != value:
                    # set() with the pending value is a no-op; key it instead.
                    key = hou.Keyframe()
                    key.setFrame(hou.frame())
                    key.setValue(parm.eval())
                    parm.setKeyframe(key)

    def _surface_aim_modifier(self, device):
        return device.isShiftKey()

    def _iter_surface_nodes(self):
        selected = self.settings["surface_mode"] == "selected"
        root = hou.node("/obj")
        pending = list(hou.selectedNodes()) if selected else list(root.children() if root else ())
        seen = set()
        while pending:
            node = pending.pop()
            try:
                if node.sessionId() in seen or node == self.node:
                    continue
                seen.add(node.sessionId())
                if isinstance(node, hou.SopNode):
                    if selected:
                        yield node
                    continue
                if not isinstance(node, hou.ObjNode):
                    continue
                if not selected and not node.isObjectDisplayed():
                    continue
                if node.childTypeCategory() == hou.objNodeTypeCategory():
                    pending.extend(node.children())
                elif node.displayNode() is not None:
                    yield node
            except hou.Error:
                continue

    def _prepare_surfaces(self):
        # Hold Geometry references for the gesture so Houdini can reuse its
        # intersection acceleration structures. Rebuild on the next gesture.
        self._surface_cache = []
        self._surface_errors = []
        for node in self._iter_surface_nodes():
            try:
                obj = node if isinstance(node, hou.ObjNode) else node.creator()
                if obj == self.node:
                    continue
                sop = node.displayNode() if isinstance(node, hou.ObjNode) else node
                geo = sop.geometry()
                bounds = geo.boundingBox()
                extent = (bounds.maxvec() - bounds.minvec()).length()
                if extent <= 0.0:
                    continue
                xform = obj.worldTransform()
                self._surface_cache.append((obj, geo, xform, xform.inverted(), bounds, extent))
            except hou.Error as exc:
                self._surface_errors.append(str(exc).splitlines()[0])

    @staticmethod
    def _ray_box_interval(origin, direction, bounds, padding):
        near, far = 0.0, float("inf")
        lo, hi = bounds.minvec(), bounds.maxvec()
        for i in range(3):
            if abs(direction[i]) < 1e-15:
                if origin[i] < lo[i] - padding or origin[i] > hi[i] + padding:
                    return None
                continue
            a = (lo[i] - padding - origin[i]) / direction[i]
            b = (hi[i] + padding - origin[i]) / direction[i]
            near, far = max(near, min(a, b)), min(far, max(a, b))
            if near > far:
                return None
        return near, far

    def _node_surface_hit(self, surface, ray_origin, ray_dir):
        node, geometry, xform, inverse, bounds, extent = surface
        try:
            node.path()  # Detect deletion during a gesture.
            local_origin = ray_origin * inverse
            local_dir = ray_dir.multiplyAsDir(inverse)
            if local_dir.length() <= 1e-30:
                return None
            local_dir = local_dir.normalized()
            tolerance = max(1e-9, min(0.01, extent * 1e-7))
            interval = self._ray_box_interval(local_origin, local_dir, bounds, tolerance * 4.0)
            if interval is None:
                return None
            # Start near the object's bounds: improves precision when the
            # viewport ray begins very far away in a large world.
            offset = max(0.0, interval[0] - tolerance * 4.0)
            local_origin += local_dir * offset
            position = hou.Vector3()
            normal = hou.Vector3()
            uvw = hou.Vector3()
            prim = geometry.intersect(
                local_origin, local_dir, position, normal, uvw,
                tolerance=tolerance, min_hit=0.0,
                max_hit=max(tolerance, interval[1] - offset + tolerance * 4.0),
            )
            if prim < 0:
                return None
            world_position = position * xform
            return world_position, (world_position - ray_origin).length()
        except hou.Error as exc:
            message = str(exc).splitlines()[0]
            if message not in self._surface_errors:
                self._surface_errors.append(message)
            return None

    def _surface_aim_target(self, ui_event, ray_origin, ray_dir, device):
        # Geometry modes deliberately use actual surfaces, independent of
        # viewport grid/point snapping and its distance/display restrictions.
        if self.settings["surface_mode"] == "snapping":
            try:
                snap = ui_event.snappingRay()
                if snap.get("snapped") and "snap_pos" in snap:
                    self._surface_status = "viewport snap"
                    return snap["snap_pos"]
            except hou.Error as exc:
                self._surface_status = "snapping unavailable: " + str(exc)
                return None
            self._surface_status = "no viewport snap; enable snapping or choose Visible OBJ geometry"
            return None

        if self._surface_cache is None:
            self._prepare_surfaces()

        best = None
        best_dist = 1e18
        for surface in self._surface_cache:
            hit = self._node_surface_hit(surface, ray_origin, ray_dir)
            if hit is not None and hit[1] < best_dist:
                best, best_dist = hit
        self._surface_status = "surface hit" if best is not None else "no surface hit (%d geometry objects)" % len(self._surface_cache)
        if self._surface_errors:
            self._surface_status += "; skipped geometry: " + self._surface_errors[0]
        return best

    def _begin_surface_aim_drag(self, target, device):
        self._begin_drag("aim_surface", (0.0, 0.0), device)
        self._set_aim_at(target)

    def _begin_drag(self, kind, coords, device):
        lookat = self._lookat_path()
        orientation = kind in ("aim", "aim_surface", "trackball", "rot_x", "rot_y", "rot_z")
        if lookat and orientation:
            raise hou.OperationFailed("Look At controls orientation; clear Look At to use rotation/aim handles.")
        if orientation:
            # setWorldTransform silently skips an expression-driven rotation.
            for parm in self.node.parmTuple("r"):
                if _is_expression_driven(parm):
                    raise hou.OperationFailed(parm.name() + " is driven by an expression")
        frame = self._frame()
        origin, x_axis, y_axis, z_axis, half_w, half_h = frame
        translation = {}
        if kind in ("center", "axis_x", "axis_y", "axis_z"):
            translation = {
                "parm_transform": self.node.parmTransform(),
                "translation_inverse": (self.node.preTransform() * self.node.parentAndSubnetTransform()).inverted(),
                "transform_components": {
                    "transform_order": self.node.parm("xOrd").evalAsString(),
                    "rotate_order": self.node.parm("rOrd").evalAsString(),
                    "pivot": hou.Vector3(self.node.parmTuple("p").eval()),
                    "pivot_rotate": hou.Vector3(self.node.parmTuple("pr").eval()),
                },
            }
        if not self._undo_open:
            action = "Resize" if isinstance(kind, tuple) else UNDO_LABELS.get(kind, "Edit")
            self.scene_viewer.beginStateUndo(UNDO_PREFIX + action)
            self._undo_open = True
        self._grab = {
            "node": self.node,
            "lookat_path": lookat,
            "world_transform": self.node.worldTransform(),
            "kind": kind,
            "coords": coords,
            "frame": frame,
            "origin": origin,
            "x_axis": x_axis,
            "y_axis": y_axis,
            "z_axis": z_axis,
            "half_w": half_w,
            "half_h": half_h,
        }
        self._grab.update(translation)
        self._hover = kind

        if kind == "center":
            self._set_prompt("moving freely in view plane")
        elif kind in ("axis_x", "axis_y", "axis_z"):
            self._set_prompt("moving along local axis")
        elif kind in ("rot_x", "rot_y", "rot_z"):
            self._set_prompt("rotating around local axis")
        elif kind == "trackball":
            self._set_prompt("rotating light")
        elif kind in ("aim", "aim_surface"):
            self._set_prompt("aiming light; hold Shift to aim at geometry")
        else:
            self._set_prompt("resizing area")

    def _begin_axis_drag(self, picked_axis, device):
        name, axis, param = picked_axis
        self._begin_drag(name, (0.0, 0.0), device)
        self._grab["axis"] = axis
        self._grab["axis_param"] = param

    def _begin_center_drag(self, ray_origin, ray_dir, device):
        self._begin_drag("center", (0.0, 0.0), device)
        self._grab["view_normal"] = ray_dir.normalized()
        self._grab["view_hit"] = self._ray_plane_hit(
            ray_origin, ray_dir, self._grab["origin"], self._grab["view_normal"]
        )

    def _begin_aim_drag(self, ray_origin, ray_dir, device):
        self._begin_drag("aim", (0.0, 0.0), device)
        self._grab["aim_tip"] = self._direction_tip(self._grab["frame"])
        self._grab["aim_view_normal"] = ray_dir.normalized()
        self._grab["aim_view_hit"] = self._ray_plane_hit(
            ray_origin, ray_dir, self._grab["aim_tip"], self._grab["aim_view_normal"]
        )

    def _begin_trackball_drag(self, picked_sphere, device, ray_origin, ray_dir):
        name, hit = picked_sphere
        self._begin_drag(name, (0.0, 0.0), device)
        _, radius, _ = self._control_metrics(self._grab["half_w"], self._grab["half_h"])
        self._grab["trackball_normal"] = ray_dir.normalized() * -1.0
        self._grab["sphere_radius"] = radius * SPHERE_PICK_SCALE
        self._grab["trackball_start_vec"] = self._trackball_vec(ray_origin, ray_dir)

    def _begin_ring_drag(self, picked_ring, device):
        name, normal, u_axis, v_axis, hit = picked_ring[:5]
        self._begin_drag(name, (0.0, 0.0), device)
        self._grab["ring_normal"] = normal
        self._grab["ring_u"] = u_axis
        self._grab["ring_v"] = v_axis
        _, ring_radius, _ = self._control_metrics(self._grab["half_w"], self._grab["half_h"])
        self._grab["ring_radius"] = ring_radius
        self._grab["ring_angle"] = self._angle_on_plane(hit, self._grab["origin"], u_axis, v_axis)

    def _rotate_vec(self, vec, axis, angle):
        axis = axis.normalized()
        c = math.cos(angle)
        s = math.sin(angle)
        return vec * c + axis.cross(vec) * s + axis * (axis.dot(vec) * (1.0 - c))

    def _set_axes_rotation(self, x_axis, y_axis, z_axis):
        start_basis = _basis_matrix(self._grab["frame"][1:4])
        rotation = start_basis.inverted() * _basis_matrix((x_axis, y_axis, z_axis))
        start = self._grab["world_transform"]
        rows = [hou.Vector3(tuple(start.at(i, j) for j in range(3))).multiplyAsDir(rotation)
                for i in range(3)]
        self._write_world_transform(_basis_matrix(rows, self._grab["origin"]))

    def _set_rotated_axes(self, axis, angle):
        x_axis = self._rotate_vec(self._grab["x_axis"], axis, angle).normalized()
        y_axis = self._rotate_vec(self._grab["y_axis"], axis, angle).normalized()
        z_axis = self._rotate_vec(self._grab["z_axis"], axis, angle).normalized()
        self._set_axes_rotation(x_axis, y_axis, z_axis)

    def _set_aim_at(self, target):
        aim = target - self._grab["origin"]
        if aim.length() <= 1e-7:
            return

        z_axis = (aim.normalized() * -1.0)
        if self.settings["preserve_roll"]:
            # Parallel-transport the starting frame by the shortest rotation
            # from the old normal to the new one (no extra twist).
            old_z = self._grab["z_axis"]
            axis = old_z.cross(z_axis)
            dot = max(-1.0, min(1.0, old_z.dot(z_axis)))
            if axis.length() > 1e-7:
                reference_x = self._rotate_vec(self._grab["x_axis"], axis, math.acos(dot))
            elif dot < 0.0:
                reference_x = self._grab["x_axis"]  # deterministic 180-degree turn about X
            else:
                reference_x = self._grab["x_axis"]
        else:
            # World Y up; use the starting X as a stable pole fallback.
            reference_x = hou.Vector3(0.0, 1.0, 0.0).cross(z_axis)
            if reference_x.length() <= 1e-5:
                reference_x = self._grab["x_axis"]
        x_axis = reference_x - z_axis * reference_x.dot(z_axis)
        if x_axis.length() <= 1e-7:
            x_axis = self._grab["y_axis"].cross(z_axis)
        if x_axis.length() <= 1e-7:
            x_axis = hou.Vector3(1.0, 0.0, 0.0)
            if abs(x_axis.dot(z_axis)) > 0.98:
                x_axis = hou.Vector3(0.0, 1.0, 0.0)
            x_axis = x_axis - z_axis * x_axis.dot(z_axis)

        x_axis = x_axis.normalized()
        y_axis = z_axis.cross(x_axis).normalized()
        self._set_axes_rotation(x_axis, y_axis, z_axis)

    def _trackball_vec(self, ray_origin, ray_dir):
        origin = self._grab["origin"]
        normal = self._grab.get("trackball_normal")
        if normal is None:
            normal = ray_dir.normalized() * -1.0
            self._grab["trackball_normal"] = normal
        radius = self._grab.get("sphere_radius", RING_RADIUS * SPHERE_PICK_SCALE)
        self._grab["sphere_radius"] = radius
        hit = self._ray_plane_hit(ray_origin, ray_dir, origin, normal)
        if hit is None:
            return None

        planar = hit - origin
        dist = planar.length()
        if dist <= 1e-7:
            return normal
        soft_limit = radius * TRACKBALL_SOFT_EDGE
        if dist <= soft_limit:
            depth = math.sqrt(max(0.0, radius * radius - dist * dist))
        else:
            depth = (soft_limit * soft_limit) / max(dist, 1e-7)
        return ((planar + normal * depth) / radius).normalized()

    def _set_arcball_tumble(self, ray_origin, ray_dir):
        start = self._grab.get("trackball_start_vec")
        current = self._trackball_vec(ray_origin, ray_dir)
        if start is None or current is None:
            return

        axis = start.cross(current)
        if axis.length() <= 1e-7:
            return

        dot = max(-1.0, min(1.0, start.dot(current)))
        angle = math.acos(dot)
        x_axis = self._rotate_vec(self._grab["x_axis"], axis, angle).normalized()
        y_axis = self._rotate_vec(self._grab["y_axis"], axis, angle).normalized()
        z_axis = self._rotate_vec(self._grab["z_axis"], axis, angle).normalized()
        self._set_axes_rotation(x_axis, y_axis, z_axis)

    def _apply_drag(self, coords, device, ray_origin, ray_dir, ui_event):
        if self._grab is None or self.node is None:
            return

        if self._lookat_path() != self._grab["lookat_path"]:
            self._finish_drag()
            self._set_prompt("Look At changed; start a new drag")
            return

        kind = self._grab["kind"]
        if kind == "center":
            hit = self._ray_plane_hit(
                ray_origin, ray_dir, self._grab["origin"], self._grab["view_normal"]
            )
            if hit is None or self._grab["view_hit"] is None:
                return
            self._set_world_origin(self._grab["origin"] + (hit - self._grab["view_hit"]))

        elif kind in ("axis_x", "axis_y", "axis_z"):
            param = self._ray_axis_param(ray_origin, ray_dir, self._grab["origin"], self._grab["axis"])
            delta = self._grab["axis"] * (param - self._grab["axis_param"])
            self._set_world_origin(self._grab["origin"] + delta)

        elif kind == "trackball":
            self._set_arcball_tumble(ray_origin, ray_dir)

        elif kind == "aim_surface":
            target = self._surface_aim_target(ui_event, ray_origin, ray_dir, device)
            if target is not None:
                self._set_aim_at(target)
            self._set_prompt("aiming | " + self._surface_status)

        elif kind == "aim":
            if self._surface_aim_modifier(device):
                target = self._surface_aim_target(ui_event, ray_origin, ray_dir, device)
                if target is not None:
                    self._set_aim_at(target)
                self._set_prompt("aiming | " + self._surface_status)
                return

            hit = self._ray_plane_hit(
                ray_origin, ray_dir, self._grab["aim_tip"], self._grab["aim_view_normal"]
            )
            if hit is None or self._grab["aim_view_hit"] is None:
                return
            self._set_aim_at(self._grab["aim_tip"] + (hit - self._grab["aim_view_hit"]))

        elif kind in ("rot_x", "rot_y", "rot_z"):
            origin = self._grab["origin"]
            u_axis = self._grab["ring_u"]
            v_axis = self._grab["ring_v"]
            # The rotation angle is just the ray/ring-plane intersection projected
            # onto the ring's u/v basis -- one analytic ray-plane hit, no per-point
            # search. Fall back to the brute-force nearest point only at grazing
            # angles, where the plane intersection is unstable.
            hit = self._ray_plane_hit(ray_origin, ray_dir, origin, self._grab["ring_normal"])
            if hit is None:
                ring_hit = self._ring_hit_from_ray(
                    origin, self._grab["ring_normal"], u_axis, v_axis,
                    self._grab["ring_radius"], ray_origin, ray_dir,
                )
                if ring_hit is None:
                    return
                hit = ring_hit[0]
            if (hit - origin).length() <= 1e-7:
                return

            angle = self._angle_on_plane(hit, origin, u_axis, v_axis)
            delta = angle - self._grab.get("ring_previous_angle", self._grab["ring_angle"])
            while delta > 180.0:
                delta -= 360.0
            while delta < -180.0:
                delta += 360.0
            self._grab["ring_previous_angle"] = angle
            delta += self._grab.get("ring_total_angle", 0.0)
            self._grab["ring_total_angle"] = delta

            # Hold Shift to snap the turn to the configured increment,
            # measured from the orientation at the start of the drag.
            if self._surface_aim_modifier(device):
                step = float(self.settings["snap_degrees"])
                delta = round(delta / step) * step

            self._set_rotated_axes(self._grab["ring_normal"], math.radians(delta))
            self._set_prompt("rotating %s: %.1f deg | Shift snap: %s deg" % (kind[-1].upper(), delta, self.settings["snap_degrees"]))

        else:
            sx, sy = kind
            lx, ly = coords
            start_lx, start_ly = self._grab["coords"]
            pairs = []
            if sx:
                pairs.append((self.node.parm(WIDTH_PARM),
                              max(MIN_SIZE, 2.0 * (self._grab["half_w"] + sx * (lx - start_lx)))))
            if sy:
                pairs.append((self.node.parm(HEIGHT_PARM),
                              max(MIN_SIZE, 2.0 * (self._grab["half_h"] + sy * (ly - start_ly)))))
            _write_parms(pairs)

    def _add_polyline(self, geo, points, color=None, closed=False):
        poly = geo.createPolygon(is_closed=closed)
        for pos in points:
            point = geo.createPoint()
            point.setPosition(pos)
            if color is not None:
                point.setAttribValue("Cd", color)
            poly.addVertex(point)

    def _add_point(self, geo, pos):
        point = geo.createPoint()
        point.setPosition(pos)

    def _add_axis_arrow(self, geo, origin, axis, side_a, side_b, length, color, arrow_size=ARROW_SIZE):
        end = origin + axis * length
        self._add_polyline(geo, [origin, end], color)
        self._add_polyline(geo, [end, end - axis * arrow_size + side_a * (arrow_size * 0.55)], color)
        self._add_polyline(geo, [end, end - axis * arrow_size - side_a * (arrow_size * 0.55)], color)
        self._add_polyline(geo, [end, end - axis * arrow_size + side_b * (arrow_size * 0.55)], color)
        self._add_polyline(geo, [end, end - axis * arrow_size - side_b * (arrow_size * 0.55)], color)

    def _ring_points(self, origin, u_axis, v_axis, radius, segments=None):
        segments = segments or int(self.settings["ring_segments"])
        return [origin + u_axis * (c * radius) + v_axis * (s * radius)
                for c, s in _unit_circle(segments)]

    def _build_center_geo(self):
        """The single white centre point; never changes in local space."""
        geo = hou.Geometry()
        self._add_point(geo, hou.Vector3(0.0, 0.0, 0.0))
        return geo

    def _build_lines_geo(self, half_w, half_h, orientation_enabled=True, shape="rect"):
        """All line handles in ONE geometry, coloured per-point via Cd:
        axes + rotation rings (X/Y/Z), the aim line, and the area outline
        (rectangle, ellipse for a disc, none for a light without size)."""
        origin = hou.Vector3(0.0, 0.0, 0.0)
        x_axis = hou.Vector3(1.0, 0.0, 0.0)
        y_axis = hou.Vector3(0.0, 1.0, 0.0)
        z_axis = hou.Vector3(0.0, 0.0, 1.0)
        col_x = hou.Vector3(COL_X[0], COL_X[1], COL_X[2])
        col_y = hou.Vector3(COL_Y[0], COL_Y[1], COL_Y[2])
        col_z = hou.Vector3(COL_Z[0], COL_Z[1], COL_Z[2])
        col_size = hou.Vector3(COL_SIZE[0], COL_SIZE[1], COL_SIZE[2])

        geo = hou.Geometry()
        geo.addAttrib(hou.attribType.Point, "Cd", hou.Vector3(1.0, 1.0, 1.0))

        axis_len, ring_radius, _ = self._control_metrics(half_w, half_h)
        arrow_size = ARROW_SIZE * self._handle_scale(half_w, half_h)
        self._add_axis_arrow(geo, origin, x_axis, y_axis, z_axis, axis_len, col_x, arrow_size)
        self._add_axis_arrow(geo, origin, y_axis, x_axis, z_axis, axis_len, col_y, arrow_size)
        self._add_axis_arrow(geo, origin, z_axis, x_axis, y_axis, axis_len, col_z, arrow_size)
        if orientation_enabled:
            self._add_polyline(geo, self._ring_points(origin, y_axis, z_axis, ring_radius), col_x, closed=True)
            self._add_polyline(geo, self._ring_points(origin, z_axis, x_axis, ring_radius), col_y, closed=True)
            self._add_polyline(geo, self._ring_points(origin, x_axis, y_axis, ring_radius), col_z, closed=True)

        dir_tip = origin - z_axis * (axis_len * DIR_LENGTH_SCALE)
        self._add_polyline(geo, [origin, dir_tip], col_size)

        if shape == "rect":
            corners = [
                hou.Vector3(-half_w, -half_h, 0.0),
                hou.Vector3(half_w, -half_h, 0.0),
                hou.Vector3(half_w, half_h, 0.0),
                hou.Vector3(-half_w, half_h, 0.0),
            ]
            self._add_polyline(geo, corners, col_size, closed=True)
        elif shape == "disc":
            outline = [hou.Vector3(c * half_w, s * half_h, 0.0)
                       for c, s in _unit_circle(int(self.settings["ring_segments"]))]
            self._add_polyline(geo, outline, col_size, closed=True)
        return geo

    def _build_point_size_geo(self, half_w, half_h, orientation_enabled=True, shape="rect"):
        """Uniform-colour handle points: size grips + the aim tip."""
        geo = hou.Geometry()
        edges = [(-half_w, 0.0), (half_w, 0.0), (0.0, -half_h), (0.0, half_h)]
        corners = [(-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h)]
        centers = {"rect": corners + edges, "disc": edges}.get(shape, [])
        for cx, cy in centers:
            self._add_point(geo, hou.Vector3(cx, cy, 0.0))

        axis_len, _, _ = self._control_metrics(half_w, half_h)
        if orientation_enabled:
            self._add_point(geo, hou.Vector3(0.0, 0.0, -axis_len * DIR_LENGTH_SCALE))
        return geo

    def _plain_line_params(self, color, width):
        return {
            "color1": color,
            "color2": color,
            "line_width": width,
            "fade_factor": OCCLUDED_FADE,
        }

    def _plain_point_params(self, color, radius):
        return {
            "color1": color,
            "radius": radius,
            "style": hou.drawableGeometryPointStyle.SmoothCircle,
            "fade_factor": OCCLUDED_FADE,
        }

    def _pick_control(self, frame, ray_origin, ray_dir):
        """Shared hover/click priority; returns (kind, payload)."""
        orientation_enabled = not self._lookat_path()
        if self._pick_center(frame, ray_origin, ray_dir):
            return "center", None
        if orientation_enabled and self._pick_aim_tip(frame, ray_origin, ray_dir):
            return "aim", None
        ring = self._pick_ring(frame, ray_origin, ray_dir) if orientation_enabled else None
        if ring is not None and ring[5] <= RING_EXCLUSIVE_TOL * self._handle_scale(frame[4], frame[5]):
            return ring[0], ring
        axis = self._pick_axis(frame, ray_origin, ray_dir)
        if axis is not None:
            return axis[0], axis
        shape = area_shape(self.node)
        coords = self._plane_coords_on_frame(frame, ray_origin, ray_dir) if shape else None
        if coords is not None:
            handle = self._pick_handle(*coords, frame, shape)
            if handle is not None:
                return handle, coords
        sphere = self._pick_rotation_sphere(frame, ray_origin, ray_dir) if orientation_enabled else None
        if sphere is not None:
            return "trackball", sphere
        if ring is not None:
            return ring[0], ring
        return None, None

    def _build_highlight(self, half_w, half_h):
        lines, points = hou.Geometry(), hou.Geometry()
        origin = hou.Vector3(0.0, 0.0, 0.0)
        axes = (hou.Vector3(1.0, 0.0, 0.0), hou.Vector3(0.0, 1.0, 0.0), hou.Vector3(0.0, 0.0, 1.0))
        length, radius, _ = self._control_metrics(half_w, half_h)
        kind = self._hover
        if kind == "center":
            self._add_point(points, origin)
        elif kind in ("aim", "aim_surface"):
            tip = origin - axes[2] * (length * DIR_LENGTH_SCALE)
            self._add_polyline(lines, [origin, tip])
            self._add_point(points, tip)
        elif isinstance(kind, tuple):
            sx, sy = kind
            self._add_point(points, hou.Vector3(sx * half_w, sy * half_h, 0.0))
            # A rectangle edge grip also lights its edge; a disc grip is a point.
            if area_shape(self.node) == "rect":
                if not sy:
                    self._add_polyline(lines, [(sx * half_w, -half_h, 0), (sx * half_w, half_h, 0)])
                elif not sx:
                    self._add_polyline(lines, [(-half_w, sy * half_h, 0), (half_w, sy * half_h, 0)])
        elif kind and kind.startswith("axis_"):
            index = "xyz".index(kind[-1])
            self._add_axis_arrow(lines, origin, axes[index], axes[(index + 1) % 3],
                                 axes[(index + 2) % 3], length, None,
                                 ARROW_SIZE * self._handle_scale(half_w, half_h))
        elif kind and (kind.startswith("rot_") or kind == "trackball"):
            indices = range(3) if kind == "trackball" else ("xyz".index(kind[-1]),)
            for i in indices:
                self._add_polyline(lines, self._ring_points(origin, axes[(i + 1) % 3], axes[(i + 2) % 3], radius), closed=True)
        self.highlight.setGeometry(lines)
        self.highlight_points.setGeometry(points)

    def onDraw(self, kwargs):
        previous = self.node
        self.node = self._resolve_node_cached()
        if self.node is None:
            if self._grab is not None:
                self._finish_drag()
            return
        if previous != self.node:
            self._hover = None
            self._set_prompt()

        lookat = self._lookat_path()
        if lookat != self._last_lookat_path:
            self._last_lookat_path = lookat
            self._hover = None
            self._set_prompt()

        origin, x_axis, y_axis, z_axis, half_w, half_h = self._frame()
        draw_handle = kwargs["draw_handle"]

        if self._static_geos is None:
            self._static_geos = self._build_center_geo()
            self.point_center.setGeometry(self._static_geos)

        # The merged line geometry and the handle points both contain the area
        # rectangle, so they rebuild only when areasize changes (never on the
        # move/rotate hot path).
        shape = area_shape(self.node)
        size_key = (round(half_w, 6), round(half_h, 6), self.settings["gizmo_scale"], self.settings["ring_segments"], bool(lookat), shape)
        if size_key != self._size_geo_key:
            self.lines.setGeometry(self._build_lines_geo(half_w, half_h, not lookat, shape))
            self.point_size.setGeometry(self._build_point_size_geo(half_w, half_h, not lookat, shape))
            self._size_geo_key = size_key
        hover_key = (size_key, self._hover)
        if self._hover is not None and hover_key != self._hover_geo_key:
            self._build_highlight(half_w, half_h)
            self._hover_geo_key = hover_key

        xform = hou.Matrix4((
            (x_axis[0], x_axis[1], x_axis[2], 0.0),
            (y_axis[0], y_axis[1], y_axis[2], 0.0),
            (z_axis[0], z_axis[1], z_axis[2], 0.0),
            (origin[0], origin[1], origin[2], 1.0),
        ))
        if xform != self._last_xform:
            for drawable in self._all_drawables:
                drawable.setTransform(xform)
            self._last_xform = xform

        for drawable in self._drawables:
            drawable.draw(draw_handle)
        if self._hover is not None:
            self.highlight.draw(draw_handle)
            self.highlight_points.draw(draw_handle)

    def onMouseEvent(self, kwargs):
        event = kwargs["ui_event"]
        device = event.device()
        reason = event.reason()
        if reason == hou.uiEventReason.Changed:
            was_dragging = self._grab is not None
            self._finish_drag()
            if was_dragging:
                self._set_prompt()  # a stopped edit keeps its "edit stopped" message
            return was_dragging

        if self._grab is None:
            previous = self.node
            self.node = self._resolve_node_cached()
            if previous != self.node:
                self._hover = None
                self._set_prompt()
        if not is_supported_light(self.node):
            self._finish_drag()
            return False

        try:
            return self._handle_mouse(event, device, reason)
        except hou.Error as exc:
            self._finish_drag()
            self._set_prompt("edit stopped: " + str(exc))
            return True

    def _handle_mouse(self, event, device, reason):
        if reason == hou.uiEventReason.Located and self._grab is None:
            ray_origin, ray_dir = event.ray()
            ray_dir = ray_dir.normalized()
            if self._surface_aim_modifier(device) and not self._lookat_path():
                kind = "aim_surface"
            else:
                kind, _ = self._pick_control(self._frame(), ray_origin, ray_dir)
            if kind != self._hover:
                self._hover = kind
                label = "resize area" if isinstance(kind, tuple) else kind
                self._set_prompt(("Hover: " + label.replace("_", " ")) if label else None)
                self.scene_viewer.curViewport().draw()
            return False

        if reason == hou.uiEventReason.Start and not (device.isLeftButton() or device.isMiddleButton()):
            return False
        if self._grab is None and not (device.isLeftButton() or device.isMiddleButton()):
            return False

        ray_origin, ray_dir = event.ray()
        ray_dir = ray_dir.normalized()
        coords = None
        if self._grab is not None and isinstance(self._grab["kind"], tuple):
            coords = self._plane_coords_on_frame(self._grab["frame"], ray_origin, ray_dir)

        if reason == hou.uiEventReason.Start:
            # Resolve immediately on a click, even within the redraw throttle.
            self.node = self._resolve_node()
            if not is_supported_light(self.node):
                return False
            self._surface_cache = None
            frame = self._frame()
            if device.isMiddleButton():
                self._begin_center_drag(ray_origin, ray_dir, device)
                return True

            if device.isLeftButton() and self._surface_aim_modifier(device):
                if self._lookat_path():
                    self._set_prompt("Look At controls orientation; clear Look At to use rotation/aim handles.")
                    return True
                target = self._surface_aim_target(event, ray_origin, ray_dir, device)
                if target is not None:
                    self._begin_surface_aim_drag(target, device)
                    return True
                self._surface_cache = None
                self._set_prompt("Shift aim: " + self._surface_status)
                return True

            kind, payload = self._pick_control(frame, ray_origin, ray_dir)
            if kind == "center":
                self._begin_center_drag(ray_origin, ray_dir, device)
                return True

            if kind == "aim":
                self._begin_aim_drag(ray_origin, ray_dir, device)
                return True

            if kind in ("rot_x", "rot_y", "rot_z"):
                self._begin_ring_drag(payload, device)
                return True

            if kind in ("axis_x", "axis_y", "axis_z"):
                self._begin_axis_drag(payload, device)
                return True

            if isinstance(kind, tuple):
                self._begin_drag(kind, payload, device)
                return True

            if kind == "trackball":
                self._begin_trackball_drag(payload, device, ray_origin, ray_dir)
                return True
            return False

        if reason == hou.uiEventReason.Active:
            if self._grab is None:
                return False
            if coords is None and isinstance(self._grab["kind"], tuple):
                return False
            self._apply_drag(coords, device, ray_origin, ray_dir, event)
            return True

        return False


def createViewerStateTemplate():
    template = hou.ViewerStateTemplate(
        STATE_NAME, "IK Light Handles", hou.objNodeTypeCategory()
    )
    template.bindFactory(State)
    template.bindIcon("OBJ_light")
    menu = hou.ViewerStateMenu("ik_light_handles_settings", "IK Light Handles")
    menu.addToggleItem("preserve_roll", "Aim: preserve roll (off = world Y up)", True)
    for name, (label, choices) in MENU_CHOICES.items():
        submenu = hou.ViewerStateMenu(name + "_menu", label)
        submenu.addRadioStrip(name, label, name + ":" + DEFAULT_SETTINGS[name])
        for value, text in choices:
            submenu.addRadioStripItem(name, name + ":" + value, text)
        menu.addMenu(submenu)
    menu.addSeparator()
    menu.addActionItem("reset_settings", "Reset tool settings")
    template.bindMenu(menu)
    return template
