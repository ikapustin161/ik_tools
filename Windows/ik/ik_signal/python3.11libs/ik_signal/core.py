"""IK Signal core: the shared CHOP network, signal nodes, linking to parameters, modifiers, bake.

A signal is a CHOP subnet inside the network /obj/ik_signal (found by user data, not by name).
Its spare parameters are the "tag" (Base / Modifiers / Output, like GSG Signal in Cinema 4D).
Inside, the Channel Wrangle OUT computes the value (see vex.py), LAYERS computes the Base and
each modifier separately for the graph in the window. The target parameter gets the expression
chop("<signal>/OUT/<parm>"); its original keys or value are kept on the signal (Output > Original).
"""
import json
import math
import re

import hou

from . import vex

__version__ = "0.1.7"

NET_NAME = "ik_signal"
NET_MARK = "ik_signal_net"        # user data on the CHOP network
NET_CODE = "ik_vex"               # hidden parm on the network: the VEX body every signal shares
HEAD_PARMS = {False: "ik_head_out", True: "ik_head_layers"}   # hidden parms on a signal: its #defines
SIG_MARK = "ik_signal"            # user data on a signal node: tool version that built it
UD_TARGET = "ik_signal_target"    # JSON {"node": path, "parms": [names], "kind": 0|1|2, "color": bool}
UD_STATE = "ik_signal_state"      # "active" or "baked"

OUT_NODE = "OUT"
LAYERS_NODE = "LAYERS"

_CHOP_RE = re.compile(r'^\s*chop\(\s*"([^"]+)"\s*\)\s*$')

PLAYBACK = ("Once", "Loop", "Pingpong", "Additive")
SOT_MODES = ("Full Power", "Fade Up", "Fade Down", "Ease In", "Ease Out", "Ease In & Out", "Custom")

_CB = "import ik_signal; ik_signal.cb(%r, kwargs)"


class SignalError(Exception):
    """A user-facing reason why an action cannot be done."""


# --------------------------------------------------------------------------- #
#  Small helpers
# --------------------------------------------------------------------------- #

def _status(msg, warn=False):
    try:
        hou.ui.setStatusMessage("IK Signal: " + msg,
                                hou.severityType.Warning if warn else hou.severityType.Message)
    except Exception:
        print("IK Signal: " + msg)


def _has_ui():
    try:
        return hou.isUIAvailable()
    except Exception:
        return False


def _expr(parm):
    try:
        return parm.expression()
    except hou.OperationFailed:
        return None


def _sfx(n, c, color=False):
    """Suffix of component c of an n-tuple on the signal: color tuples are r g b a (Houdini
    requires it for color looks), the others x y z w."""
    return "" if n == 1 else ("rgba" if color else "xyzw")[c]


class _RootTake(object):
    """Run in the root take, so every parameter can be changed; restore the user's take after."""

    def __enter__(self):
        self.prev = None
        try:
            self.prev = hou.takes.currentTake()
            root = hou.takes.rootTake()
            if self.prev.name() != root.name():
                hou.takes.setCurrentTake(root)
        except Exception:
            self.prev = None
        return self

    def __exit__(self, *exc):
        try:
            if self.prev is not None and hou.takes.currentTake().name() != self.prev.name():
                t = hou.takes.findTake(self.prev.name())
                if t is not None:
                    hou.takes.setCurrentTake(t)
        except Exception:
            pass
        return False


_BUSY = [0]


class _Busy(object):
    """Our own changes: the watch on target parameters ignores them."""

    def __enter__(self):
        _BUSY[0] += 1
        return self

    def __exit__(self, *exc):
        _BUSY[0] -= 1
        return False


class _Op(object):
    """One undo step in the root take, ignored by the watch."""

    def __init__(self, label):
        self.label = "IK Signal: " + label

    def __enter__(self):
        _BUSY[0] += 1
        try:
            self.group = hou.undos.group(self.label)
            self.group.__enter__()
            self.take = _RootTake().__enter__()
        except Exception:
            _BUSY[0] -= 1
            raise
        return self

    def __exit__(self, *exc):
        try:
            self.take.__exit__(*exc)
            return self.group.__exit__(*exc)
        finally:
            _BUSY[0] -= 1


# --------------------------------------------------------------------------- #
#  Parameter editors of the IK Signal window
# --------------------------------------------------------------------------- #

# hou.qt.ParmDialog rebuilds itself in the middle of a multiparm change on its node (the number of
# modifiers, the points of a ramp, new spare parms) and Houdini crashes in PSI2_Dialog::refreshParm
# (Parm.set -> PRM_Multi::setNumInstances -> homui_DialogPRMWrapper::setNode,
# also from a deferred callback). SideFX's own panels detach theirs with setNode(None). The window
# registers a function here, and every such change runs with the editors detached; undo entries
# detach them the same way when the change is undone or redone.
_EDITORS = []      # functions f(attach, tab): False detaches, True attaches back (tab: modifier to show)
_DETACHED = [0]    # nesting depth of _Detached


def add_editor(fn):
    if fn not in _EDITORS:
        _EDITORS.append(fn)


def remove_editor(fn):
    if fn in _EDITORS:
        _EDITORS.remove(fn)


def _editors(attach, tab=None):
    for fn in list(_EDITORS):
        try:
            fn(attach, tab)
        except Exception:
            pass


class _EditorsUndo(object):
    """Undo entry around a multiparm change: undo and redo run the change in reverse order, so the
    entry before it attaches on undo and the entry after it detaches on undo."""

    def __init__(self, attach_on_undo):
        self.attach_on_undo = attach_on_undo

    def undo(self):
        _editors(self.attach_on_undo)

    def redo(self):
        _editors(not self.attach_on_undo)


def _editors_undo(attach_on_undo):
    try:
        hou.undos.add(_EditorsUndo(attach_on_undo), "IK Signal: parameter editor")
    except Exception:
        pass


class _Detached(object):
    """Change multiparms with the window's parameter editors detached (and the same on undo / redo).
    tab: the modifier (1-based) the editor shows afterwards."""

    def __init__(self, tab=None):
        self.tab = tab
        self.active = False

    def __enter__(self):
        _DETACHED[0] += 1
        if _DETACHED[0] == 1 and (_EDITORS or _has_ui()):
            self.active = True
            _editors(False)
            _editors_undo(True)
        return self

    def __exit__(self, *exc):
        _DETACHED[0] -= 1
        if self.active:
            _editors_undo(False)
            _editors(True, self.tab)
        return False


# --------------------------------------------------------------------------- #
#  Network and signals
# --------------------------------------------------------------------------- #

def nets():
    """Every CHOP network marked as a signal network (more than one after File > Merge)."""
    obj = hou.node("/obj")
    return [n for n in obj.children() if n.userData(NET_MARK)] if obj is not None else []


def find_net():
    """The CHOP network that new signals go to, or None."""
    ns = nets()
    return ns[0] if ns else None


