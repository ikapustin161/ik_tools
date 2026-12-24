"""
Houdini adapter: native keyframes <-> model, undo, callbacks, ranges, bookmarks.

Houdini stores a bezier tangent as slope (value per SECOND) and accel (handle length measured
in (seconds, value) space).  Verified in Houdini 21.0: bezier() is exactly the 2D cubic
bezier with control points  key + (dt, slope*dt),  dt = accel / sqrt(1 + slope^2).
"""

import bisect
import contextlib
import json
import math

import hou

from .core import curve as _curve
from .core import loops as _loops
from .core.model import (EPS, LINEAR, MODE_AUTO, MODE_CUSTOM, MODE_HAUTO, OTHER, SPLINE, STEP, Channel, Key,
                         frame_key, sample_key)

AUTO_KEY = "ik_timeline_auto"   # node user data: {"parm": [times (s) of keys with auto tangents], "_unit": "sec"}
AUTO_UNIT = "_unit"             # (without it: frames - written before 0.2.2)

EXTRAP_TO_STR = {}
STR_TO_EXTRAP = {}
for _n, _s in (("Default", "hold"), ("Hold", "hold"), ("Cycle", "cycle"), ("CycleOffset", "cycleoffset"),
               ("Oscillate", "oscillate"), ("Extend", "extend"), ("Slope", "slope")):
    _v = getattr(hou.parmExtrapolate, _n, None)
    if _v is not None:
        EXTRAP_TO_STR[_v] = _s
        if _s not in STR_TO_EXTRAP or _n != "Default":
            STR_TO_EXTRAP[_s] = _v

AXIS_COLORS = ["#d4524b", "#70e285", "#4786de", "#e3c74f"]
OTHER_COLORS = ["#e3a14f", "#c989e6", "#4fd0d6", "#e3d34f", "#e37f9d", "#9ad65a"]
SEGMENT_FUNCS = {"bezier": SPLINE, "cubic": SPLINE, "linear": LINEAR, "constant": STEP}
KNOWN_SEGMENT_FUNCS = ("bezier", "cubic", "linear", "constant", "ease", "easein", "easeout", "easep",
                       "easeinp", "easeoutp", "spline", "qlinear", "quintic", "vmatch", "vmatchin",
                       "vmatchout", "match", "matchin", "matchout", "repeat", "repeatt", "cycle", "cyclet",
                       "cycleoffset", "cycleoffsett")


# evalAtFrame() returns the key's own value within ~4e-5 s of a key (Houdini's time tolerance),
# so measurements and samples keep this far (in seconds) away from keys.
SNAP_SEC = 1e-4
# A handle of length 0 must be written as a tiny accel: Houdini evaluates accel 0 correctly but
# reports it as "tied" to the other side, so a zero-length handle would read back mirrored.
ACCEL_ZERO = 1e-6


def snap_margin(f=None):
    """Distance in frames to stay away from keys when sampling Houdini."""
    return SNAP_SEC * (f or fps())


def fps():
    return hou.fps()


