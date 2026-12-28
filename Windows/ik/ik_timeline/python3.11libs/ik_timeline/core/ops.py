"""
Editing operations on channels (pure Python).

Tangent behaviour follows the Cinema 4D manual (Keys menu):
  Ease Ease  - both tangents horizontal
  Ease In    - tangents broken, left tangent horizontal, right unchanged
  Ease Out   - tangents broken, right tangent horizontal, left unchanged
  Soft/Auto  - automatic smooth tangents, recomputed when neighbours move
  Zero Angle / Zero Length / Break / Unify / Reset Tangents
Auto tangents: the Cinema 4D presets, measured in C4D 2026 (see AUTO_PRESETS).

Copy/Paste Ease stores every tangent normalised to its segment - handle offset divided by
the segment's (duration, value change) - i.e. the segment's cubic-bezier "easing" - so it can
be pasted onto keys with any timing and any value range.
"""

import bisect
import math
import random

from . import curve
from .model import (EPS, LINEAR, MIN_GAP, MODE_AUTO, MODE_CUSTOM, MODE_HAUTO, OTHER, SPLINE, STEP, Key,
                    frame_key)

DEFAULT_SINGLE_HANDLE = 3.0  # frames, handle length of a lonely key


def _drop_near(keys, frames, gap=MIN_GAP):
    """`keys` without those that collide with (lie closer than `gap` to) any of `frames`:
    the keys arriving there overwrite them, as Houdini would merge them anyway."""
    fs = sorted(frames)
    out = []
    for k in keys:
        j = bisect.bisect_left(fs, k.frame)
        if (j < len(fs) and fs[j] - k.frame < gap) or (j > 0 and k.frame - fs[j - 1] < gap):
            continue
        out.append(k)
    return out


def indices(ch, frames):
    """Indices of keys whose frame_key is in `frames`."""
    return [i for i, k in enumerate(ch.keys) if frame_key(k.frame) in frames]


def _spans(ch, i):
    keys = ch.keys
    dt0 = keys[i].frame - keys[i - 1].frame if i > 0 else None
    dt1 = keys[i + 1].frame - keys[i].frame if i + 1 < len(keys) else None
    return dt0, dt1


def _default_lengths(ch, i):
    dt0, dt1 = _spans(ch, i)
    l0 = dt0 / 3.0 if dt0 else (dt1 / 3.0 if dt1 else DEFAULT_SINGLE_HANDLE)
    l1 = dt1 / 3.0 if dt1 else (dt0 / 3.0 if dt0 else DEFAULT_SINGLE_HANDLE)
    return l0, l1


# Cinema 4D tangent presets
#   slope   "mean"  = average of the two neighbouring segment slopes;  "chord" = (next - prev) / span
#   lengths "equal" = both handles 1/3 of the harmonic mean of the two gaps; "side" = 1/3 of each gap
#   extremes (neighbour slopes of opposite sign) and plateaus: flat, in every preset
#   Remove Overshooting: a handle never rises past its neighbour's value (|slope * len| <= |dv|)
AUTO_PRESETS = {
    "auto_clamped": ("mean", "equal", False),      # C4D "Auto Clamped"
    "no_overshoot": ("mean", "equal", True),       # C4D "Auto No Overshoot" (C4D's default for new keys)
    "auto_weighted": ("mean", "side", True),       # C4D "Auto Weighted"
    "fixed_weighted": ("chord", "side", True),     # C4D "Fixed Weighted"
}
AUTO_PRESET = "no_overshoot"