def ensure_net():
    net = find_net()
    if net is not None:
        return net
    obj = hou.node("/obj")
    name = NET_NAME
    i = 1
    while obj.node(name) is not None:
        i += 1
        name = "%s%d" % (NET_NAME, i)
    net = obj.createNode("chopnet", name)
    net.setUserData(NET_MARK, "1")
    _net_code(net)
    net.setComment("IK Signal: every signal of the scene. Delete a signal with Remove Signal "
                   "(right-click a driven parameter) to give the parameter its value back.")
    net.setGenericFlag(hou.nodeFlag.DisplayComment, True)
    net.setColor(hou.Color((0.45, 0.3, 0.6)))
    try:
        net.moveToGoodPosition()
    except Exception:
        pass
    return net


def is_signal(node):
    return node is not None and bool(node.userData(SIG_MARK))


def signals():
    return [n for net in nets() for n in net.children() if is_signal(n)]


def target_info(sig):
    try:
        return json.loads(sig.userData(UD_TARGET) or "{}")
    except ValueError:
        return {}


def state(sig):
    return sig.userData(UD_STATE) or "active"


# signal sessionId -> target node sessionId, remembered while the target is known. A rename of
# the target (or of a parent: a SOP inside a renamed object) leaves the stored path stale; the
# session id still finds the node. A baked signal has no chop() reference to find it by.
_TARGET_SID = {}


def _target_node(sig):
    """The target node; a stale path (the node or a parent renamed) is found again by session id
    and updated."""
    info = target_info(sig)
    try:
        sid = sig.sessionId()
    except hou.ObjectWasDeleted:
        return None
    # Another node may already occupy the old path after a parent rename.
    # Within this session a known target ID takes precedence, even if deleted.
    tsid = _TARGET_SID.get(sid)
    path = info.get("node", "")
    if tsid is None:
        node = hou.node(path)
        if node is not None:
            _TARGET_SID[sid] = node.sessionId()
    else:
        node = hou.nodeBySessionId(tsid)
        if node is not None and node.path() != path:
            info["node"] = node.path()
            with hou.undos.disabler():
                sig.setUserData(UD_TARGET, json.dumps(info))
    return node


def target_parms(sig):
    """The driven parameters (in component order); missing ones are None."""
    node = _target_node(sig)
    names = target_info(sig).get("parms", [])
    if node is None:
        return [None] * len(names)
    return [node.parm(n) for n in names]


def _set_target(sig, node, parm_names, kind, color):
    sig.setUserData(UD_TARGET, json.dumps({"node": node.path(), "parms": list(parm_names),
                                           "kind": kind, "color": bool(color)}))


def signal_of_parm(parm):
    """The signal that drives this parameter (an expression chop("<signal>/<node>/<channel>")),
    or None. The node inside the signal may be renamed or even missing."""
    try:
        e = _expr(parm)
    except hou.ObjectWasDeleted:
        return None
    if not e or "chop" not in e:
        return None
    m = _CHOP_RE.match(e)
    if not m:
        return None
    parts = m.group(1).rsplit("/", 2)
    if len(parts) != 3:
        return None
    node = hou.node(parts[0])
    return node if is_signal(node) else None


def _link_expr(sig, parm_name):
    return 'chop("%s/%s/%s")' % (sig.path(), OUT_NODE, parm_name)


def linked_parms(sig):
    """Target parameters that still carry this signal's expression."""
    return [p for p in target_parms(sig) if p is not None and signal_of_parm(p) == sig]


def repair_targets(sig):
    """Find the target again after it was renamed or moved: the parameters whose chop()
    expression points to this signal. Returns True if the signal still drives something
    (a tuple signal stays valid while at least one component is linked)."""
    parms = target_parms(sig)
    if any(p is not None and signal_of_parm(p) == sig for p in parms):
        return True
    if state(sig) == "baked" and parms and all(p is not None for p in parms):
        return True
    names = target_info(sig).get("parms", [])
    found = {}
    for dep in sig.node(OUT_NODE).dependents(include_children=False) if sig.node(OUT_NODE) else []:
        for p in dep.parms():
            if signal_of_parm(p) == sig:
                found[p.name()] = p
    if names and all(n in found for n in names):
        info = target_info(sig)
        info["node"] = found[names[0]].node().path()
        _TARGET_SID[sig.sessionId()] = found[names[0]].node().sessionId()
        with hou.undos.disabler():
            sig.setUserData(UD_TARGET, json.dumps(info))
        watch(sig)
        return True
    return False


# --------------------------------------------------------------------------- #
#  Watch: a signal whose parameter lost its link (Delete Channels, Revert to Defaults, a new
#  expression or key, the node deleted) is removed, so no orphan subnets pile up in the CHOP
#  network. The check runs after Houdini finishes the user's action (deferred), as its own undo
#  step: Ctrl+Z brings the signal back, a second Ctrl+Z the channel.
# --------------------------------------------------------------------------- #

_WATCH_EVENTS = (hou.nodeEventType.ParmTupleChanged, hou.nodeEventType.BeingDeleted,
                 hou.nodeEventType.NameChanged)
_SWEEP_PENDING = [False]
_HIP_CB = [None]


def is_orphan(sig):
    """True when the signal drives nothing any more: active and no target parameter carries its
    expression (and no copy of the target does), or baked and the target lost its keys or is gone."""
    if not is_signal(sig):
        return False
    parms = target_parms(sig)
    if state(sig) == "baked":
        alive = [p for p in parms if p is not None]
        if not alive:
            return not repair_targets(sig)
        return not any(p.keyframes() for p in alive)
    if any(p is not None and signal_of_parm(p) == sig for p in parms):
        return False
    return not repair_targets(sig)


def sweep():
    """Remove every orphan signal (one undo step). Returns the labels of the removed ones."""
    try:
        if hou.hipFile.isLoadingHipFile() or hou.hipFile.isShuttingDown():
            return []
    except Exception:
        pass
    orphans = [s for s in signals() if is_orphan(s)]
    if not orphans:
        return []
    removed = []
    with _Op("Remove Unlinked Signal"):
        for s in orphans:
            removed.append(label(s))
            s.destroyUserData(SIG_MARK)      # the OnDeleted script must not restore anything
            s.destroy()
    _status("removed %d signal(s) whose parameter is no longer driven: %s"
            % (len(removed), ", ".join(removed)))
    return removed


def _deferred_sweep():
    _SWEEP_PENDING[0] = False
    try:
        sweep()
    except Exception as e:
        print("IK Signal: watch:", e)


def _schedule_sweep():
    if _has_ui():
        if _SWEEP_PENDING[0]:
            return
        _SWEEP_PENDING[0] = True
        try:
            import hdefereval
            hdefereval.executeDeferred(_deferred_sweep)
            return
        except Exception:
            _SWEEP_PENDING[0] = False
    sweep()


def _targets_on(node):
    """Names of target parameters of all signals that drive `node`."""
    path = node.path()
    names = set()
    for s in signals():
        info = target_info(s)
        if info.get("node") == path:
            names.update(info.get("parms", []))
    return names


