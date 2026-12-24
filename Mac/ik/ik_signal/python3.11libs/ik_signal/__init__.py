"""IK Signal: GSG Signal-style procedural animation for any parameter in Houdini 21.

Right-click a parameter > IK Signal > Add Signal. The signal lives in the CHOP network
/obj/ik_signal and is tuned in the IK Signal window (list, graph, the signal's parameters).
Install: see README.md in the repo (Projects/Houdini/ik_signal), copy goes to <prefs>/ik/ik_signal.
"""
import hou

from . import core, vex
from .core import (__version__, SignalError, add, remove, bake, unbake, add_modifier,  # noqa: F401
                   remove_modifier, move_modifier, duplicate_modifier, signals, signal_for,
                   find_net, update_all, cb, on_signal_deleted, on_net_deleted, on_signal_loaded,
                   status, label, sweep, watch_all)


# --------------------------------------------------------------------------- #
#  Right-click menu on a parameter (PARMmenu.xml)
# --------------------------------------------------------------------------- #

def _parms(kwargs):
    return [p for p in (kwargs.get("parms") or []) if p is not None]


def ctx_add(kwargs):
    ps = _parms(kwargs)
    return bool(ps) and core.signal_for(ps) is None and core.can_add(ps)


def ctx_has(kwargs):
    return core.signal_for(_parms(kwargs)) is not None


def ctx_active(kwargs):
    s = core.signal_for(_parms(kwargs))
    return s is not None and core.state(s) == "active"


def ctx_baked(kwargs):
    s = core.signal_for(_parms(kwargs))
    return s is not None and core.state(s) == "baked"


def _report(e):
    msg = "IK Signal: %s" % e
    try:
        hou.ui.displayMessage(msg, severity=hou.severityType.Warning, title="IK Signal")
    except Exception:
        print(msg)


def menu_add(kwargs):
    try:
        core.add(_parms(kwargs))
    except SignalError as e:
        _report(e)


def menu_edit(kwargs):
    s = core.signal_for(_parms(kwargs))
    if s is not None:
        open_window(s)


def menu_remove(kwargs):
    s = core.signal_for(_parms(kwargs))
    if s is not None:
        try:
            core.remove(s)
        except SignalError as e:
            _report(e)


def menu_bake(kwargs):
    s = core.signal_for(_parms(kwargs))
    if s is not None:
        try:
            core.bake(s)
        except SignalError as e:
            _report(e)


def menu_unbake(kwargs):
    s = core.signal_for(_parms(kwargs))
    if s is not None:
        try:
            core.unbake(s)
        except SignalError as e:
            _report(e)


def menu_goto_node(kwargs):
    s = core.signal_for(_parms(kwargs))
    if s is None:
        return
    s.setCurrent(True, clear_all_selected=True)
    try:
        pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
        if pane is not None:
            pane.setPwd(s.parent())
            pane.setCurrentNode(s)
            pane.homeToSelection()
    except Exception:
        pass


def open_window(sig=None):
    from . import ui
    ui.open_window(sig)


def reload():
    """Reload the modules after a deploy (close the IK Signal window first). The watch callbacks
    of the old code are taken off the targets and put back with the new code."""
    import importlib
    import sys
    from . import style, ui
    core.unwatch_all()
    for m in (vex, core, style, ui):
        importlib.reload(m)
    pkg = importlib.reload(sys.modules[__name__])
    pkg.core.watch_all()