def _auto_tangent(ch, i, preset=None):
    """(slope in value per frame, left length, right length) of an automatic tangent."""
    slope_rule, length_rule, no_overshoot = AUTO_PRESETS[preset or AUTO_PRESET]
    keys = ch.keys
    k = keys[i]
    if len(keys) < 2:
        return 0.0, DEFAULT_SINGLE_HANDLE, DEFAULT_SINGLE_HANDLE
    if i == 0 or i == len(keys) - 1:
        gap = keys[1].frame - keys[0].frame if i == 0 else keys[-1].frame - keys[-2].frame
        return 0.0, gap / 3.0, gap / 3.0
    p, n = keys[i - 1], keys[i + 1]
    a, b = k.frame - p.frame, n.frame - k.frame
    if a < EPS or b < EPS:
        return 0.0, a / 3.0, b / 3.0
    # each segment runs from a key's own value to the value the next one is arrived at (they
    # differ at a Houdini value jump - in-value)
    dv0, dv1 = k.arrive() - p.value, n.arrive() - k.value
    s0, s1 = dv0 / a, dv1 / b
    if length_rule == "equal":
        l0 = l1 = 2.0 * a * b / (a + b) / 3.0
    else:
        l0, l1 = a / 3.0, b / 3.0
    if s0 * s1 <= 0.0:                      # extreme or plateau: flat
        return 0.0, l0, l1
    slope = 0.5 * (s0 + s1) if slope_rule == "mean" else (dv0 + dv1) / (a + b)
    if no_overshoot:
        limit = min(abs(dv0) / l0, abs(dv1) / l1)
        if abs(slope) > limit:
            slope = math.copysign(limit, slope)
    return slope, l0, l1


def auto_slope(ch, i):
    """C4D auto slope (value per frame) of key i - see AUTO_PRESETS."""
    return _auto_tangent(ch, i)[0]


def compute_auto(ch, i):
    k = ch.keys[i]
    s, l0, l1 = _auto_tangent(ch, i)
    k.lt, k.lv = -l0, -s * l0
    k.rt, k.rv = l1, s * l1
    k.broken = False


def update_auto(ch, only=None):
    """Recompute tangents of all MODE_AUTO keys (or of indices in `only`)."""
    for i, k in enumerate(ch.keys):
        if k.interp == OTHER:
            continue
        if (only is None and k.mode == MODE_AUTO) or (only is not None and i in only):
            compute_auto(ch, i)
    curve.clamp_handles(ch)


def finalize(ch):
    """After any edit: sort, recompute our auto tangents, keep unbroken tangents collinear.
    Houdini auto-slope keys (MODE_HAUTO) are left alone - Houdini recomputes them itself."""
    for k in ch.keys:
        f = k.frame
        if f != int(f):               # Houdini keeps key times to 1e-6 frames; match it exactly
            k.frame = round(f, 6)     # (whole frames - the common case - need no rounding)
    ch.sort()
    update_auto(ch)
    for i, k in enumerate(ch.keys):
        # an unbroken key has ONE slope (Houdini stores it tied): the other side follows the side
        # that shapes a curve - the right one like C4D's Unify, the left one where only the left
        # does (last key, a linear / step segment after the key)
        if not k.broken and k.mode != MODE_HAUTO and k.lt < -EPS and k.rt > EPS:
            if _master_side(ch, i) == "l":
                s = k.left_slope()
                if abs(k.right_slope() - s) > 1e-9 * (1.0 + abs(s)):
                    k.rv = s * k.rt
            else:
                s = k.right_slope()
                if abs(k.left_slope() - s) > 1e-9 * (1.0 + abs(s)):
                    k.lv = s * k.lt


def _master_side(ch, i):
    """"r" unless only the left handle of key i shapes a spline segment."""
    keys = ch.keys
    right = i + 1 < len(keys) and keys[i].interp == SPLINE
    left = i > 0 and keys[i - 1].interp == SPLINE
    return "l" if left and not right else "r"


# ------------------------------------------------------------------------------ interpolation / presets

def set_interp(ch, idxs, interp):
    for i in idxs:
        k = ch.keys[i]
        if k.interp == OTHER:
            k.expr = None
        k.interp = interp
    finalize(ch)


# Houdini segment functions that only shape a segment (an ease / interpolation may replace them); the
# others (cycle(), repeat(), match()...) are behaviour the user set up in Houdini and are kept
SHAPE_FUNCS = ("bezier", "cubic", "linear", "constant", "ease", "easein", "easeout", "easep", "easeinp",
               "easeoutp", "spline", "qlinear", "quintic")


def reshapeable(k):
    """The segment after key k may become a spline / another interpolation."""
    if k.interp != OTHER:
        return True
    e = (k.expr or "").strip()
    j = e.find("(")
    return not e or (j > 0 and e[:j].strip() in SHAPE_FUNCS)