def _on_target_event(event_type, **kwargs):
    if _BUSY[0]:
        return
    try:
        if hou.hipFile.isLoadingHipFile() or hou.hipFile.isShuttingDown():
            return
        node = kwargs.get("node")
        if event_type == hou.nodeEventType.NameChanged:
            _retarget_renamed(node)
            return
        if event_type == hou.nodeEventType.ParmTupleChanged:
            pt = kwargs.get("parm_tuple")
            names = _targets_on(node)
            if not names:
                return
            if pt is not None:
                # only a target component that lost its signal expression matters
                # (editing ty of a node whose tx has a signal changes the tuple t, not the link)
                if not any(p.name() in names and signal_of_parm(p) is None for p in pt):
                    return
        _schedule_sweep()
    except hou.ObjectWasDeleted:
        _schedule_sweep()
    except Exception as e:
        print("IK Signal: watch:", e)


def _retarget_renamed(node):
    """A watched target node was renamed: store its new path on every signal that drives it."""
    sid = node.sessionId()
    path = node.path()
    for s in signals():
        if _TARGET_SID.get(s.sessionId()) == sid:
            info = target_info(s)
            if info.get("node") != path:
                info["node"] = path
                with hou.undos.disabler():
                    s.setUserData(UD_TARGET, json.dumps(info))


def watch(sig):
    """Watch the target node of a signal (once per node)."""
    node = _target_node(sig)
    if node is None:
        return False
    try:
        for _types, fn in node.eventCallbacks():
            if fn is _on_target_event:
                return True
        node.addEventCallback(_WATCH_EVENTS, _on_target_event)
    except hou.OperationFailed:
        return False
    return True


def watch_all():
    """Watch every target in the scene (after a scene load, an undo, a module reload)."""
    _ensure_hip_callback()
    n = 0
    for s in signals():
        if watch(s):
            n += 1
    return n


def unwatch_all():
    """Remove the watch callbacks of this module from every target (before a module reload)."""
    for s in signals():
        node = _target_node(s)
        if node is None:
            continue
        try:
            node.removeEventCallback(_WATCH_EVENTS, _on_target_event)
        except Exception:
            pass
    if _HIP_CB[0] is not None:
        try:
            hou.hipFile.removeEventCallback(_HIP_CB[0])
        except Exception:
            pass
        _HIP_CB[0] = None


def _on_hip_event(event_type):
    if event_type in (hou.hipFileEventType.BeforeLoad, hou.hipFileEventType.BeforeClear):
        _TARGET_SID.clear()
    if event_type == hou.hipFileEventType.BeforeSave:
        for signal in signals():
            _target_node(signal)
    if event_type in (hou.hipFileEventType.AfterLoad, hou.hipFileEventType.AfterMerge):
        try:
            for s in signals():
                watch(s)
        except Exception as e:
            print("IK Signal: watch:", e)


def _ensure_hip_callback():
    if _HIP_CB[0] is None:
        try:
            hou.hipFile.addEventCallback(_on_hip_event)
            _HIP_CB[0] = _on_hip_event
        except Exception:
            pass


def on_signal_loaded(sig):
    """OnLoaded of a signal node (scene load): watch its target. The target may load after the
    signal, so the scene-load callback watches everything again at the end of the load."""
    _ensure_hip_callback()
    if is_signal(sig):
        watch(sig)


def status(sig):
    """'active', 'off', 'baked' or 'broken' (the target is gone or no longer linked)."""
    if not repair_targets(sig):
        return "broken"
    if state(sig) == "baked":
        return "baked"
    try:
        if not sig.parm("enable").eval() or sig.parm("volume").eval() == 0:
            return "off"
    except Exception:
        pass
    return "active"


def label(sig):
    """'box1 · Scale' for the list."""
    node = _target_node(sig)
    info = target_info(sig)
    names = info.get("parms", [])
    if not names:
        return sig.name()
    if node is None:
        return "%s · %s" % (info.get("node", "").rsplit("/", 1)[-1] or "?", " ".join(names))
    p = node.parm(names[0])
    if p is None:
        return "%s · %s" % (node.name(), " ".join(names))
    if len(names) > 1:
        lab = p.tuple().parmTemplate().label()
    else:
        lab = p.description()
        if len(p.tuple()) > 1:
            lab = "%s %s" % (p.tuple().parmTemplate().label(), p.name()[-1:].upper())
    return "%s · %s" % (node.name(), lab)


def modifier_names(sig):
    try:
        n = sig.parm("mods").eval()
    except Exception:
        return []
    return [sig.parm("mname%d" % k).eval() or vex.MOD_LABELS[sig.parm("mtype%d" % k).eval()]
            for k in range(1, n + 1)]


# --------------------------------------------------------------------------- #
#  Which parameters can get a signal
# --------------------------------------------------------------------------- #

_NUMERIC = (hou.parmTemplateType.Float, hou.parmTemplateType.Int, hou.parmTemplateType.Toggle)


def _kind_of(pt):
    t = pt.type()
    if t == hou.parmTemplateType.Int:
        return vex.KIND_INT
    if t == hou.parmTemplateType.Toggle:
        return vex.KIND_TOGGLE
    return vex.KIND_FLOAT


def _is_color(pt):
    try:
        return pt.type() == hou.parmTemplateType.Float and pt.look() == hou.parmLook.ColorSquare
    except Exception:
        return False


def resolve(parms):
    """Parameters a signal would drive for a right-click on `parms`: the whole tuple when Houdini
    passes several components, references followed to the parameter they point to.
    Raises SignalError with the reason when it is not possible."""
    parms = [p for p in parms if p is not None]
    if not parms:
        raise SignalError("no parameter")
    if len(parms) > 1:
        parms = list(parms[0].tuple())
    pt = parms[0].parmTemplate()
    if pt.type() not in _NUMERIC:
        raise SignalError("only number, integer and toggle parameters can get a signal")
    if pt.type() == hou.parmTemplateType.Int and pt.menuItems():
        raise SignalError("menu parameters cannot get a signal")
    out = []
    for p in parms:
        ref = p.getReferencedParm()
        if ref is not None and ref != p:
            p = ref
        out.append(p)
    if len(set(p.node().path() for p in out)) > 1:
        raise SignalError("the components reference parameters on different nodes")
    if len(out) > 4:
        raise SignalError("parameters with more than 4 components are not supported")
    node = out[0].node()
    if _inside_signal_net(node):
        raise SignalError("parameters of IK Signal's own nodes cannot get a signal")
    if _in_locked_asset(node):
        raise SignalError("%s is inside a locked asset" % node.path())
    for p in out:
        if p.isLocked():
            raise SignalError("%s is locked" % p.path())
        if signal_of_parm(p) is None and _expr(p) is not None and not _is_keyframed(p):
            raise SignalError("%s has an expression; delete it or bake it to keys first" % p.path())
    return out


def _inside_signal_net(node):
    n = node
    while n is not None:
        if n.userData(NET_MARK) or is_signal(n):
            return True
        n = n.parent()
    return False


def _in_locked_asset(node):
    try:
        return node.isInsideLockedHDA() and not node.isEditableInsideLockedHDA()
    except Exception:
        return False