def _g(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _func_name(expr):
    e = (expr or "").strip()
    i = e.find("(")
    return e[:i].strip() if i > 0 and e.endswith(")") else None


# ------------------------------------------------------------------------------ reading

def channel_color(parm):
    tup = parm.tuple()
    if len(tup) > 1:
        idx = list(tup).index(parm) if parm in tup else 0
        return AXIS_COLORS[idx % 4]
    return OTHER_COLORS[sum(ord(c) for c in parm.name()) % len(OTHER_COLORS)]


def channel_label(parm):
    tup = parm.tuple()
    lab = _g(lambda: parm.parmTemplate().label(), "") or tup.name()
    if len(tup) > 1:
        name = parm.name()
        comp = name[len(tup.name()):] if name.startswith(tup.name()) and len(name) > len(tup.name()) else ""
        comp = comp.upper() if comp else str(list(tup).index(parm) + 1)
        return "%s . %s" % (lab, comp)
    return lab


def is_real_key(kf):
    """A keyframe of animation: no expression, or a segment function (bezier(), linear()...) or one
    of our loop expressions. Not the single 'keyframe' Houdini keeps to hold a PARAMETER EXPRESSION
    (ch("../x"), $F, if(...)...) - assets and wrangles are full of those, they are not animation."""
    if not isinstance(kf, hou.Keyframe):
        return False
    if not _g(kf.isExpressionSet, False):
        return True
    e = _g(kf.expression, "") or ""
    return _func_name(e) in KNOWN_SEGMENT_FUNCS or _loops.parse(e) is not None


def is_ik_signal_stash(parm):
    """The original keys of a parameter driven by IK Signal: the signal node keeps them (Output >
    Original Animation, parm tuple `orig`) to give them back on Remove Signal. Not animation to
    edit here; the driven parameter itself has only its chop() expression and is not listed either."""
    try:
        return parm.tuple().name() == "orig" and bool(parm.node().userData("ik_signal"))
    except Exception:
        return False


def has_keyframes(parm, kfs=None):
    """The parameter carries keyframed animation (see is_real_key); IK Signal's stash of original
    keys does not count."""
    try:
        kfs = parm.keyframes() if kfs is None else kfs
    except Exception:
        return False
    return any(is_real_key(k) for k in kfs) and not is_ik_signal_stash(parm)


def is_animated(parm):
    return has_keyframes(parm)


def _scene_nodes(root="/"):
    """(root node, root + every node below it outside locked assets), or (None, [])."""
    r = hou.node(root)
    if r is None:
        return None, []
    return r, [r] + list(r.allSubChildren(recurse_in_locked_nodes=False))


def _channel_names(r, nodes):
    """{node path: {parm names}} of the nodes that have channels at all - keys or a parameter
    expression - from hscript `chls`, one call per level of the node tree (`chls /*/*/*` lists the
    channels of the nodes two levels below /). A scene walk asking every parameter for its keys
    costs ~12 ms per 45k parameters; this, ~1.5 ms. None if hscript can't tell (then walk)."""
    out = {}
    try:
        base = r.path().rstrip("/")
        top = base.count("/")
        keep = {n.path() for n in nodes}
        depth = max(n.path().count("/") for n in nodes) - top
        for d in range(0 if base else 1, depth + 1):
            text, err = hou.hscript("chls " + base + "/*" * d + "/*")
            if err.strip():
                return None
            for line in text.split("\n"):
                node_path, _, name = line.strip().rpartition("/")
                if name and node_path in keep:
                    out.setdefault(node_path, set()).add(name)
    except Exception:
        return None
    return out


def _parms_with_channels(n, names):
    """The node's parameters that have a channel (names: from _channel_names; None = all of them).
    By name: listing all parms of a big node (an OBJ geo has ~400) costs more than the check."""
    try:
        if names is None:
            return n.parms()
        return [p for p in (n.parm(x) for x in sorted(names)) if p is not None]
    except Exception:
        return []


def animated_parms(root="/"):
    """Every parameter with keyframes in the scene (not inside locked assets)."""
    r, nodes = _scene_nodes(root)
    if r is None:
        return []
    chans = _channel_names(r, nodes)
    out = []
    for n in nodes:
        names = chans.get(n.path()) if chans is not None else None
        if chans is not None and not names:
            continue
        out.extend(p for p in _parms_with_channels(n, names) if has_keyframes(p))
    return out


def keys_to_whole_frames(parms, old_fps=None, writer=None):
    """Keys onto whole frames: after an FPS change (old_fps) the keys that sat on whole frames at
    the old FPS - Houdini keeps key times in seconds, so they now sit between frames - or, with
    old_fps None, every key. Keys that would land on a frame already taken keep their time.
    Returns (channels changed, keys moved). The caller opens the undo group."""
    from .core import ops as _ops
    f = fps()

    def was_whole(frame):
        old = (frame - 1.0) * old_fps / f + 1.0
        return abs(old - math.floor(old + 0.5)) < 1e-4

    chans, moved = [], 0
    for parm in parms:
        try:
            kfs = parm.keyframes()
            if not kfs or not is_numeric(parm) or \
                    all(abs(k.frame() - math.floor(k.frame() + 0.5)) < 1e-6 for k in kfs):
                continue
            ch = read_channel(parm, auto_frames_for(parm.node(), parm.name()), kfs)
        except Exception:
            continue
        if not ch.editable:
            continue
        n = _ops.keys_to_whole_frames(ch, None if old_fps is None else was_whole)
        if n:
            chans.append(ch)
            moved += n
    if chans:
        (writer or Writer()).write(chans)
    return len(chans), moved


def update_loops(parms, writer=None):
    """Loops stored as sentinel + expression whose sentinels no longer sit where they belong (the
    scene range or FPS changed, loops written before 0.2.3 with their far sentinel...) are rewritten.
    Returns how many channels changed. The caller decides about undo."""
    stale = []
    for parm in parms:
        try:
            kfs = parm.keyframes()
            if len(kfs) < 2 or not any(_loops.parse(_kf_expr(k)) for k in kfs):
                continue
            ch = read_channel(parm, auto_frames_for(parm.node(), parm.name()), kfs)
        except Exception:
            continue
        if ch.editable and getattr(ch, "loop_stale", False):
            stale.append(ch)
    if stale:
        (writer or Writer()).write(stale)
    return len(stale)


ORDER_KEY = "ik_timeline_order"   # user data on "/": the order of the nodes in the panel (paths)


def get_node_order():
    raw = _g(lambda: hou.node("/").userData(ORDER_KEY))
    try:
        return [p for p in json.loads(raw) if isinstance(p, str)] if raw else []
    except Exception:
        return []


def set_node_order(paths):
    """Saved with the scene (a user-data string on the root node)."""
    with contextlib.suppress(Exception):
        hou.node("/").setUserData(ORDER_KEY, json.dumps(list(paths)))


GROUPS_KEY = "ik_timeline_groups"   # user data on "/": the panel's object groups (id, name, member paths)


def get_groups():
    raw = _g(lambda: hou.node("/").userData(GROUPS_KEY))
    out = []
    try:
        for g in (json.loads(raw) if raw else []):
            if isinstance(g, dict) and isinstance(g.get("id"), str):
                out.append({"id": g["id"], "name": str(g.get("name") or "Group"),
                            "members": [p for p in g.get("members") or [] if isinstance(p, str)]})
    except Exception:
        return []
    return out


def set_groups(groups):
    """Saved with the scene (a user-data string on the root node)."""
    with contextlib.suppress(Exception):
        hou.node("/").setUserData(GROUPS_KEY, json.dumps([{"id": g["id"], "name": g["name"],
                                                            "members": list(g["members"])} for g in groups]))


def layout_raw():
    """The stored node order and object groups as saved (to notice an undo / redo changing them)."""
    r = _g(lambda: hou.node("/"))
    return (_g(lambda: r.userData(ORDER_KEY)), _g(lambda: r.userData(GROUPS_KEY)))


def show_node(path):
    """Go to Object: the node becomes the selected, current node; a Network Editor shows its network
    with the node framed (a floating one if the desktop has none)."""
    node = hou.node(path)
    if node is None:
        return False
    node.setCurrent(True, clear_all_selected=True)
    ne = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
    if ne is None:
        ne = hou.ui.curDesktop().createFloatingPaneTab(hou.paneTabType.NetworkEditor)
    parent = node.parent()
    if parent is not None:
        ne.setPwd(parent)
    ne.setCurrentNode(node)
    ne.setIsCurrentTab()
    with contextlib.suppress(Exception):
        ne.homeToSelection()
    return True


def show_parm(path, parm_name):
    """The parameters of the node scrolled to `parm_name`: in a Parameter Editor pane (not pinned),
    or - desktops without one - in the Network Editor's own parameter window."""
    node = hou.node(path)
    parm = node.parm(parm_name) if node is not None else None
    if parm is None:
        return False
    pos = getattr(hou.scrollPosition, "Center", None) or getattr(hou.scrollPosition, "Top", None)
    pe = hou.ui.paneTabOfType(hou.paneTabType.Parm)
    if pe is not None and not _g(pe.isPin, False):
        with contextlib.suppress(Exception):
            pe.scrollTo(parm.tuple(), pos)
            return True
    ne = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
    if ne is not None and hasattr(ne, "parmScrollTo"):
        with contextlib.suppress(Exception):
            ne.parmScrollTo(parm.tuple(), pos)
            return True
    return False


def locked_asset(node):
    """A node inside a locked digital asset (not marked editable there): its keys can't be changed."""
    return bool(_g(lambda: node.isInsideLockedHDA(), False)) and not _g(lambda: node.isEditableInsideLockedHDA(),
                                                                         False)


def read_channel(parm, auto_frames=None, kfs=None):
    """hou.Parm -> Channel (keys with handles in frames / value units). `kfs`: parm.keyframes()
    if the caller already has them."""
    f = fps()
    node = parm.node()
    tup = parm.tuple()
    ch = Channel(cid=parm.path(), label=channel_label(parm), color=channel_color(parm),
                 node_path=node.path(), parm_name=parm.name(), tuple_name=tup.name(),
                 comp_index=list(tup).index(parm) if parm in tup else 0)
    kfs = parm.keyframes() if kfs is None else kfs
    auto_frames = auto_frames or set()
    editable = True
    for kf in kfs:
        if not isinstance(kf, hou.Keyframe):  # string keyframes etc.
            editable = False
            break
    ch.editable = editable and bool(kfs) and not _g(parm.isLocked, False) and not locked_asset(node)
    # Houdini's extrapolation as it is now: written back only when it has to change
    ch.native_extrap = (EXTRAP_TO_STR.get(_g(lambda: parm.keyframeExtrapolation(True)), "hold"),
                        EXTRAP_TO_STR.get(_g(lambda: parm.keyframeExtrapolation(False)), "hold"))
    ch.extrap_before, ch.extrap_after = ch.native_extrap
    # loops stored as sentinel key + expression (see core/loops.py): hide the sentinels. Keys may
    # also have been changed outside the panel (Houdini's editor, Set Key...): a sentinel is the key
    # at the time its loop expression names (loops written before 0.2.3: by its distance), loop
    # expressions left on keys that don't own the loop any more are noted, and
    # ch.loop_stale tells the controller to bring the loop up to date.
    ch.loop_written = {}
    ch.loop_bounds = (None, None)
    ch.cycles_before = ch.cycles_after = 0
    after_expr = None
    last_interp = SPLINE
    leftovers = {}          # index in the real keys -> loop expression it still carries
    if editable and len(kfs) >= 2:
        kfs = list(kfs)
        exprs = [_kf_expr(k) for k in kfs]
        full = [_loops.parse_loop(e) for e in exprs]
        modes = [m for m, _, _ in full]
        if any(modes):
            far = 0.5 * _loops.LOOP_SPAN_SEC * f           # sentinels written before 0.2.3

            def names_frame(se, kf):                        # the expression's sentinel time is this key
                return se is not None and abs(se * f + 1.0 - kf.frame()) < 1e-3
            m0, se0, n0 = full[0]
            if m0 and (names_frame(se0, kfs[0]) or (se0 is None and kfs[1].frame() - kfs[0].frame() > far)):
                ch.extrap_before = m0
                ch.cycles_before = n0
                ch.loop_written["before"] = (kfs[0].frame(), exprs[0], _g(kfs[0].value, 0.0))
                kfs, exprs, full, modes = kfs[1:], exprs[1:], full[1:], modes[1:]
            owners = [i for i, m in enumerate(modes[:-1]) if m]
            se_after = full[owners[-1]][1] if owners else None
            if len(kfs) >= 2 and owners and (names_frame(se_after, kfs[-1]) or (
                    se_after is None and kfs[-1].frame() - kfs[-2].frame() > far)):
                ch.loop_written["after"] = (kfs[-1].frame(), exprs[-1], _g(kfs[-1].value, 0.0))
                # the sentinel's own (unused) segment function keeps the last key's interpolation
                last_interp = SEGMENT_FUNCS.get(_func_name(exprs[-1]), SPLINE)
                kfs, exprs, full, modes = kfs[:-1], exprs[:-1], full[:-1], modes[:-1]
            ch.loop_bounds = (ch.loop_written["before"][0] if "before" in ch.loop_written else None,
                              ch.loop_written["after"][0] if "after" in ch.loop_written else None)
            owner = [i for i, m in enumerate(modes) if m]
            if owner:
                ch.extrap_after = modes[owner[-1]]
                ch.cycles_after = full[owner[-1]][2]
                if owner[-1] == len(kfs) - 1:
                    after_expr = exprs[-1]
                for i in owner:
                    if i != len(kfs) - 1:
                        leftovers[i] = exprs[i]
    if len(kfs) < 2:          # a parked ping-pong (see core/loops.native_mode)
        ch.extrap_before, ch.extrap_after = ("pingpong" if m == "oscillate" else m
                                             for m in (ch.extrap_before, ch.extrap_after))
    keys = []
    computed = set()      # ids of keys whose tangents Houdini computes itself (auto slope / unset data)
    last = len(kfs) - 1
    for idx, kf in enumerate(kfs):
        frame = kf.frame()
        if not isinstance(kf, hou.Keyframe):
            keys.append(Key(frame, 0.0, interp=STEP, lt=0, rt=0, mode=MODE_CUSTOM))
            continue
        value = _g(kf.value, 0.0)
        expr = _kf_expr(kf) if not ((idx == last and after_expr) or idx in leftovers) else ""
        fname = _func_name(expr)
        interp = SEGMENT_FUNCS.get(fname, OTHER) if fname else SPLINE
        if idx == last and after_expr:
            interp = last_interp
        if expr and fname not in KNOWN_SEGMENT_FUNCS:
            ch.editable = False          # a real expression ($F, ch(), sin()...), not a segment function
            interp = OTHER
        # out tangent
        s_out = _g(kf.slope, 0.0) if _g(kf.isSlopeSet, False) else 0.0
        a_out = _g(kf.accel, 0.0) if _g(kf.isAccelSet, False) else 0.0
        s_in = _g(kf.inSlope, s_out) if not _g(kf.isSlopeTied, True) else s_out
        a_in = _g(kf.inAccel, a_out) if not _g(kf.isAccelTied, True) else a_out
        rt, rv = _handle(s_out, a_out, f, 1.0)
        lt, lv = _handle(s_in, a_in, f, -1.0)
        hflags = (bool(_g(kf.isSlopeAuto, False)), bool(_g(kf.isInSlopeAuto, False)))
        hauto = hflags[0] or hflags[1]
        if hauto:   # Houdini computes this slope itself; slope() holds a stale value -> measure it
            rt, rv = _handle(_measured_slope(parm, frame, f, 1, _span(kfs, idx, 1)), a_out, f, 1.0)
            lt, lv = _handle(_measured_slope(parm, frame, f, -1, _span(kfs, idx, -1)), a_in, f, -1.0)
        broken = not _g(kf.isSlopeTied, True) and not hauto
        if broken and idx == 0 and abs(s_in - s_out) <= 1e-9 * (1.0 + abs(s_in) + abs(s_out)):
            broken = False   # Houdini unties the first key's (unused) in-tangent by itself
        if interp in (LINEAR, STEP):   # the out tangent is unused - keep it aligned with the in tangent
            broken = False
            rt, rv = (-lt, -lv) if lt < -EPS else (rt, 0.0)
        k = Key(frame, value, interp=interp, lt=lt, lv=lv, rt=rt, rv=rv, broken=broken,
                mode=MODE_HAUTO if hauto else (MODE_AUTO if frame_key(frame) in auto_frames else MODE_CUSTOM),
                hflags=hflags if hauto else None)
        if not _g(kf.isValueTied, True):
            k.in_value = _g(kf.inValue, None)
        if interp == OTHER:
            k.expr = expr
        if fname == "cubic":          # cubic(): hermite with slopes == bezier with 1/3 handles
            k.expr = None
        if hauto or not (_g(kf.isSlopeSet, False) and _g(kf.isAccelSet, False)):
            computed.add(id(k))
        keys.append(k)
    ch.keys = keys
    ch.sort()
    # cubic() uses slopes only; turn into 1/3 handles for display (written back as bezier only if edited)
    for i, kf in enumerate(kfs):
        if isinstance(kf, hou.Keyframe) and _func_name(_g(kf.expression, "")) == "cubic" and i + 1 < len(keys):
            k0, k1 = keys[i], keys[i + 1]
            span = k1.frame - k0.frame
            k0.rt, k0.rv = span / 3.0, (_g(kf.slope, 0.0) / f) * span / 3.0
            nxt = kfs[i + 1]
            s_in = (_g(nxt.inSlope, 0.0) if not _g(nxt.isSlopeTied, True) else _g(nxt.slope, 0.0)) / f
            k1.lt, k1.lv = -span / 3.0, -s_in * span / 3.0
    _reconcile(parm, ch, f, computed)
    # segment functions we don't model (ease(), spline()...) are drawn from Houdini samples
    for i, k in enumerate(keys[:-1]):
        if k.interp == OTHER:
            ch.samples[sample_key(k, keys[i + 1])] = _sample_segment(parm, k, keys[i + 1])
    ch.written = signatures(ch, after_expr=after_expr)   # what Houdini holds now: the Writer sends differences
    fks = [frame_key(k.frame) for k in ch.keys]
    for i, e in leftovers.items():
        ch.written[fks[i]] += (e,)       # differs from anything we'd write: the next write fixes the key
    ch.loop_stale = False
    if editable and ch.keys and (leftovers or after_expr or ch.loop_written):
        exprs = _loop_exprs(ch, parm.name(), f)
        ch.loop_stale = bool(leftovers) or exprs.get("after") != after_expr or \
            not _same_sentinels(ch.loop_written, _sentinel_plan(ch, f, exprs), values=False)
    return ch


def _kf_expr(kf):
    if not isinstance(kf, hou.Keyframe):
        return ""
    return (_g(kf.expression, "") or "") if _g(kf.isExpressionSet, False) else ""


def _sample_segment(parm, k0, k1, max_extra=1500):
    """Houdini's own values along a segment, as a polyline that stays within ~1e-4 of the value
    range: cosine-spaced base samples (denser near the keys, where Houdini's auto-slope curves
    bend most), then adaptive midpoint refinement wherever a chord is off by more than that.
    Samples stay outside Houdini's key snapping window (evalAtFrame returns the key value
    there, which would draw a step at the key)."""
    span = k1.frame - k0.frame
    m = 2.0 * snap_margin()
    if span <= 2.0 * m:
        return []

    def ev(x):
        return _g(lambda: parm.evalAtFrame(x), k0.value)

    a, b = k0.frame + m, k1.frame - m
    n = max(16, min(200, int(span * 4)))
    base = [(x, ev(x)) for x in (a + (b - a) * (0.5 - 0.5 * math.cos(math.pi * j / float(n)))
                                  for j in range(n + 1))]
    vals = [v for _, v in base] + [k0.value, k1.arrive()]
    tol = 1e-4 * max(1.0, max(vals) - min(vals))
    budget = [max_extra]
    out = [base[0]]

    def refine(p, q, depth):
        xm = 0.5 * (p[0] + q[0])
        if depth >= 12 or budget[0] <= 0 or q[0] - p[0] < 1e-4:
            return
        vm = ev(xm)
        if abs(vm - 0.5 * (p[1] + q[1])) <= tol:
            return
        budget[0] -= 1
        refine(p, (xm, vm), depth + 1)
        out.append((xm, vm))
        refine((xm, vm), q, depth + 1)

    for p, q in zip(base, base[1:]):
        refine(p, q, 0)
        out.append(q)
    return out


def refresh_display(ch):
    """After a live write: pull Houdini's own result for segments Houdini computes itself
    (auto-slope keys, unmodelled segment functions) so the drag preview stays exact."""
    if not ch.samples and not any(k.mode == MODE_HAUTO or k.interp == OTHER for k in ch.keys):
        return False
    parm = hou.parm(ch.cid)
    if parm is None:
        return False
    fresh = read_channel(parm)
    by_frame = {frame_key(k.frame): k for k in fresh.keys}
    for k in ch.keys:
        if k.mode == MODE_HAUTO:
            src = by_frame.get(frame_key(k.frame))
            if src is not None:
                k.lt, k.lv, k.rt, k.rv = src.lt, src.lv, src.rt, src.rv
    ch.samples = fresh.samples
    return True


def _reconcile(parm, ch, f, computed=None):
    """Guarantee that what we draw is what Houdini evaluates: check every spline segment
    against evalAtFrame and, where Houdini's own rules differ (auto slopes, unset tangents...),
    fit the handle lengths to Houdini's actual curve.
    Only tangents Houdini computes itself (keys in `computed`) are refitted: a tangent stored
    explicitly is the truth even where Houdini's evaluation deviates from the ideal bezier (its
    numeric x(t) inversion is ~1e-4 off on near-vertical/degenerate handles) - such a segment is
    drawn from Houdini samples instead, so editing never rewrites stored handles.
    The tolerance is relative, so float noise doesn't trigger any of this."""
    keys = ch.keys
    computed = computed if computed is not None else {id(k) for k in keys if k.mode == MODE_HAUTO}
    refit = set()
    for i in range(len(keys) - 1):
        k0, k1 = keys[i], keys[i + 1]
        if k0.interp != SPLINE:
            continue
        span = k1.frame - k0.frame
        if span <= 4.0 * snap_margin(f):
            continue
        free = (id(k0) in computed, id(k1) in computed)
        overlap = k0.rt - k1.lt > span * (1.0 + 1e-9)
        if not (free[0] or free[1] or overlap):
            # both tangents stored explicitly: Houdini's bezier() is exactly our segment (verified to
            # 1e-12, fuzzed); probing every segment costs 3 evalAtFrame calls per key on every read.
            # Handles longer than the segment together (x(t) runs backwards - keys made outside the
            # panel can have them) are the exception: Houdini's curve is then not that bezier.
            continue
        tol = 1e-4 * (1.0 + abs(k0.value) + abs(k1.arrive()))
        probe = [k0.frame + span * t for t in (0.21, 0.5, 0.79)]
        try:
            if max(abs(parm.evalAtFrame(x) - _curve.eval_segment(k0, k1, x)) for x in probe) <= tol:
                continue
            s0 = _measured_slope(parm, k0.frame, f, 1, span) / f if free[0] else None
            s1 = _measured_slope(parm, k1.frame, f, -1, span) / f if free[1] else None
            samples = [(k0.frame + span * j / 16.0, parm.evalAtFrame(k0.frame + span * j / 16.0))
                       for j in range(1, 16)]
        except Exception:
            continue

        def err(a, b, lv0, lv1):
            c0, c1 = k0.copy(), k1.copy()
            c0.rt, c0.rv, c1.lt, c1.lv = a, lv0, -b, lv1
            return max(abs(_curve.eval_segment(c0, c1, x) - v) for x, v in samples)

        old = (k0.rt, k0.rv, -k1.lt, k1.lv)
        e_old = err(*old)
        new, e_new = old, e_old
        if free[0] or free[1]:
            fs0 = s0 if free[0] else (k0.rv / k0.rt if k0.rt > EPS else 0.0)
            fs1 = s1 if free[1] else (k1.lv / k1.lt if k1.lt < -EPS else 0.0)
            # the fit can have several near-equal minima (Houdini's curve is often not exactly a
            # bezier with these slopes, e.g. an unset in-tangent): try a few starts and keep the
            # clearly best one, in a fixed order - so the handles shown don't flip between
            # solutions while a key is dragged a little
            tiny = 1e-3 * span
            starts = [(k0.rt, -k1.lt), (span / 3.0, span / 3.0)]
            if free[1]:
                starts.append((k0.rt if not free[0] else span / 3.0, tiny))
            if free[0]:
                starts.append((tiny, -k1.lt if not free[1] else span / 3.0))
            best = None
            for st in starts:
                a, b = _curve.fit_handle_lengths(k0, k1, fs0, fs1, samples, start=st, free=free)
                cand = ((a, fs0 * a) if free[0] else old[:2]) + ((b, -fs1 * b) if free[1] else old[2:])
                e = err(*cand)
                if best is None or e < best[0] * (1.0 - 1e-3) - 1e-12:
                    best = (e, cand)
            e_new, new = best
        if e_new < e_old:            # never replace handles by a worse fit
            k0.rt, k0.rv = new[0], new[1]
            k1.lt, k1.lv = -new[2], new[3]
            refit.update(j for j, fr in ((i, free[0]), (i + 1, free[1])) if fr)
        # Houdini's result is not a bezier with these slopes (e.g. its auto-slope rules):
        # draw it from samples so the screen always matches the viewport
        if min(e_old, e_new) > tol:
            ch.samples[sample_key(k0, k1)] = _sample_segment(parm, k0, k1)
    for i in refit:
        k = keys[i]
        if k.lt < -EPS and k.rt > EPS:
            ls, rs = k.left_slope(), k.right_slope()
            k.broken = abs(ls - rs) > 1e-6 * (1.0 + abs(ls) + abs(rs))


def _span(kfs, idx, side):
    """Frame distance from keyframe idx to its neighbour on one side (None at the ends)."""
    i = idx + (1 if side > 0 else -1)
    if 0 <= i < len(kfs):
        with contextlib.suppress(Exception):
            return abs(kfs[i].frame() - kfs[idx].frame())
    return None


def _measured_slope(parm, frame, f, side, span=None):
    """Effective slope (value per SECOND) on one side of a key, measured on the evaluated curve.
    evalAtFrame snaps to the key value close to a key, so the curve is sampled at 1-3 steps
    beyond that window and the derivative extrapolated back to the key (quadratic, one-sided);
    the key value itself is not used, so a value discontinuity (in-value) doesn't disturb it."""
    h = 1.5 * snap_margin(f)
    if span:
        h = max(min(h, span / 8.0), 1.05 * snap_margin(f))
    s = 1.0 if side > 0 else -1.0
    try:
        g1, g2, g3 = (parm.evalAtFrame(frame + s * j * h) for j in (1, 2, 3))
    except Exception:
        return 0.0
    return s * (-2.5 * g1 + 4.0 * g2 - 1.5 * g3) / h * f


def _handle(slope, accel, f, sign):
    """Houdini (slope/sec, accel) -> handle offset in (frames, value)."""
    if accel <= 2.0 * ACCEL_ZERO:
        return 0.0, 0.0
    dt_sec = accel / math.sqrt(1.0 + slope * slope)
    return sign * dt_sec * f, sign * slope * dt_sec


def _slope_accel(dt_frames, dv, f):
    """Handle offset (frames, value) -> Houdini (slope/sec, accel)."""
    dt_sec = abs(dt_frames) / f
    if dt_sec <= EPS:
        return None, 0.0
    slope = (dv if dt_frames > 0 else -dv) / dt_sec
    return slope, math.hypot(dt_sec, dv)


def is_numeric(parm):
    try:
        return parm.parmTemplate().type() in (hou.parmTemplateType.Float, hou.parmTemplateType.Int,
                                              hou.parmTemplateType.Toggle, hou.parmTemplateType.Menu)
    except Exception:
        return False


def empty_channel(cid):
    """A Channel for a parameter the panel doesn't show (target of a paste): its keys if it is
    animated already (a node selected in Houdini but not shown), else an empty one."""
    parm = hou.parm(cid)
    if parm is None or not is_numeric(parm):
        return None
    if is_animated(parm):
        return read_channel(parm, auto_frames_for(parm.node(), parm.name()))
    tup = parm.tuple()
    ch = Channel(cid=parm.path(), label=channel_label(parm), color=channel_color(parm), node_path=parm.node().path(),
                 parm_name=parm.name(), tuple_name=tup.name(), comp_index=list(tup).index(parm) if parm in tup else 0)
    ch.written = {}
    ch.loop_written = {}
    ch.native_extrap = (EXTRAP_TO_STR.get(_g(lambda: parm.keyframeExtrapolation(True)), "hold"),
                        EXTRAP_TO_STR.get(_g(lambda: parm.keyframeExtrapolation(False)), "hold"))
    ch.extrap_before, ch.extrap_after = ch.native_extrap
    return ch


def _auto_map(node):
    """{parm name: {frame keys of keys with C4D auto tangents}} from the node's user data. Stored
    in seconds (keys live in seconds in Houdini, so the flags survive an FPS change); data written
    by versions before 0.2.2 holds frames."""
    raw = _g(lambda: node.userData(AUTO_KEY))
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        f = fps()
        if data.get(AUTO_UNIT) == "sec":
            return {p: {frame_key(t * f + 1.0) for t in ts} for p, ts in data.items() if p != AUTO_UNIT}
        return {p: {frame_key(x) for x in v} for p, v in data.items()}
    except Exception:
        return {}


def auto_frames_for(node, parm_name):
    return _auto_map(node).get(parm_name, set())


def collect(nodes, only_animated=True):
    """[(node, [(parm_tuple, [Channel...]) ...]) ...] for the given nodes."""
    out = []
    for node in nodes:
        try:
            parms = node.parms()
        except Exception:
            continue
        auto_map = _auto_map(node)
        groups = []
        seen = {}
        for parm in parms:
            try:
                kfs = parm.keyframes()
            except Exception:
                continue
            if only_animated and not has_keyframes(parm, kfs):
                continue
            if is_ik_signal_stash(parm):
                continue
            try:
                tpl = parm.parmTemplate()
                if tpl.type() not in (hou.parmTemplateType.Float, hou.parmTemplateType.Int,
                                      hou.parmTemplateType.Toggle, hou.parmTemplateType.Menu):
                    continue
            except Exception:
                continue
            ch = read_channel(parm, auto_map.get(parm.name(), set()), kfs)
            tname = parm.tuple().name()
            if tname not in seen:
                seen[tname] = (parm.tuple(), [])
                groups.append(seen[tname])
            seen[tname][1].append(ch)
        if groups or not only_animated:
            out.append((node, groups))
    return out


# ------------------------------------------------------------------------------ writing

class Writer(object):
    """Writes channels back; tracks whether a change came from us (to ignore our own events)."""

    def __init__(self):
        self.active = 0

    @contextlib.contextmanager
    def writing(self):
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1

    def write(self, channels):
        """Write channels back. Only keys that differ from what Houdini holds (ch.written, kept
        up to date by read_channel and by this method) are sent: a live drag of a few keys in a
        long channel doesn't rewrite hundreds of keyframes 30 times a second."""
        f = fps()
        with self.writing():
            autos = {}
            for ch in channels:
                parm = hou.parm(ch.cid)
                if parm is None or not ch.editable:
                    continue
                fks = [frame_key(k.frame) for k in ch.keys]
                exprs = _loop_exprs(ch, parm.name(), f)
                after_expr = exprs.get("after")
                new = signatures(ch, fks, after_expr)
                old = getattr(ch, "written", None)
                ch.written = None        # until this write completes: a failure half-way forces a full rewrite

                # all keys deleted: the parameter keeps the value it had at the current frame
                # (Houdini would drop it to the default)
                hold = _g(parm.eval) if not ch.keys else None
                # A parameter that has no keys for a moment drops out of Houdini's Animation Editor,
                # which then stays empty until the drag ends. When every key moves (all old frames are
                # stale) the first new key goes in before the old ones are removed; everything is
                # still written after the removals, so the result is the same.
                if old is None:          # unknown Houdini state: full rewrite
                    old = {}
                    ch.loop_written = {}
                    current = [kf.frame() for kf in parm.keyframes()]
                    stale = [x for x in current if frame_key(x) not in new]
                else:
                    current = None
                    stale = [sig[0] for fk, sig in old.items() if fk not in new]
                n_now = len(current) if current is not None else len(old) + len(getattr(ch, "loop_written", None) or {})
                merge = max(2e-3, 0.5 * snap_margin(f))     # Houdini merges keys this close
                removed = list(stale)                       # their neighbours get rewritten below
                touched = bool(stale)                       # did this write change Houdini's keys?
                if stale and current is None and _move_in_place(parm, ch, fks, old, stale, f):
                    stale = []      # retimed keys were moved, not deleted and re-added (see below)
                if ch.keys and stale and len(stale) >= n_now:
                    k0 = ch.keys[0]
                    parm.setKeyframe(_to_keyframe(k0, f, after_expr if len(ch.keys) == 1 else None))
                    stale = [x for x in stale if abs(x - k0.frame) >= merge]    # merged into it
                if not ch.keys:
                    stale = []          # every key goes: one deleteAllKeyframes below, not one call per key
                for x in stale:
                    parm.deleteKeyframeAtFrame(x)
                # changed keys AND their neighbours: Houdini adjusts the keys next to a linear/constant
                # segment itself (in-slope = segment slope); when that segment turns into a bezier the
                # neighbour must be rewritten with our tangent, even though our model didn't touch it
                idx = {i for i, fk in enumerate(fks) if old.get(fk) != new[fk]}
                # loop sentinels first: inserting / removing one makes Houdini reset the tangent of the
                # real key next to it (its unused outer side), so that key is written again after it
                sides = _write_sentinels(parm, ch, f, exprs)
                touched = touched or bool(sides)
                if ch.keys:
                    if "before" in sides:
                        idx.add(0)
                    if "after" in sides:
                        idx.add(len(ch.keys) - 1)
                if len(old) != len(new) or idx:
                    frames = [k.frame for k in ch.keys]
                    for x in removed:
                        j = bisect.bisect_left(frames, x)     # removed: its new neighbours changed too
                        idx.update((j - 1, j))
                    idx.update([i - 1 for i in idx] + [i + 1 for i in idx])
                todo = [ch.keys[i] for i in sorted(idx) if 0 <= i < len(ch.keys)]
                if todo:
                    touched = True
                    last = ch.keys[-1]
                    parm.setKeyframes([_to_keyframe(k, f, after_expr if k is last else None) for k in todo])
                elif not ch.keys:
                    parm.deleteAllKeyframes()
                    ch.loop_written = {}
                    if hold is not None:
                        with contextlib.suppress(Exception):
                            tt = parm.parmTemplate().type()
                            parm.set(hold if tt == hou.parmTemplateType.Float else int(round(hold)))
                ch.written = new
                autos.setdefault(ch.node_path, {})[ch.parm_name] = [round((k.frame - 1.0) / f, 9) for k in ch.keys
                                                                     if k.mode == MODE_AUTO]
                nat = getattr(ch, "native_extrap", None) or (None, None)
                want = (_loops.native_mode(ch.extrap_before, "before" in exprs),
                        _loops.native_mode(ch.extrap_after, "after" in exprs))
                with contextlib.suppress(Exception):
                    if want != nat and ch.keys and not touched:
                        # Houdini's undo keeps the extrapolation only together with a key edit (a bare
                        # setKeyframeExtrapolation isn't undoable): re-set the first key, unchanged
                        parm.setKeyframe(_to_keyframe(ch.keys[0], f, after_expr if len(ch.keys) == 1 else None))
                    for before, w, n in ((True, want[0], nat[0]), (False, want[1], nat[1])):
                        if w != n and STR_TO_EXTRAP.get(w) is not None:
                            parm.setKeyframeExtrapolation(before, STR_TO_EXTRAP[w])
                    ch.native_extrap = want
            for npath, parms in autos.items():
                node = hou.node(npath)
                if node is None:
                    continue
                raw = _g(lambda: node.userData(AUTO_KEY))
                # the other parameters' flags, converted to seconds if they were stored as frames
                data = {p: sorted(round((x - 1.0) / f, 9) for x in fr) for p, fr in _auto_map(node).items()}
                for pname, times in parms.items():
                    if times:
                        data[pname] = times
                    else:
                        data.pop(pname, None)
                if data:
                    data[AUTO_UNIT] = "sec"
                with contextlib.suppress(Exception):
                    txt = json.dumps(data, sort_keys=True) if data else None
                    if txt and txt != raw:
                        node.setUserData(AUTO_KEY, txt)
                    elif not txt and raw:
                        node.destroyUserData(AUTO_KEY)


def signatures(ch, fks=None, after_expr=None):
    """{frame_key: everything that ends up in the Houdini keyframe} for change detection.
    `after_expr`: the loop expression the last key's segment carries (see core/loops.py)."""
    fks = fks if fks is not None else [frame_key(k.frame) for k in ch.keys]
    sig = {fk: (k.frame, k.value, k.interp, k.lt, k.lv, k.rt, k.rv, k.broken, k.mode, k.in_value, k.expr, k.hflags)
           for fk, k in zip(fks, ch.keys)}
    if after_expr and fks:
        sig[fks[-1]] += (after_expr,)
    return sig


def _move_in_place(parm, ch, fks, old, stale, f):
    """Retimed keys are MOVED in Houdini (its own Animation Editor move), not deleted and set again:
    deleting and re-adding keys makes the Animation Editor rebuild the channel, and while a drag
    keeps doing that its curves stay blank. Old keys are paired with new frames in time order; the
    exact values and tangents are written right after (Houdini rescales neighbour handles on a
    move). Uses a private HOM call - without it (or on any error) the caller deletes + sets."""
    mover = getattr(parm, "_moveKeyframes", None)
    if mover is None:
        return False
    targets = sorted(k.frame for k, fk in zip(ch.keys, fks) if fk not in old)
    src = sorted(stale)
    if len(targets) != len(src):
        return False
    try:
        now = [kf.frame() for kf in parm.keyframes()]
        ids = []
        for x in src:
            j = bisect.bisect_left(now, x - 1e-6)
            if j >= len(now) or abs(now[j] - x) > 1e-6:
                return False
            ids.append(j)
        mover(tuple(ids), tuple((t - x) / f for x, t in zip(src, targets)), tuple(0.0 for _ in ids))
        return True
    except Exception:
        return False


def _loop_exprs(ch, name, f):
    """{side: expression} for the loops stored as sentinel + expression."""
    sides = _loops.expr_sides(ch)
    if not sides:
        return {}
    ts, te = _loops.to_time(ch.keys[0].frame, f), _loops.to_time(ch.keys[-1].frame, f)
    v_end = _curve.end_arrival(ch)       # what the curve arrives at (in-value / held step value)
    sf = dict(zip(("before", "after"), _sentinel_frames(ch, f)))
    # Cycle Offset per cycle: like Houdini's native one, measured from the arrival before the first
    # key and from the last key's own value after the last key
    return {side: _loops.expression(mode, name, ts, te, v_end, _curve.loop_end_value(ch, side == "before"),
                                    ch.keys[0].value, sentinel=_loops.to_time(sf[side], f),
                                    count=_loops.cycles(ch, side == "before"), side=side)
            for side, mode in sides.items()}


def _sentinel_frames(ch, f):
    """(before, after) frames of the loop sentinels: just outside the scene range, or where the last
    of a number of cycles ends (core/loops.py)."""
    try:
        g0, g1 = global_range()
    except Exception:
        g0, g1 = ch.keys[0].frame, ch.keys[-1].frame
    return _loops.sentinel_frames(ch.keys[0].frame, ch.keys[-1].frame, g0, g1, f,
                                  (_loops.cycles(ch, True), _loops.cycles(ch, False)))


def _sentinel_value(ch, frame, fallback):
    """The loop's value at a sentinel (Houdini holds it past the sentinel: no jump) - for a number of
    cycles, the value the last one ends on."""
    try:
        v = _curve.evaluate(ch, frame, bounded=False)
    except Exception:
        v = None
    return fallback if v is None else v


def _sentinel_plan(ch, f, exprs):
    """{side: (frame, expression, value)} of the sentinel keys the loops need."""
    want = {}
    if ch.keys:
        b, a = _sentinel_frames(ch, f)
        if "before" in exprs:
            k = ch.keys[0]
            want["before"] = (b, exprs["before"], _sentinel_value(ch, b, k.value))
        if "after" in exprs:
            k = ch.keys[-1]
            want["after"] = (a, _SEG_EXPR.get(k.interp, "bezier()"), _sentinel_value(ch, a, k.value))
    return want


def _same_sentinel(a, b, values=True):
    # values=False: a loop is not out of date for its sentinel's value alone - it only matters past
    # the sentinel, and Houdini-computed (auto-slope) tangents make it wobble from read to read
    return a is not None and b is not None and abs(a[0] - b[0]) < 1e-3 and a[1] == b[1] and \
        (not values or abs(a[2] - b[2]) <= 1e-4 * (1.0 + abs(a[2])))


def _same_sentinels(old, want, values=True):
    return set(old) == set(want) and all(_same_sentinel(old[s], want[s], values) for s in want)


def _write_sentinels(parm, ch, f, exprs):
    """Sentinel keys of the expression loops: before = the key carrying the expression, after = a
    plain key ending the last key's expression segment (its own segment function keeps the last
    key's interpolation). Only differences are written; returns the sides that changed."""
    old = getattr(ch, "loop_written", None) or {}
    want = _sentinel_plan(ch, f, exprs)
    changed = set()
    for side, st in old.items():
        w = want.get(side)
        if w is None or abs(w[0] - st[0]) > 1e-4:
            parm.deleteKeyframeAtFrame(st[0])
            changed.add(side)
    todo = []
    for side, w in want.items():
        if not _same_sentinel(old.get(side), w):
            changed.add(side)
            kf = hou.Keyframe()
            kf.setFrame(w[0])
            kf.setValue(w[2])
            kf.setExpression(w[1], hou.exprLanguage.Hscript)
            todo.append(kf)
    if todo:
        parm.setKeyframes(todo)
    ch.loop_written = want
    ch.loop_bounds = (want["before"][0] if "before" in want else None, want["after"][0] if "after" in want else None)
    return changed


_SEG_EXPR = {SPLINE: "bezier()", LINEAR: "linear()", STEP: "constant()"}


def _to_keyframe(k, f, expr=None):
    kf = hou.Keyframe()
    kf.setFrame(k.frame)
    kf.setValue(k.value)
    if k.in_value is not None:
        kf.setInValue(k.in_value)
    if expr:
        kf.setExpression(expr, hou.exprLanguage.Hscript)
    elif k.interp == OTHER and k.expr:
        kf.setExpression(k.expr, hou.exprLanguage.Hscript)
    else:
        kf.setExpression(_SEG_EXPR.get(k.interp, "bezier()"), hou.exprLanguage.Hscript)
    s_out, a_out = _slope_accel(k.rt, k.rv, f)
    s_in, a_in = _slope_accel(k.lt, k.lv, f)
    if s_out is None:
        s_out = s_in if s_in is not None else 0.0
    if s_in is None:
        s_in = s_out
    if k.mode == MODE_HAUTO:          # keep Houdini's auto slope - Houdini recomputes slope & length
        out_auto, in_auto = k.hflags or (True, True)
        if out_auto:
            kf.setSlopeAuto(True)
        if in_auto:
            kf.setInSlopeAuto(True)
        return kf
    if k.interp in (LINEAR, STEP) or not k.broken:
        s_out = s_in if k.lt < -EPS else s_out
    a_out, a_in = max(a_out, ACCEL_ZERO), max(a_in, ACCEL_ZERO)
    kf.setSlope(s_out)
    kf.setAccel(a_out)
    if (k.broken and k.interp not in (LINEAR, STEP)) or abs(s_in - s_out) > 1e-9 * (1 + abs(s_in) + abs(s_out)):
        kf.setInSlope(s_in)
    if abs(a_in - a_out) > 1e-12:
        kf.setInAccel(a_in)
    return kf


# ------------------------------------------------------------------------------ misc Houdini access

@contextlib.contextmanager
def undo_group(label):
    with hou.undos.group("IK Timeline: " + label):
        yield


@contextlib.contextmanager
def no_undo():
    with hou.undos.disabler():
        yield


def undo():
    hou.undos.performUndo()


def redo():
    hou.undos.performRedo()


def current_frame():
    return hou.frame()


def set_frame(frame):
    hou.setFrame(frame)


def global_range():
    r = hou.playbar.frameRange()
    return float(r[0]), float(r[1])


def playback_range():
    r = hou.playbar.playbackRange()
    return float(r[0]), float(r[1])


def set_playback_range(a, b, scene=None):
    """Preview range a-b; the scene's frame range grows to contain it. `scene`: the scene range to
    fall back to (a drag that went past the ends and came back leaves the scene as it was)."""
    a, b = min(a, b), max(a, b)
    g0, g1 = scene if scene is not None else global_range()
    want = (min(a, g0), max(b, g1))
    if want != global_range():
        hou.playbar.setFrameRange(*want)
    hou.playbar.setPlaybackRange(a, b)


def set_ranges(scene, preview):
    """Scene frame range and preview (playback) range together (the scene always contains the
    preview)."""
    a, b = min(preview), max(preview)
    g0, g1 = min(min(scene), a), max(max(scene), b)
    if (g0, g1) != global_range():
        hou.playbar.setFrameRange(g0, g1)
    hou.playbar.setPlaybackRange(a, b)


def bookmarks():
    try:
        return [(b.name(), b.startFrame(), b.endFrame(), _color_hex(b)) for b in hou.anim.bookmarks()
                if _g(b.visible, True)]
    except Exception:
        return []


def _color_hex(b):
    try:
        c = b.color().rgb()
        return "#%02x%02x%02x" % tuple(int(max(0, min(1, x)) * 255) for x in c)
    except Exception:
        return "#4fc3a8"


def add_bookmark(frame, name=None):
    with undo_group("Add Marker"):
        return hou.anim.newBookmark(name or "Marker %d" % int(frame), int(frame), int(frame))


def remove_bookmarks_at(frame):
    bms = [b for b in hou.anim.bookmarks() if b.startFrame() <= frame <= b.endFrame()]
    if bms:
        hou.anim.removeBookmarks(bms)


def get_parm(cid):
    try:
        return hou.parm(cid)
    except Exception:
        return None


def eval_parm(cid, frame):
    try:
        parm = hou.parm(cid)
        return parm.evalAtFrame(frame) if parm is not None else None
    except Exception:
        return None


def selected_nodes():
    try:
        return list(hou.selectedNodes())
    except Exception:
        return []


def node(path):
    return hou.node(path)


def session_id(n):
    try:
        return n.sessionId()
    except Exception:
        return None


def node_by_session_id(sid):
    try:
        return hou.nodeBySessionId(sid)
    except Exception:
        return None


def node_kind(path):
    """Tree icon of a node: "geo" (Geometry object), "camera", "light", "null" (any other object -
    C4D's null icon) or "nested" (a node inside a network: SOPs, LOPs...)."""
    n = _g(lambda: hou.node(path))
    if n is None:
        return "null"
    cat = _g(lambda: n.type().category().name(), "Object")
    if cat != "Object":
        return "nested"
    t = (_g(lambda: n.type().name(), "") or "").split("::")[0]
    if t == "geo":
        return "geo"
    if t in ("cam", "stereocamrig"):
        return "camera"
    if "light" in t or t == "ambient":
        return "light"
    return "null"


# Houdini's icons (the ones the Network Editor shows). The panel draws the rest itself: the null and the
# camera (C4D's) and nodes inside networks (Object Merge in C4D's line style). `tint` makes an icon
# one colour, its brightness kept.
_KIND_ICONS = {"geo": ("OBJ_geo", None), "light": ("OBJ_light", None)}


def kind_icon(kind, size=16):
    """Houdini's icon for a tree row kind (QIcon, drawn at `size` px), None for the kinds the panel draws
    itself (null, camera, nested)."""
    spec = _KIND_ICONS.get(kind)
    if spec is None:
        return None
    name, tint = spec
    try:
        from .qt import QtCore, QtGui
        px = size * 2
        img = QtGui.QImage(px, px, QtGui.QImage.Format_ARGB32)
        img.fill(0)
        p = QtGui.QPainter(img)
        try:
            hou.qt.Icon(name, px, px).paint(p, QtCore.QRect(0, 0, px, px))
        finally:
            p.end()           # never left painting (Qt aborts when a painted image is destroyed)
        if tint:
            t = QtGui.QColor(tint)
            for y in range(px):
                for x in range(px):
                    c = QtGui.QColor.fromRgba(img.pixel(x, y))
                    if c.alpha():
                        k = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255.0
                        img.setPixel(x, y, QtGui.QColor(int(t.red() * k), int(t.green() * k), int(t.blue() * k),
                                                        c.alpha()).rgba())
        pm = QtGui.QPixmap.fromImage(img)
        pm.setDevicePixelRatio(2.0)
        return QtGui.QIcon(pm)
    except Exception:
        return None


def is_playing():
    return bool(_g(lambda: hou.playbar.isPlaying(), False))


def all_animated_nodes(root="/"):
    """Nodes with keyframed parameters anywhere in the scene (Show All Animated Nodes). Parameter
    expressions don't count (see is_real_key); the insides of locked assets are skipped (read-only,
    and SideFX's own assets are full of channel references). Only nodes that have channels at all
    are asked (see _channel_names)."""
    r, nodes = _scene_nodes(root)
    if r is None:
        return []
    chans = _channel_names(r, nodes)
    out = []
    for n in nodes[1:]:
        names = chans.get(n.path()) if chans is not None else None
        if chans is not None and not names:
            continue
        try:
            if any(is_animated(p) for p in _parms_with_channels(n, names)):
                out.append(n)
        except Exception:
            pass
    return out


class Callbacks(object):
    """Registers Houdini callbacks and removes them again (panel close / reload)."""

    NODE_EVENTS = tuple(getattr(hou.nodeEventType, n) for n in
                        ("ParmTupleChanged", "ParmTupleAnimated", "ParmTupleChannelChanged",
                         "BeingDeleted", "NameChanged") if hasattr(hou.nodeEventType, n))

    def __init__(self, on_node_event, on_frame, on_selection, on_hip, on_bookmarks=None, on_range=None):
        self.on_node_event = on_node_event
        self.on_frame = on_frame
        self.on_range = on_range
        self.on_selection = on_selection
        self.on_hip = on_hip
        self.on_bookmarks = on_bookmarks
        self.nodes = {}
        self.closed = False
        self._pb = lambda event_type, frame: self._playbar(event_type, frame)
        self._sel = lambda selection: self._safe(self.on_selection)
        self._hip = lambda event_type: self._safe(self.on_hip, event_type)
        self._bm = lambda *a: self.on_bookmarks and self._safe(self.on_bookmarks)
        self._node = lambda **kw: self._safe(self.on_node_event, kw)
        with contextlib.suppress(Exception):
            hou.playbar.addEventCallback(self._pb)
        with contextlib.suppress(Exception):
            hou.ui.addSelectionCallback(self._sel)
        with contextlib.suppress(Exception):
            hou.hipFile.addEventCallback(self._hip)
        with contextlib.suppress(Exception):
            hou.anim.addBookmarksChangedCallback(self._bm)

    def _playbar(self, event_type, frame):
        """Playbar events: only FrameChanged carries a frame. The others (the channel list changing
        when a node is selected, range changes, playback / scrub start and stop) come with frame -1 -
        taking that for the current frame threw the playhead to the start of the timeline."""
        name = str(event_type).rsplit(".", 1)[-1]
        if name == "FrameChanged":
            self._safe(self.on_frame, frame)
        elif name in ("Started", "Stopped", "ScrubStopped"):
            self._safe(lambda: self.on_frame(hou.frame()))
        elif name.endswith("FrameRangeChanged") and self.on_range is not None:
            self._safe(self.on_range)

    def _safe(self, fn, *args):
        """Never let an exception escape into Houdini; a dead panel unregisters itself."""
        if self.closed:
            return
        try:
            fn(*args)
        except RuntimeError as e:
            if "deleted" in str(e) or "already deleted" in str(e):
                self.close()
        except Exception:
            import traceback
            traceback.print_exc()

    def watch(self, nodes):
        want = {}
        for n in nodes:
            with contextlib.suppress(Exception):
                want[n.sessionId()] = n
        for sid in list(self.nodes):
            if sid not in want:
                self._unwatch(sid)
        for sid, n in want.items():
            if sid not in self.nodes:
                with contextlib.suppress(Exception):
                    n.addEventCallback(self.NODE_EVENTS, self._node)
                    self.nodes[sid] = n

    def _unwatch(self, sid):
        n = self.nodes.pop(sid, None)
        if n is not None:
            with contextlib.suppress(Exception):
                n.removeEventCallback(self.NODE_EVENTS, self._node)

    def close(self):
        self.closed = True
        for sid in list(self.nodes):
            self._unwatch(sid)
        with contextlib.suppress(Exception):
            hou.playbar.removeEventCallback(self._pb)
        with contextlib.suppress(Exception):
            hou.ui.removeSelectionCallback(self._sel)
        with contextlib.suppress(Exception):
            hou.hipFile.removeEventCallback(self._hip)
        with contextlib.suppress(Exception):
            hou.anim.removeBookmarksChangedCallback(self._bm)