def segments_of(ch, idxs):
    """Segments (by their first key) an interpolation applies to: the ones between selected keys; a key
    selected alone gets both of its sides."""
    sel = set(idxs)
    n = len(ch.keys)
    out = set()
    for i in sel:
        if i + 1 in sel:
            out.add(i)
        elif i - 1 not in sel:
            if i > 0:
                out.add(i - 1)
            if i + 1 < n:
                out.add(i)
    return sorted(out)


def _ensure_lengths(ch, i):
    k = ch.keys[i]
    l0, l1 = _default_lengths(ch, i)
    if k.lt > -EPS:
        k.lt = -l0
    if k.rt < EPS:
        k.rt = l1


def _spline_sides(ch, i, sides=("in", "out")):
    """Eases and Soft shape a key's spline tangents: the segments on those sides become splines (a
    linear or stepped segment would ignore them - one selected key eases like C4D)."""
    keys = ch.keys
    segs = []
    if "in" in sides and i > 0:
        segs.append(i - 1)
    if "out" in sides and i + 1 < len(keys):
        segs.append(i)
    for j in segs:
        if keys[j].interp != SPLINE and reshapeable(keys[j]):
            if keys[j].interp == OTHER:
                keys[j].expr = None
            keys[j].interp = SPLINE


def ease_ease(ch, idxs):
    for i in idxs:
        _spline_sides(ch, i)
        _ensure_lengths(ch, i)
        k = ch.keys[i]
        k.lv = k.rv = 0.0
        k.broken = False
        k.mode = MODE_CUSTOM
    finalize(ch)


def ease_in(ch, idxs):
    for i in idxs:
        _spline_sides(ch, i, ("in",))
        _ensure_lengths(ch, i)
        k = ch.keys[i]
        k.lv = 0.0
        k.broken = True
        k.mode = MODE_CUSTOM
    finalize(ch)


def ease_out(ch, idxs):
    for i in idxs:
        _spline_sides(ch, i, ("out",))
        _ensure_lengths(ch, i)
        k = ch.keys[i]
        k.rv = 0.0
        k.broken = True
        k.mode = MODE_CUSTOM
    finalize(ch)


def soft(ch, idxs):
    """Auto tangents that keep updating (C4D 'Soft' / auto preset)."""
    for i in idxs:
        ch.keys[i].mode = MODE_AUTO
        _spline_sides(ch, i)
    finalize(ch)


def reset_tangents(ch, idxs):
    """One-off soft tangents; the key stays custom."""
    update_auto(ch, only=set(idxs))
    for i in idxs:
        ch.keys[i].mode = MODE_CUSTOM
    finalize(ch)


def zero_angle(ch, idxs):
    for i in idxs:
        k = ch.keys[i]
        _ensure_lengths(ch, i)
        k.lv = k.rv = 0.0
        k.mode = MODE_CUSTOM
    finalize(ch)


def zero_length(ch, idxs):
    for i in idxs:
        k = ch.keys[i]
        k.lt = k.lv = k.rt = k.rv = 0.0
        k.mode = MODE_CUSTOM
    finalize(ch)


def set_broken(ch, idxs, on):
    for i in idxs:
        k = ch.keys[i]
        k.broken = bool(on)
        k.mode = MODE_CUSTOM
        if not on:
            _unify_key(ch, i)
    finalize(ch)


def _unify_key(ch, i):
    """One slope for both sides, taken from the side the user sees shaping the curve."""
    k = ch.keys[i]
    if _master_side(ch, i) == "l" and k.lt < -EPS:
        s = k.left_slope()
    else:
        s = k.right_slope() if k.rt > EPS else k.left_slope()
    k.lv = s * k.lt
    k.rv = s * k.rt


def unify(ch, idxs):
    """Right tangent mirrored onto the left one (angle), tangents un-broken."""
    for i in idxs:
        _ensure_lengths(ch, i)
        k = ch.keys[i]
        _unify_key(ch, i)
        k.broken = False
        k.mode = MODE_CUSTOM
    finalize(ch)


# ------------------------------------------------------------------------------ handle editing