def _is_keyframed(p):
    """True if the parameter is animated with real keys (not a single expression)."""
    keys = p.keyframes()
    if not keys:
        return False
    if len(keys) == 1:
        k = keys[0]
        try:
            e = k.expression()
        except Exception:
            e = ""
        return e.strip() in ("", "constant()", "linear()", "bezier()", "ease()", "easein()",
                             "easeout()", "spline()", "cubic()", "qlinear()", "quintic()",
                             "easep()", "easeinp()", "easeoutp()", "vmatch()", "vmatchin()",
                             "vmatchout()", "match()", "matchin()", "matchout()")
    return True


def can_add(parms):
    try:
        ps = resolve(parms)
    except SignalError:
        return False
    return all(signal_of_parm(p) is None for p in ps)


def signal_for(parms):
    """The signal that already drives these parameters (any of them), or None."""
    for p in parms or []:
        if p is None:
            continue
        s = signal_of_parm(p)
        if s is None:
            ref = p.getReferencedParm()
            if ref is not None and ref != p:
                s = signal_of_parm(ref)
        if s is None:
            s = _baked_signal_of(p)
        if s is not None:
            return s
    return None


def _baked_signal_of(parm):
    for s in signals():
        if state(s) != "baked":
            continue
        info = target_info(s)
        if parm.name() in info.get("parms", []) and _target_node(s) == parm.node():
            return s
    return None


# --------------------------------------------------------------------------- #
#  The parameter interface of a signal
# --------------------------------------------------------------------------- #

def _f(name, label, n=1, default=(0.0,), color=False, **kw):
    if len(default) < n:
        default = tuple(default) + (default[-1],) * (n - len(default))
    return hou.FloatParmTemplate(name, label, n, default_value=tuple(default[:n]),
                                 naming_scheme=hou.parmNamingScheme.RGBA if color else hou.parmNamingScheme.XYZW,
                                 look=hou.parmLook.ColorSquare if color else hou.parmLook.Regular, **kw)


def _cond(t, hide=None, disable=None):
    if hide:
        t.setConditional(hou.parmCondType.HideWhen, hide)
    if disable:
        t.setConditional(hou.parmCondType.DisableWhen, disable)
    return t


def _menu(name, label, labels, default=0, callback=None, **kw):
    items = tuple(str(i) for i in range(len(labels)))
    if callback:
        kw["script_callback"] = _CB % callback
        kw["script_callback_language"] = hou.scriptLanguage.Python
    return hou.MenuParmTemplate(name, label, items, tuple(labels), default_value=default, **kw)


def _button(name, label, action, **kw):
    return hou.ButtonParmTemplate(name, label, script_callback=_CB % action,
                                  script_callback_language=hou.scriptLanguage.Python, **kw)


def _toggle(name, label, default=False, **kw):
    """A toggle; with an empty label it is a bare checkbox in front of the next parameter
    (Houdini would show the parameter name instead of an empty label)."""
    if not label:
        kw.setdefault("is_label_hidden", True)
    return hou.ToggleParmTemplate(name, label, default_value=default, **kw)


def _ramp(name, label, **kw):
    return hou.RampParmTemplate(name, label, hou.rampParmType.Float, default_value=2,
                                default_basis=hou.rampBasis.Linear, **kw)


def _frames(name, label, expr, min=0.0, max=240.0, **kw):
    """A frame number (default 0); `expr` (e.g. $FSTART) makes the default follow the timeline."""
    return hou.FloatParmTemplate(name, label, 1, default_value=(0.0,), min=min, max=max,
                                 default_expression=(expr,) if expr else (),
                                 default_expression_language=(hou.scriptLanguage.Hscript,) if expr else (),
                                 **kw)


def _sep(name):
    return hou.SeparatorParmTemplate(name)


def _modifier_block(n, color):
    """Templates of one modifier (the multiparm instance)."""
    is_noise = "{ mtype# != 0 }"
    is_looper = "{ mtype# != 8 }"
    not_looper = "{ mtype# == 8 }"
    ts = [
        _menu("mtype#", "Modifier", vex.MOD_LABELS, callback="mtype", join_with_next=True),
        hou.StringParmTemplate("mname#", "Name", 1, default_value=("",), join_with_next=True),
        _toggle("mon#", "Enable", True),
        _f("mstrength#", "Strength", 1, (1.0,), min=0.0, max=1.0),
        _sep("msep1_#"),
        _f("mvar#", "Variation", n, (0.0,), color=color),
        _toggle("mneg#", "Negative", True, join_with_next=True),
        _toggle("mpos#", "Positive", True),
        _sep("msep2_#"),
        _cond(_frames("mloop#", "Loop Point", None), hide=not_looper),
        _cond(_frames("moffset#", "Time Offset", None, min=-240.0), hide=not_looper),
        _cond(_f("mloopv#", "Loop Points", n, (0.0,), color=color, min=0.0, max=240.0), hide=is_looper),
        _cond(_f("moffv#", "Time Offsets", n, (0.0,), color=color, min=-240.0, max=240.0), hide=is_looper),
        _cond(_f("mspeed#", "Speed", 1, (1.0,), min=0.0, max=10.0), hide=is_noise),
        _cond(hou.IntParmTemplate("mseed#", "Seed", 1, default_value=(1234,), min=0, max=100000),
              hide=is_noise),
        _cond(_f("mbias#", "Bias/Contrast", 1, (0.0,), min=-1.0, max=1.0, min_is_strict=True,
                 max_is_strict=True), hide=is_noise),
        _cond(_menu("mnoise#", "Noise Type", vex.NOISE_LABELS), hide=is_noise),
        _cond(_toggle("mtremapon#", "", False, join_with_next=True), hide=is_noise),
        _cond(_f("mtremap#", "Time Remap", 1, (0.0,)), hide=is_noise, disable="{ mtremapon# == 0 }"),
        _cond(_ramp("mramp#", "Curve"), hide="{ mtype# != 7 mtype# != 8 }"),
    ]
    adv = hou.FolderParmTemplate("madv#", "Advanced", folder_type=hou.folderType.Collapsible)
    adv.setParmTemplates([
        _menu("msot#", "Strength Over Time", SOT_MODES),
        _cond(_ramp("msotramp#", "Strength Curve"), hide="{ msot# != 6 }"),
        _cond(_frames("msotstart#", "Start", "$FSTART"), hide="{ msot# == 0 }"),
        _cond(_frames("msotend#", "End", "$FEND"), hide="{ msot# == 0 }"),
        _cond(_menu("msotplay#", "Playback", PLAYBACK[:3], join_with_next=True), hide="{ msot# == 0 }"),
        _cond(_button("msotmatch#", "Match Timeline", "sot_match"), hide="{ msot# == 0 }"),
        _sep("msep3_#"),
        _toggle("mremapon#", "Remap Strength", False),
        _cond(_ramp("mremap#", "Remap"), hide="{ mremapon# == 0 }"),
        _sep("msep4_#"),
        _toggle("mstepvon#", "", False, join_with_next=True),
        _cond(_f("mstepv#", "Step Variation", 1, (0.1,), min=0.0, max=1.0), disable="{ mstepvon# == 0 }"),
        _toggle("msteptn#", "", False, join_with_next=True),
        _cond(_frames("mstept#", "Step Time", None, max=24.0), disable="{ msteptn# == 0 }"),
    ])
    ts.append(adv)
    ts += [
        _sep("msep5_#"),
        _button("mdel#", "Delete", "mod_delete", join_with_next=True),
        _button("mup#", "Move Up", "mod_up", join_with_next=True),
        _button("mdown#", "Move Down", "mod_down", join_with_next=True),
        _button("mdup#", "Duplicate", "mod_duplicate"),
    ]
    return ts


