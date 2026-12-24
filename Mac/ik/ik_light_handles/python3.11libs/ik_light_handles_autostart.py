"""Auto-enter RS area light handle state when selecting a matching OBJ light."""

import time

import hou


STATE_NAME = "ik::light_handles"
WIDTH_PARM = "areasize1"
HEIGHT_PARM = "areasize2"
POLL_SECONDS = 0.25

_installed = False
_last_tick = 0.0
_last_target_path = None


def _is_supported_light(node):
    if node is None:
        return False
    try:
        if node.type().category() != hou.objNodeTypeCategory():
            return False
        return node.parm(WIDTH_PARM) is not None and node.parm(HEIGHT_PARM) is not None
    except hou.ObjectWasDeleted:
        return False


def _target_from_selection():
    supported = [node for node in hou.selectedNodes() if _is_supported_light(node)]
    if not supported:
        return None
    # Prefer the light that is already the current node. With several lights
    # selected at once this keeps the target stable instead of re-picking "the
    # first selected" every poll -- re-selecting a different light each tick is
    # what makes the current flag oscillate back and forth between them.
    for node in supported:
        try:
            if node.isCurrent():
                return node
        except Exception:
            pass
    return supported[0]


def _scene_viewers():
    """Scene viewers that are visible (the current tab of their pane)."""
    try:
        return [
            pane for pane in hou.ui.paneTabs()
            if pane.type() == hou.paneTabType.SceneViewer and pane.isCurrentTab()
        ]
    except Exception:
        return []


def _pick_viewer(viewers):
    """The viewer under the cursor, else the first visible one."""
    try:
        under = hou.ui.paneTabUnderCursor()
    except Exception:
        under = None
    for pane in viewers:
        if under is not None and pane == under:
            return pane
    return viewers[0] if viewers else None


def _shows_objects(scene_viewer):
    """True at object level; never pull the user out of a SOP or LOP network."""
    try:
        return scene_viewer.pwd().childTypeCategory() == hou.objNodeTypeCategory()
    except Exception:
        return False


def _current_state(scene_viewer):
    try:
        return scene_viewer.currentState()
    except Exception:
        return ""


def _enter_state(scene_viewer, node):
    try:
        # Only touch the current flag when it actually needs changing. Calling
        # setCurrent every tick re-selects the node and reshuffles the selection
        # order, which is what drove the back-and-forth toggling.
        if not node.isCurrent():
            node.setCurrent(True, clear_all_selected=False)
    except Exception:
        pass

    if _current_state(scene_viewer) == STATE_NAME:
        return

    try:
        scene_viewer.setCurrentState(STATE_NAME)
    except Exception as exc:
        print("IK Light Handles: could not enter viewer state:", exc)


def _tick():
    global _last_tick, _last_target_path

    now = time.time()
    if now - _last_tick < POLL_SECONDS:
        return
    _last_tick = now

    target = _target_from_selection()
    target_path = target.path() if target is not None else None

    if target_path == _last_target_path:
        return
    _last_target_path = target_path

    if target is None:
        return

    viewer = _pick_viewer(_scene_viewers())
    if viewer is None or not _shows_objects(viewer):
        return

    _enter_state(viewer, target)


def install():
    """Called once per session from python3.11libs/uiready.py."""
    global _installed
    if _installed or not hou.isUIAvailable():
        return
    try:
        hou.ui.addEventLoopCallback(_tick)
        _installed = True
    except Exception as exc:
        print("IK Light Handles: could not install auto-select hook:", exc)