def set_handle(ch, i, side, dt, dv, break_tangents=False, keep=None, _finish=True):
    """Drag a tangent handle to offset (dt, dv) [frames, value].
    keep=None: free; 'slope': only length changes; 'length': only angle changes (time extent kept).
    Unbroken tangents rotate together (same slope), each side keeps its own length."""
    k = ch.keys[i]
    dt0, dt1 = _spans(ch, i)
    if side == "r":
        raw = dv / dt if dt > EPS else 0.0        # the mouse's direction (before clamping)
        dt = max(0.0, dt)
        if dt1:
            dt = min(dt, dt1)
        if keep == "slope":
            dv = k.right_slope() * dt
        elif keep == "length":
            s = raw
            dt = k.rt
            dv = s * dt
        k.rt, k.rv = dt, dv
    else:
        raw = dv / dt if dt < -EPS else 0.0
        dt = min(0.0, dt)
        if dt0:
            dt = max(dt, -dt0)
        if keep == "slope":
            dv = k.left_slope() * dt
        elif keep == "length":
            s = raw
            dt = k.lt
            dv = s * dt
        k.lt, k.lv = dt, dv
    if break_tangents:
        k.broken = True
    if not k.broken:
        s = k.right_slope() if side == "r" else k.left_slope()
        if side == "r":
            k.lv = s * k.lt
        else:
            k.rv = s * k.rt
    k.mode = MODE_CUSTOM
    if k.interp in (LINEAR, STEP) and side == "r":
        k.interp = SPLINE
    if side == "l" and i > 0 and ch.keys[i - 1].interp in (LINEAR, STEP):
        ch.keys[i - 1].interp = SPLINE
    if _finish:                  # (follow_handle finishes once for all its keys: O(n), not O(n^2))
        update_auto(ch)


def handle_seg(keys, i, side):
    """(duration, value change) of the spline segment that key i's handle on `side` shapes, or None."""
    k = keys[i]
    if side == "r":
        if i + 1 >= len(keys) or k.interp != SPLINE:
            return None
        n = keys[i + 1]
        seg = (n.frame - k.frame, n.arrive() - k.value)
    else:
        if i == 0 or keys[i - 1].interp != SPLINE:
            return None
        p = keys[i - 1]
        seg = (k.frame - p.frame, k.arrive() - p.value)
    return seg if seg[0] > EPS else None


def handle_norm(ch, i, side):
    """Key i's handle on `side` normalised to its segment: (dt/duration, dv/value change or None
    for a flat segment, dv)."""
    seg = handle_seg(ch.keys, i, side)
    if seg is None:
        return None
    k = ch.keys[i]
    dt, dv = (k.rt, k.rv) if side == "r" else (k.lt, k.lv)
    return (dt / seg[0], dv / seg[1] if abs(seg[1]) > EPS else None, dv)


def follow_handle(ch, idxs, side, n0, n1, break_tangents=False, keep=None):
    """Multi-key tangent editing (C4D): the grabbed handle went from n0 to n1 (handle_norm form);
    give the same-side handle of keys `idxs` the same change, relative to their own segment - two
    curves with the same easing but different timing/amplitude change their easing the same way."""
    if n0 is None or n1 is None:
        return
    dx = n1[0] - n0[0]
    dy = n1[1] - n0[1] if n0[1] is not None and n1[1] is not None else None
    d_abs = n1[2] - n0[2]
    for j in idxs:
        m = handle_norm(ch, j, side)
        if m is None:
            continue
        dur, dval = handle_seg(ch.keys, j, side)
        v = (m[1] + dy) * dval if (dy is not None and m[1] is not None) else m[2] + d_abs
        set_handle(ch, j, side, (m[0] + dx) * dur, v, break_tangents=break_tangents, keep=keep, _finish=False)
    update_auto(ch)


def link_handle(ch, i, side, old, break_tangents=False, keep=None):
    """Linked handles: key i's handle on `side` went from `old` (dt, dv) to what it is now - the
    handle at the other end of the same segment takes the mirrored change, so the ease out of one
    key and the ease in of the next are shaped together (symmetric handles stay symmetric, a
    difference between them is kept). The caller finishes with update_auto."""
    keys = ch.keys
    if handle_seg(keys, i, side) is None:
        return
    k = keys[i]
    new = (k.rt, k.rv) if side == "r" else (k.lt, k.lv)
    ddt, ddv = new[0] - old[0], new[1] - old[1]
    if abs(ddt) < 1e-12 and abs(ddv) < 1e-12:
        return
    j, other = (i + 1, "l") if side == "r" else (i - 1, "r")
    n = keys[j]
    cur = (n.lt, n.lv) if other == "l" else (n.rt, n.rv)
    set_handle(ch, j, other, cur[0] - ddt, cur[1] - ddv, break_tangents=break_tangents, keep=keep, _finish=False)