def _interface(sig, n, kind, color, target_text):
    """Hide the subnet's own parameters and add the signal's: Base / Modifiers / Output."""
    ptg = sig.parmTemplateGroup()
    for t in list(ptg.entries()):
        t.hide(True)
        ptg.replace(t.name(), t)

    head = [
        hou.StringParmTemplate("target", "Target", 1, default_value=(target_text,),
                               disable_when="{ enable == 0 } { enable == 1 }", join_with_next=True),
        _button("gotarget", "Go", "go_target", join_with_next=True),
        _toggle("enable", "Enable", True),
    ]
    for t in head:
        ptg.append(t)

    is_toggle = kind == vex.KIND_TOGGLE
    base = [
        _menu("addmod", "Add Modifier", ("...",) + vex.MOD_LABELS, callback="add_modifier"),
        _f("strength", "Strength", 1, (1.0,), min=0.0, max=1.0),
        _sep("bsep1"),
        _f("minv", "Min", n, (0.0,), color=color),
        _f("maxv", "Max", n, (0.0,), color=color),
        _button("swap", "Swap Min Max", "swap"),
    ]
    if is_toggle:
        base += [_f("threshold", "Threshold", 1, (0.5,), min=0.0, max=1.0, join_with_next=True),
                 _toggle("invert", "Invert", False)]
    base += [
        _sep("bsep2"),
        _ramp("timeramp", "Time"),
        _menu("easing", "Easing", tuple(lab for lab, _f_ in EASINGS), callback="easing",
              join_with_next=True),
        _button("setlinear", "Set Linear", "set_linear"),
        _frames("start", "Start", "$FSTART"),
        _frames("end", "End", "$FEND"),
        _frames("offset", "Offset", None, min=-240.0),
        _menu("playback", "Playback", PLAYBACK, join_with_next=True),
        _button("matchtl", "Match Timeline", "match_timeline"),
        _sep("bsep3"),
        _toggle("ignorekeys", "Ignore Original Animation", True,
                help="Off: the signal is added on top of the original keys or value "
                     "(Output > Original), and Min only sets the range together with Max."),
    ]
    mods = hou.FolderParmTemplate("mods", "Modifier", folder_type=hou.folderType.TabbedMultiparmBlock)
    mods.setParmTemplates(_modifier_block(n, color))
    mods.setDefaultValue(0)

    out = [
        _f("volume", "Volume", 1, (1.0,), min=0.0, max=1.0),
        _toggle("stepvon", "", False, join_with_next=True),
        _cond(_f("stepv", "Step Variation", 1, (0.1,), min=0.0, max=1.0), disable="{ stepvon == 0 }"),
        _toggle("steptn", "", False, join_with_next=True),
        _cond(_frames("stept", "Step Time", None, max=24.0), disable="{ steptn == 0 }"),
        _sep("osep1"),
    ]
    keys = hou.FolderParmTemplate("keysf", "Keyframes", folder_type=hou.folderType.Simple)
    keys.setParmTemplates([
        _frames("bakestart", "From", "$FSTART", join_with_next=True),
        _frames("bakeend", "To", "$FEND"),
        _button("bake", "Convert to Keyframes", "bake", join_with_next=True,
                disable_when="{ isbaked == 1 }"),
        _button("unbake", "Restore Signal", "unbake", disable_when="{ isbaked == 0 }"),
        _toggle("isbaked", "Baked", False, is_hidden=True),
    ])
    out.append(keys)
    orig = hou.FolderParmTemplate("origf", "Original Animation", folder_type=hou.folderType.Collapsible)
    orig.setParmTemplates([_f("orig", "Original", n, (0.0,), color=color,
                              help="The keys or value the parameter had before the signal. "
                                   "Remove Signal puts them back.")])
    out.append(orig)
    for layers in (False, True):          # this signal's #defines for the shared VEX (hidden)
        out.append(hou.StringParmTemplate(HEAD_PARMS[layers], HEAD_PARMS[layers], 1, default_value=("",),
                                          is_hidden=True))

    tabs = []
    for name, label_, ts in (("tbase", "Base", base), ("tmods", "Modifiers", [mods]),
                             ("tout", "Output", out)):
        f = hou.FolderParmTemplate(name, label_, folder_type=hou.folderType.Tabs)
        f.setParmTemplates(ts)
        tabs.append(f)
    for f in tabs:
        ptg.append(f)
    sig.setParmTemplateGroup(ptg)


# --------------------------------------------------------------------------- #
#  Building a signal
# --------------------------------------------------------------------------- #

def _net_code(net):
    """Put the shared VEX body on the network (adds the hidden parm to an older network).
    Returns True when the code changed."""
    if net.parm(NET_CODE) is None:
        ptg = net.parmTemplateGroup()
        ptg.append(hou.StringParmTemplate(NET_CODE, "IK Signal VEX", 1, default_value=("",), is_hidden=True,
                                          tags={"editor": "1"}))
        net.setParmTemplateGroup(ptg)
    code = vex.body(__version__)
    p = net.parm(NET_CODE)
    if p.unexpandedString() == code:
        return False
    p.set(code)
    return True


def _refresh_heads(net):
    """The shared code changed (a tool update, or a scene from 0.1.3 and older that kept the code
    in every snippet): rebuild the internals of every signal of the network to match it."""
    with _Detached():          # signals before 0.1.4 get new spare parms
        for s in net.children():
            if is_signal(s):
                info = target_info(s)
                if info.get("parms"):
                    _build_internals(s, info["parms"], info.get("kind", 0), info.get("color", False))
                    s.setUserData(SIG_MARK, __version__)


def _head_parm(sig, layers):
    """The hidden parm with this wrangle's #defines (added to signals made before 0.1.4)."""
    name = HEAD_PARMS[bool(layers)]
    if sig.parm(name) is None:
        ptg = sig.parmTemplateGroup()
        ptg.append(hou.StringParmTemplate(name, name, 1, default_value=("",), is_hidden=True))
        sig.setParmTemplateGroup(ptg)
    return sig.parm(name)


def _wrangle(sig, name, channels, n, kind, color, layers):
    """OUT cooks the asked frame only (any frame, exact subframes); LAYERS the timeline, for the
    graph (see vex.py). The snippet is strcat(this signal's header, the network's shared body)."""
    w = sig.node(name) or sig.createNode("channelwrangle", name)
    w.parm("vex_name").set(channels)
    w.parm("units2").set("frames")
    names = channels.split()
    one_pass = not layers and vex.one_pass_ok(names)
    if one_pass:
        w.parm("iterate").set("every_nth_channels")
        w.parm("channel_step").set(len(names))
        w.parm("bind_names").set(" ".join(names))
    else:
        w.parm("iterate").set("over_all_samples")
    if layers:
        w.parm("vex_range").set("user")
        w.parm("vex_start").setExpression("$FSTART", hou.exprLanguage.Hscript)
        w.parm("vex_end").setExpression("$FEND", hou.exprLanguage.Hscript)
        w.parm("vex_rate").setExpression("$FPS", hou.exprLanguage.Hscript)
    else:
        w.parm("vex_range").set("frame")
        w.parm("vex_rate").setExpression("$FPS * %d" % vex.RATE_MULT, hou.exprLanguage.Hscript)
    w.parm("vex_cwdpath").set("..")
    _net_code(sig.parent())
    _head_parm(sig, layers).set(vex.header(n, kind, color, layers, names if one_pass else None))
    w.parm("snippet").setExpression('strcat(chs("../%s"), chs("../../%s"))' % (HEAD_PARMS[bool(layers)], NET_CODE),
                                    hou.exprLanguage.Hscript)
    return w


def _build_internals(sig, parm_names, kind, color):
    n = len(parm_names)
    out = _wrangle(sig, OUT_NODE, " ".join(parm_names), n, kind, color, False)
    lay = _wrangle(sig, LAYERS_NODE, vex.layer_channels(n), n, kind, color, True)
    out.setPosition(hou.Vector2(0, 0))
    lay.setPosition(hou.Vector2(3, 0))
    out.setDisplayFlag(True)
    for w in (out, lay):
        w.setComment("generated by IK Signal")


def _unique_name(net, base):
    base = re.sub(r"[^A-Za-z0-9_]", "_", base)
    name, i = base, 1
    while net.node(name) is not None:
        i += 1
        name = "%s%d" % (base, i)
    return name


def _clear(parm):
    """deleteAllKeyframes(), fast for a parameter that carries a chop() expression: Houdini 21
    takes ~25 ms to drop a chop() expression, but ~0.02 ms when it is first replaced by a number
   . The value left behind does not matter: the caller writes a new one."""
    try:
        e = parm.expression()
    except hou.OperationFailed:
        e = None
    if e and "chop" in e:
        parm.setExpression("0", hou.exprLanguage.Hscript)
    parm.deleteAllKeyframes()


def _copy_anim(src, dst):
    """Copy keys (or the expression keyframe) or the value of one parameter to another."""
    keys = src.keyframes()
    _clear(dst)
    if keys:
        dst.setKeyframes(keys)
    else:
        dst.set(src.eval())


def add(parms, open_window=True):
    """Add a signal to the parameters (a right-click on one component or a whole tuple).
    Returns the signal node. One undo step."""
    ps = resolve(parms)
    existing = signal_for(ps)
    if existing is not None:
        raise SignalError("%s already has a signal: %s" % (ps[0].path(), existing.path()))
    node = ps[0].node()
    pt = ps[0].parmTemplate()
    kind = _kind_of(pt)
    color = _is_color(pt)
    n = len(ps)
    names = [p.name() for p in ps]
    with _Op("Add Signal"):
        net = ensure_net()
        if _net_code(net):          # the tool was updated: the other signals get matching headers
            _refresh_heads(net)
        base = "%s_%s" % (node.name(), ps[0].tuple().name() if n > 1 else ps[0].name())
        sig = net.createNode("subnet", _unique_name(net, base))
        sig.setUserData(SIG_MARK, __version__)
        sig.setUserData(UD_STATE, "active")
        _set_target(sig, node, names, kind, color)
        _interface(sig, n, kind, color, node.path() + "  " + " ".join(names))
        _build_internals(sig, names, kind, color)
        animated = False
        for c, p in enumerate(ps):
            sfx = _sfx(n, c, color)
            value = p.eval()
            for nm in ("minv", "maxv"):
                sig.parm(nm + sfx).set(value)
            if _is_keyframed(p):
                animated = True
            _copy_anim(p, sig.parm("orig" + sfx))
        sig.parm("ignorekeys").set(0 if animated else 1)
        _set_ramp_linear(sig.parm("timeramp"))
        for c, p in enumerate(ps):
            p.deleteAllKeyframes()
            p.setExpression(_link_expr(sig, p.name()), hou.exprLanguage.Hscript)
        sig.setColor(hou.Color((0.45, 0.3, 0.6)))
        try:
            sig.moveToGoodPosition()
        except Exception:
            pass
    watch_all()
    _status("signal added to %s" % label(sig))
    if open_window and _has_ui():
        from . import ui
        ui.open_window(sig)
    return sig


def _restore_target(sig):
    """Give the target parameters their original keys or value back, only where this signal
    still drives them: baked keys stay (like Convert to Keyframes in Signal, then deleting the tag)."""
    n_done = 0
    parms = target_parms(sig)
    n = len(parms)
    color = target_info(sig).get("color", False)
    for c, p in enumerate(parms):
        if p is None or signal_of_parm(p) != sig:
            continue
        src = sig.parm("orig" + _sfx(n, c, color))
        if src is None:
            continue
        _copy_anim(src, p)
        n_done += 1
    return n_done


def remove(sig):
    """Remove the signal: the parameters get their original keys or value back. One undo step."""
    if not is_signal(sig):
        raise SignalError("not a signal")
    lab = label(sig)
    with _Op("Remove Signal"):
        _restore_target(sig)
        sig.destroyUserData(SIG_MARK)   # the OnDeleted script must not restore twice
        sig.destroy()
    _status("signal removed, %s is back to its original animation" % lab)


def on_signal_deleted(sig):
    """OnDeleted of a signal node (Delete key in the network): give the parameters their values."""
    if hou.hipFile.isLoadingHipFile() or hou.hipFile.isShuttingDown():
        return
    if not is_signal(sig):
        return
    with _Busy(), _RootTake():
        n = _restore_target(sig)
    if n:
        _status("signal deleted, the parameter got its original animation back")


def on_net_deleted(net):
    if hou.hipFile.isLoadingHipFile() or hou.hipFile.isShuttingDown():
        return
    with _Busy(), _RootTake():
        for s in net.children():
            if is_signal(s):
                _restore_target(s)


# --------------------------------------------------------------------------- #
#  Bake
# --------------------------------------------------------------------------- #

def _check_bake_targets(sig, parms):
    # Validate the whole tuple before disconnecting any of its axes.
    if not parms or any(p is None for p in parms):
        raise SignalError("the target parameter is gone")
    flag = sig.parm("isbaked")
    for p in list(parms) + ([flag] if flag is not None else []):
        if p.isLocked():
            raise SignalError(p.path() + " is locked")