# ------------------------------------------------------------------------------ copy / paste ease

def ease_of(ch, i):
    """Normalised tangents of key i: {'in': (x, y|None), 'out': (x, y|None)}."""
    keys = ch.keys
    k = keys[i]
    e = {"in": None, "out": None}
    if i + 1 < len(keys) and k.interp == SPLINE:
        n = keys[i + 1]
        dt, dv = n.frame - k.frame, n.arrive() - k.value
        if dt > EPS:
            e["out"] = (k.rt / dt, k.rv / dv if abs(dv) > EPS else None)
    elif i + 1 < len(keys):
        n = keys[i + 1]
        dt = n.frame - k.frame
        if k.interp == LINEAR and dt > EPS:
            e["out"] = (1.0 / 3.0, 1.0 / 3.0)   # a linear segment == straight bezier
    if i > 0:
        p = keys[i - 1]
        dt, dv = k.frame - p.frame, k.arrive() - p.value
        if dt > EPS:
            if p.interp == SPLINE:
                e["in"] = (k.lt / dt, k.lv / dv if abs(dv) > EPS else None)
            elif p.interp == LINEAR:
                e["in"] = (-1.0 / 3.0, -1.0 / 3.0)
    return e


def apply_ease(ch, i, ease, sides=("in", "out")):
    keys = ch.keys
    k = keys[i]
    changed = False
    if "out" in sides and ease.get("out") and i + 1 < len(keys) and reshapeable(k):
        n = keys[i + 1]
        dt, dv = n.frame - k.frame, n.arrive() - k.value
        x, y = ease["out"]
        k.rt = max(0.0, x) * dt
        k.rv = (y * dv) if y is not None else 0.0
        if k.interp == OTHER:
            k.expr = None
        k.interp = SPLINE
        changed = True
    if "in" in sides and ease.get("in") and i > 0 and reshapeable(keys[i - 1]):
        p = keys[i - 1]
        dt, dv = k.frame - p.frame, k.arrive() - p.value
        x, y = ease["in"]
        k.lt = min(0.0, x) * dt
        k.lv = (y * dv) if y is not None else 0.0
        if p.interp in (LINEAR, STEP, OTHER):
            if p.interp == OTHER:
                p.expr = None
            p.interp = SPLINE
            if p.mode == MODE_AUTO:
                compute_auto(ch, i - 1)
        changed = True
    if changed:
        k.mode = MODE_CUSTOM
        ls, rs = k.left_slope(), k.right_slope()
        both = k.lt < -EPS and k.rt > EPS
        k.broken = bool(both and abs(ls - rs) > 1e-6 * (1.0 + abs(ls) + abs(rs)))
        # neighbours in auto mode keep updating, this key does not
        for j in (i - 1, i + 1):
            if 0 <= j < len(keys) and keys[j].mode == MODE_AUTO:
                compute_auto(ch, j)
        curve.clamp_handles(ch)
    return changed


def ease_clip(targets):
    """targets: iterable of (channel, index) in paste order -> list of eases."""
    return [ease_of(ch, i) for ch, i in targets]


def paste_ease(targets, clip, sides=("in", "out")):
    """Apply clip eases to targets (cycling the clip). Returns number of changed keys."""
    if not clip:
        return 0
    n = 0
    for j, (ch, i) in enumerate(targets):
        if apply_ease(ch, i, clip[j % len(clip)], sides):
            n += 1
    return n


# ------------------------------------------------------------------------------ key editing

def insert_key(ch, frame, value=None, interp=SPLINE):
    """Insert a key. Inside a custom spline segment the curve shape is preserved (split)."""
    frame = float(frame)
    j = ch.index_at(frame, MIN_GAP * 0.999)
    if j >= 0:
        if value is not None:
            k = ch.keys[j]
            if k.in_value is not None:            # a value jump keeps its size (like Set Value)
                k.in_value += float(value) - k.value
            k.value = float(value)
        finalize(ch)
        return j
    keys = ch.keys
    cur = curve.evaluate(ch, frame)
    if value is None:
        value = cur if cur is not None else 0.0
    new = Key(frame, value, interp=interp, mode=MODE_AUTO)
    pos = 0
    while pos < len(keys) and keys[pos].frame < frame:
        pos += 1
    ref = None
    if 0 < pos < len(keys):
        k0, k1 = keys[pos - 1], keys[pos]
        new.interp = k0.interp if k0.interp in (SPLINE, LINEAR, STEP) else interp
        if MODE_HAUTO in (k0.mode, k1.mode):
            new.mode = MODE_HAUTO       # between Houdini auto keys: let Houdini compute it too
            new.hflags = (True, True)
        elif k0.interp == SPLINE and not (k0.mode == MODE_AUTO and k1.mode == MODE_AUTO):
            span = k1.frame - k0.frame
            if k0.rt - k1.lt > span * (1.0 + 1e-9):
                # handles longer than the segment together (keys made outside the panel): the
                # split halves overshoot their new segments and get clamped - remember the curve
                # to fit their lengths back to it
                ref = [(x, curve.evaluate(ch, x)) for x in (k0.frame + span * j / 48.0 for j in range(1, 48))]
            _split(k0, k1, new, frame, value)
    keys.insert(pos, new)
    finalize(ch)
    if ref:
        _refit_split(ch, pos, ref)
    return pos


def _refit_split(ch, pos, ref):
    """Handle lengths of the two segments around a new key refitted to the curve before the split."""
    keys = ch.keys
    for a in (pos - 1, pos):
        if a < 0 or a + 1 >= len(keys):
            continue
        k0, k1 = keys[a], keys[a + 1]
        if k0.interp != SPLINE:
            continue
        pts = [(x, v) for x, v in ref if v is not None and k0.frame + 1e-6 < x < k1.frame - 1e-6]
        if len(pts) < 3:
            continue
        s0, s1 = k0.right_slope(), k1.left_slope()
        la, lb = curve.fit_handle_lengths(k0, k1, s0, s1, pts, start=(k0.rt, -k1.lt))
        k0.rt, k0.rv = la, s0 * la
        k1.lt, k1.lv = -lb, -s1 * lb
    curve.clamp_handles(ch)


def _split(k0, k1, new, frame, value):
    x0, y0, x1, y1, x2, y2, x3, y3 = curve.segment_ctrl(k0, k1)
    u = curve.solve_u(x0, x1, x2, x3, frame)

    def lerp(a, b):
        return a + (b - a) * u
    p01 = (lerp(x0, x1), lerp(y0, y1))
    p12 = (lerp(x1, x2), lerp(y1, y2))
    p23 = (lerp(x2, x3), lerp(y2, y3))
    p012 = (p01[0] + (p12[0] - p01[0]) * u, p01[1] + (p12[1] - p01[1]) * u)
    p123 = (p12[0] + (p23[0] - p12[0]) * u, p12[1] + (p23[1] - p12[1]) * u)
    px = p012[0] + (p123[0] - p012[0]) * u
    py = p012[1] + (p123[1] - p012[1]) * u
    k0.rt, k0.rv = p01[0] - x0, p01[1] - y0
    k1.lt, k1.lv = p23[0] - x3, p23[1] - y3
    off = value - py
    new.lt, new.lv = p012[0] - px, p012[1] - py
    new.rt, new.rv = p123[0] - px, p123[1] - py
    new.value = py + off
    new.mode = MODE_CUSTOM
    for k in (k0, k1):
        k.mode = MODE_CUSTOM
    ls, rs = new.left_slope(), new.right_slope()
    new.broken = abs(ls - rs) > 1e-6 * (1 + abs(ls) + abs(rs))


def delete_keys(ch, idxs):
    drop = set(idxs)
    ch.keys = [k for i, k in enumerate(ch.keys) if i not in drop]
    finalize(ch)