def bake(sig, start=None, end=None):
    """Convert to keyframes: one key per frame on the target, the signal stays (Restore Signal
    links it again). One undo step."""
    if state(sig) == "baked":
        raise SignalError("already baked")
    if not repair_targets(sig):
        raise SignalError("the target parameter is gone")
    start = int(round(sig.parm("bakestart").eval() if start is None else start))
    end = int(round(sig.parm("bakeend").eval() if end is None else end))
    if end < start:
        start, end = end, start
    parms = target_parms(sig)
    _check_bake_targets(sig, parms)
    kind = target_info(sig).get("kind", 0)
    frames = range(start, end + 1)
    values = [[p.evalAtFrame(f) for f in frames] for p in parms]
    interp = "constant()" if kind in (vex.KIND_INT, vex.KIND_TOGGLE) else "linear()"
    with _Op("Convert to Keyframes"):
        for p, vs in zip(parms, values):
            keys = []
            for f, v in zip(frames, vs):
                k = hou.Keyframe(v, hou.frameToTime(f))
                k.setExpression(interp, hou.exprLanguage.Hscript)
                keys.append(k)
            _clear(p)
            p.setKeyframes(keys)
        sig.setUserData(UD_STATE, "baked")
        _set_baked_flag(sig, True)
    _status("%s: %d keyframes per channel (%d-%d)" % (label(sig), len(frames), start, end))


def unbake(sig):
    """Restore Signal: drop the baked keys and link the parameter to the signal again."""
    if state(sig) != "baked":
        raise SignalError("the signal is not baked")
    parms = target_parms(sig)
    _check_bake_targets(sig, parms)
    with _Op("Restore Signal"):
        for p in parms:
            p.deleteAllKeyframes()
            p.setExpression(_link_expr(sig, p.name()), hou.exprLanguage.Hscript)
        sig.setUserData(UD_STATE, "active")
        _set_baked_flag(sig, False)
    _status("%s is driven by the signal again" % label(sig))


def _set_baked_flag(sig, on):
    """Hidden toggle that greys out Convert to Keyframes / Restore Signal (signals made by 0.1.0
    before this parameter existed simply keep both buttons active)."""
    p = sig.parm("isbaked")
    if p is not None:
        p.set(1 if on else 0)


def bake_all_for_render(start=None, end=None):
    """Not needed for Deadline (the scene renders signals as plain nodes); kept for exporting
    to apps that do not read CHOPs."""
    for s in signals():
        if state(s) == "active":
            bake(s, start, end)


# --------------------------------------------------------------------------- #
#  Modifiers
# --------------------------------------------------------------------------- #

def _timeline_len():
    a, b = hou.playbar.frameRange()
    return float(b - a + 1)


def _instance_parms(sig, k):
    """Parameters of modifier k (1-based), with ramps as single parms: [(template name, [parms])]."""
    mt = sig.parmTemplateGroup().find("mods")
    out = []

    def walk(ts):
        for t in ts:
            if t.type() == hou.parmTemplateType.Folder:
                walk(t.parmTemplates())
                continue
            if t.type() in (hou.parmTemplateType.Separator, hou.parmTemplateType.Button,
                            hou.parmTemplateType.Label):
                continue
            name = t.name().replace("#", str(k))
            if t.type() == hou.parmTemplateType.Ramp:
                out.append((t.name(), [sig.parm(name)]))
            else:
                pt = sig.parmTuple(name)
                if pt is not None:
                    out.append((t.name(), list(pt)))

    walk(mt.parmTemplates())
    return out


def _snapshot(sig, k):
    snap = {}
    for tname, parms in _instance_parms(sig, k):
        vals = []
        for p in parms:
            if p.parmTemplate().type() == hou.parmTemplateType.Ramp:
                vals.append(("ramp", p.evalAsRamp()))
            elif p.keyframes():
                vals.append(("keys", p.keyframes()))
            elif p.parmTemplate().type() == hou.parmTemplateType.String:
                vals.append(("value", p.unexpandedString()))
            else:
                vals.append(("value", p.eval()))
        snap[tname] = vals
    return snap


def _apply(sig, k, snap):
    for tname, parms in _instance_parms(sig, k):
        for p, (kind, v) in zip(parms, snap.get(tname, [])):
            if kind != "ramp":
                p.deleteAllKeyframes()
            if kind == "keys":
                p.setKeyframes(v)
            else:
                p.set(v)


def add_modifier(sig, mtype):
    """Add a modifier of type mtype (index in vex.MOD_TYPES or its name). Returns its number."""
    if isinstance(mtype, str):
        mtype = vex.MOD_TYPES.index(mtype.lower())
    mp = sig.parm("mods")
    k = mp.eval() + 1
    with _Op("Add Modifier"), _Detached(tab=k):
        mp.insertMultiParmInstance(k - 1)     # like the + of the multiparm, not a new count
        _init_modifier(sig, k, mtype)
    return k


def _init_modifier(sig, k, mtype):
    sig.parm("mtype%d" % k).set(mtype)
    sig.parm("mname%d" % k).set(vex.MOD_LABELS[mtype])
    for r in ("mramp", "msotramp", "mremap"):
        _set_ramp_linear(sig.parm("%s%d" % (r, k)))
    _default_loop(sig, k, mtype)


def _default_loop(sig, k, mtype):
    """Like Signal: a periodic modifier gets one period per timeline when its Loop Point is 0."""
    lp = sig.parm("mloop%d" % k)
    if vex.MOD_TYPES[mtype] in vex.PERIODIC and lp.eval() == 0 and not lp.keyframes():
        lp.set(_timeline_len())
    if vex.MOD_TYPES[mtype] == "looper":
        for p in sig.parmTuple("mloopv%d" % k):
            if p.eval() == 0:
                p.set(_timeline_len())


def remove_modifier(sig, k):
    with _Op("Delete Modifier"), _Detached(tab=k):
        sig.parm("mods").removeMultiParmInstance(k - 1)


def move_modifier(sig, k, step):
    n = sig.parm("mods").eval()
    j = k + step
    if not (1 <= k <= n and 1 <= j <= n):
        return k
    with _Op("Move Modifier"), _Detached(tab=j):      # ramps change their number of points
        a, b = _snapshot(sig, k), _snapshot(sig, j)
        _apply(sig, k, b)
        _apply(sig, j, a)
    return j


def duplicate_modifier(sig, k):
    with _Op("Duplicate Modifier"), _Detached(tab=k + 1):
        snap = _snapshot(sig, k)
        sig.parm("mods").insertMultiParmInstance(k)   # new instance k+1 (0-based index k)
        _apply(sig, k + 1, snap)
    return k + 1


# --------------------------------------------------------------------------- #
#  Easing presets for the Time curve
# --------------------------------------------------------------------------- #

def _out_bounce(u):
    n1, d1 = 7.5625, 2.75
    if u < 1 / d1:
        return n1 * u * u
    if u < 2 / d1:
        u -= 1.5 / d1
        return n1 * u * u + 0.75
    if u < 2.5 / d1:
        u -= 2.25 / d1
        return n1 * u * u + 0.9375
    u -= 2.625 / d1
    return n1 * u * u + 0.984375