def move_keys(ch, sel_frames, dframe, dvalue=0.0):
    """Shift selected keys by (dframe, dvalue). Unselected keys at the destination frames are
    overwritten (like C4D). Returns the new set of selected frame keys."""
    moved, others = [], []
    for k in ch.keys:
        (moved if frame_key(k.frame) in sel_frames else others).append(k)
    for k in moved:
        k.frame += dframe
        k.value += dvalue
        if k.in_value is not None:
            k.in_value += dvalue
    ch.keys = _drop_near(others, [k.frame for k in moved]) + moved
    finalize(ch)
    return {frame_key(k.frame) for k in moved}


def reverse_keys(ch, sel_frames, a, b):
    """Reverse Sequence: mirror the selected keys in time inside [a, b]. The curve is mirrored too:
    left/right tangents swap, and each segment keeps its interpolation (it now starts at the other
    end). Step segments stay steps (a mirrored step isn't representable). Returns new frame keys."""
    sel = [k for k in ch.keys if frame_key(k.frame) in sel_frames]
    if not sel:
        return set()
    others = [k for k in ch.keys if frame_key(k.frame) not in sel_frames]
    n = len(sel)
    orig = [(k.interp, k.expr) for k in sel]
    for j, k in enumerate(reversed(sel)):
        k.frame = a + b - k.frame
        k.lt, k.lv, k.rt, k.rv = -k.rt, k.rv, -k.lt, k.lv
        if k.in_value is not None:            # arrive/depart values swap sides as well
            k.value, k.in_value = k.in_value, k.value
        if k.hflags:
            k.hflags = (k.hflags[1], k.hflags[0])
        k.interp, k.expr = orig[n - 2 - j] if j < n - 1 else orig[n - 1]
    ch.keys = _drop_near(others, [k.frame for k in sel]) + sel
    for k in sel:
        f = k.frame
        k.frame = round(f, 6) if f != int(f) else f
    finalize(ch)
    return {frame_key(k.frame) for k in sel}


def place_keys(ch, new_keys):
    """Add keys, overwriting existing ones they land on (closer than MIN_GAP). Returns their frame keys."""
    ch.keys = _drop_near(ch.keys, [k.frame for k in new_keys]) + list(new_keys)
    finalize(ch)
    return {frame_key(k.frame) for k in new_keys}


def copy_keys_offset(ch, sel_frames, dframe, dvalue=0.0):
    """Ctrl+drag: duplicate selected keys shifted by (dframe, dvalue); originals stay.
    Returns the frame keys of the copies (the new selection)."""
    copies = []
    for k in ch.keys:
        if frame_key(k.frame) in sel_frames:
            n = k.copy()
            n.frame += dframe
            n.value += dvalue
            if n.in_value is not None:
                n.in_value += dvalue
            copies.append(n)
    dest = {frame_key(k.frame) for k in copies}
    if not dest or abs(dframe) < 1e-9 and abs(dvalue) < 1e-12:
        return set(sel_frames)
    ch.keys = _drop_near(ch.keys, [k.frame for k in copies]) + copies
    finalize(ch)
    return {frame_key(k.frame) for k in copies}


def scale_keys(ch, sel_frames, pivot, factor, snap=True):
    """Scale selected keys in time around pivot (tangent time lengths scale too)."""
    factor = max(0.01, float(factor))
    moved, others = [], []
    for k in ch.keys:
        (moved if frame_key(k.frame) in sel_frames else others).append(k)
    # never squeeze selected keys closer than MIN_GAP (Houdini would merge them)
    fr = sorted(k.frame for k in moved)
    gaps = [b - a for a, b in zip(fr, fr[1:]) if b - a > EPS]
    if gaps and min(gaps) * factor < MIN_GAP:
        factor = max(factor, MIN_GAP / min(gaps))
    exact = [pivot + (k.frame - pivot) * factor for k in moved]
    # whole frames for keys that were on whole frames (a key at the pivot stays exactly where it
    # is; sub-frame keys - e.g. after an FPS change - keep their exact scaled time); a key whose
    # whole frame another selected key already takes keeps its exact time instead of merging
    snapped = [whole_frame(f) if snap and abs(k.frame - round(k.frame)) < 1e-6 else None
               for k, f in zip(moved, exact)]
    use = _unclash(exact, snapped)
    for k, f in zip(moved, use):
        k.frame = f
        k.lt *= factor
        k.rt *= factor
    uniq = {}
    for k in moved:
        uniq[frame_key(k.frame)] = k
    moved = list(uniq.values())
    ch.keys = _drop_near(others, [k.frame for k in moved]) + moved
    finalize(ch)
    return {frame_key(k.frame) for k in moved}


def whole_frame(f):
    """Nearest whole frame, halves up (Python's round() sends 10.5 to 10 but 11.5 to 12)."""
    return float(math.floor(f + 0.5))


def _unclash(exact, snapped):
    """Final frames: snapped[i] where given, else exact[i] - but a snapped key that would end up
    closer than MIN_GAP to another key (Houdini would merge them) keeps its exact frame."""
    tgt = list(snapped)
    while True:
        final = [t if t is not None else e for e, t in zip(exact, tgt)]
        order = sorted(range(len(final)), key=final.__getitem__)
        clash = set()
        for a, b in zip(order, order[1:]):
            if final[b] - final[a] < MIN_GAP:
                clash.update(i for i in (a, b) if tgt[i] is not None)
        if not clash:
            return final
        for i in clash:
            tgt[i] = None


def keys_to_whole_frames(ch, only=None):
    """Keys onto their nearest whole frame - those `only(frame)` accepts (all when None). A key
    that would land on a frame another key keeps or takes stays where it is (nothing merges).
    Returns how many keys moved."""
    keys = ch.keys
    tgt = []
    for k in keys:
        w = whole_frame(k.frame)
        tgt.append(w if abs(k.frame - w) > 1e-9 and (only is None or only(k.frame)) else None)
    final = _unclash([k.frame for k in keys], tgt)
    tgt = [t if t is not None and f == t else None for f, t in zip(final, tgt)]
    n = 0
    for k, t in zip(keys, tgt):
        if t is not None:
            k.frame = t
            n += 1
    if n:
        finalize(ch)
    return n


def quantize(ch, idxs):
    """Selected keys to whole frames (two landing on one frame: the later one wins, like a move).
    Returns their new frame keys (the selection follows them)."""
    picked = set(idxs)
    quant, others = [], []
    for i, k in enumerate(ch.keys):
        if i in picked:
            k.frame = whole_frame(k.frame)
            quant.append(k)
        else:
            others.append(k)
    uniq = {}
    for k in quant:
        uniq[frame_key(k.frame)] = k
    ch.keys = _drop_near(others, [k.frame for k in uniq.values()]) + list(uniq.values())
    finalize(ch)
    return set(uniq)


def set_values(ch, idxs, value=None, frame=None):
    edited = [ch.keys[i] for i in idxs]
    for k in edited:
        if value is not None:
            if k.in_value is not None:
                k.in_value += float(value) - k.value
            k.value = float(value)
        if frame is not None:
            k.frame = float(frame)
    if frame is not None:
        uniq = {}
        for k in edited:                       # edited keys overwrite the ones they land on
            uniq[frame_key(k.frame)] = k
        untouched = [k for k in ch.keys if all(k is not e for e in edited)]
        ch.keys = _drop_near(untouched, [k.frame for k in uniq.values()]) + list(uniq.values())
    finalize(ch)


# ------------------------------------------------------------------------------ stagger

def stagger_targets(starts, mode, step=0.0, lo=0.0, hi=0.0, rng=None):
    """Stagger: the new start frame of each unit (a track's selected keys, or an object's), given in
    display order top to bottom. Starts are measured from the earliest unit:
      "down"   - the top unit first, each next one `step` frames after the previous one;
      "up"     - the same from the bottom up;
      "random" - each unit somewhere in [lo, hi] frames after the earliest start (whole frames).
    Pressing it again re-spaces (the offsets never add up)."""
    if not starts:
        return []
    anchor = min(starts)
    n = len(starts)
    if mode == "down":
        return [anchor + i * step for i in range(n)]
    if mode == "up":
        return [anchor + (n - 1 - i) * step for i in range(n)]
    lo, hi = sorted((max(0, int(round(lo))), max(0, int(round(hi)))))
    rng = rng or random.Random()
    return [anchor + rng.randint(lo, hi) for _ in range(n)]