def _family():
    c1 = 1.70158
    c3 = c1 + 1
    c4 = 2 * math.pi / 3
    return (
        ("Sine", lambda u: 1 - math.cos(u * math.pi / 2)),
        ("Quad", lambda u: u ** 2),
        ("Cubic", lambda u: u ** 3),
        ("Quart", lambda u: u ** 4),
        ("Quint", lambda u: u ** 5),
        ("Expo", lambda u: 0.0 if u == 0 else 2 ** (10 * u - 10)),
        ("Circ", lambda u: 1 - math.sqrt(max(0.0, 1 - u * u))),
        ("Back", lambda u: c3 * u ** 3 - c1 * u ** 2),
        ("Elastic", lambda u: u if u in (0, 1) else -(2 ** (10 * u - 10)) * math.sin((u * 10 - 10.75) * c4)),
        ("Bounce", lambda u: 1 - _out_bounce(1 - u)),
    )


def _easings():
    out = [("Linear", lambda u: u)]
    for name, fin in _family():
        out.append(("%s In" % name, fin))
        out.append(("%s Out" % name, (lambda f: lambda u: 1 - f(1 - u))(fin)))
        out.append(("%s In Out" % name, (lambda f: lambda u: f(2 * u) / 2 if u < 0.5
                                         else 1 - f(2 - 2 * u) / 2)(fin)))
    return tuple(out)


EASINGS = _easings()


def _set_ramp_linear(parm):
    parm.set(hou.Ramp((hou.rampBasis.Linear, hou.rampBasis.Linear), (0.0, 1.0), (0.0, 1.0)))


def set_easing(parm, index):
    """Fill a float ramp with easing preset `index` of EASINGS."""
    name, fn = EASINGS[index]
    if name == "Linear":
        _set_ramp_linear(parm)
        return
    steps = 32 if name.split()[0] in ("Elastic", "Bounce") else 16
    keys = [i / float(steps) for i in range(steps + 1)]
    vals = [fn(u) for u in keys]
    parm.set(hou.Ramp((hou.rampBasis.CatmullRom,) * len(keys), keys, vals))


# --------------------------------------------------------------------------- #
#  Parameter callbacks (buttons and menus on a signal node)
# --------------------------------------------------------------------------- #

def cb(action, kwargs):
    """A button or menu on a signal node. In a Houdini window the work waits until Houdini has
    finished the click: the multiparm changes behind it (Add Modifier, Delete / Move / Duplicate,
    a ramp filled by Easing) detach the IK Signal window's parameter editor (_Detached), and a
    widget must not be detached inside its own event."""
    node = kwargs.get("node")
    if not is_signal(node):
        return
    try:
        k = int(kwargs.get("script_multiparm_index") or 0)
    except ValueError:
        k = 0
    path = node.path()
    if _has_ui():
        try:
            import hdefereval
            hdefereval.executeDeferred(lambda: _run_cb(action, path, k))
            return
        except ImportError:
            pass
    _run_cb(action, path, k)


def _run_cb(action, path, k):
    sig = hou.node(path)
    if not is_signal(sig):
        return
    try:
        _CALLBACKS[action](sig, k, {"node": sig})
    except SignalError as e:
        _status(str(e), warn=True)
    except hou.ObjectWasDeleted:
        pass


def _cb_add_modifier(sig, k, kwargs):
    v = sig.parm("addmod").eval()
    if v <= 0:
        return
    with _Op("Add Modifier"):
        sig.parm("addmod").set(0)
        add_modifier(sig, v - 1)


def _cb_mtype(sig, k, kwargs):
    if sig.parm("mtype%d" % k) is None:
        return
    with _Op("Modifier Type"):
        t = sig.parm("mtype%d" % k).eval()
        name = sig.parm("mname%d" % k)
        if name.eval() in vex.MOD_LABELS or not name.eval():
            name.set(vex.MOD_LABELS[t])
        _default_loop(sig, k, t)


def _cb_swap(sig, k, kwargs):
    a, b = sig.parmTuple("minv"), sig.parmTuple("maxv")
    with _Op("Swap Min Max"):
        for pa, pb in zip(a, b):
            ka, kb = pa.keyframes(), pb.keyframes()
            va, vb = pa.eval(), pb.eval()
            pa.deleteAllKeyframes()
            pb.deleteAllKeyframes()
            if kb:
                pa.setKeyframes(kb)
            else:
                pa.set(vb)
            if ka:
                pb.setKeyframes(ka)
            else:
                pb.set(va)


def _match(sig, start, end):
    with _Op("Match Timeline"):
        for nm, e in ((start, "$FSTART"), (end, "$FEND")):
            p = sig.parm(nm)
            p.deleteAllKeyframes()
            p.setExpression(e, hou.exprLanguage.Hscript)


def _cb_easing(sig, k, kwargs):
    with _Op("Easing"), _Detached():
        set_easing(sig.parm("timeramp"), sig.parm("easing").eval())


def _cb_set_linear(sig, k, kwargs):
    with _Op("Set Linear"), _Detached():
        sig.parm("easing").set(0)
        _set_ramp_linear(sig.parm("timeramp"))


def _cb_go_target(sig, k, kwargs):
    parms = target_parms(sig)
    if not parms or parms[0] is None:
        raise SignalError("the target parameter is gone")
    node = parms[0].node()
    node.setCurrent(True, clear_all_selected=True)
    if _has_ui():
        try:
            pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
            if pane is not None:
                pane.setCurrentNode(node)
                pane.homeToSelection()
        except Exception:
            pass


def _cb_bake(sig, k, kwargs):
    bake(sig)


def _cb_unbake(sig, k, kwargs):
    unbake(sig)


_CALLBACKS = {
    "add_modifier": _cb_add_modifier,
    "mtype": _cb_mtype,
    "swap": _cb_swap,
    "match_timeline": lambda s, k, kw: _match(s, "start", "end"),
    "sot_match": lambda s, k, kw: _match(s, "msotstart%d" % k, "msotend%d" % k),
    "easing": _cb_easing,
    "set_linear": _cb_set_linear,
    "go_target": _cb_go_target,
    "bake": _cb_bake,
    "unbake": _cb_unbake,
    "mod_delete": lambda s, k, kw: remove_modifier(s, k),
    "mod_up": lambda s, k, kw: move_modifier(s, k, -1),
    "mod_down": lambda s, k, kw: move_modifier(s, k, 1),
    "mod_duplicate": lambda s, k, kw: duplicate_modifier(s, k),
}


# --------------------------------------------------------------------------- #
#  Update: rewrite the generated VEX of every signal (after a tool update)
# --------------------------------------------------------------------------- #

def update_all():
    """Rewrite the VEX of every signal in the scene with this version of the tool."""
    n = 0
    with _Op("Update Signals"), _Detached():
        for net in nets():
            _net_code(net)
        for s in signals():
            info = target_info(s)
            names = info.get("parms", [])
            if not names:
                continue
            _build_internals(s, names, info.get("kind", 0), info.get("color", False))
            s.setUserData(SIG_MARK, __version__)
            n += 1
    return n
