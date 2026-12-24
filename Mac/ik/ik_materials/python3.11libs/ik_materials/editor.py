"""The material editor window: a floating Houdini panel with a Network Editor (inside the material)
and a Parameters pane next to it. The two share a link group of their own, so they follow each
other and leave the main Network Editor where it is."""
import collections
import os
import time

import hou

from .qt import QtCore, QtWidgets
from . import scene, __version__

PANEL_NAME = "ik_materials_editor"
SIZE = (1200, 760)          # first-time window size, logical pixels
SPLIT = 0.68                # share of the width given to the network
MAX_SCALE = 100.0           # the Network Editor's default zoom-in limit (hou docs), times the UI
                            # scale in screen pixels per unit (passed as max_scale it would count
                            # without the UI scale: measured, the view came out twice as wide)
REVEAL_MS = 45              # a new window stays invisible this long after it is built: revealed
                            # at once it shows undrawn (measured: the content is there ~40 ms later)
LOG_BYTES = 512 * 1024      # past this size the log on disk is started anew (the old one kept as .1)

_GROUPS = ("Group9", "Group8", "Group7", "Group6", "Group5", "Group4", "Group3", "Group2")
_settings = QtCore.QSettings("ik", "ik_materials")
_watches = {}               # panel name -> _WindowWatch on its window
_held = []                  # Network Editors pinned while a material window is open
_building = [False]         # a material window is being built (it is not on screen yet)
# IK_MATERIALS_NO_FOLLOW_GUARD=1 turns the pinning below off
_guard_on = [os.environ.get("IK_MATERIALS_NO_FOLLOW_GUARD", "0") in ("", "0")]
_log = collections.deque(maxlen=300)            # what the editor window did, for debug_log()
_log_started = []


# ------------------------------------------------------------------ log

def log_path():
    """Optional diagnostic file in the user's Houdini profile."""
    return os.path.join(hou.homeHoudiniDirectory(), "ik_data", "materials", "logs", "editor.log")


def _note(text):
    now = time.time()
    line = "%s.%03d %s" % (time.strftime("%H:%M:%S", time.localtime(now)), int(now * 1000) % 1000, text)
    _log.append(line)
    if hou.getenv("IK_MATERIALS_LOG") != "1":
        return
    try:
        path = log_path()
        if not _log_started:
            _log_started.append(path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.isfile(path) and os.path.getsize(path) > LOG_BYTES:
                os.replace(path, path + ".1")
            line = "%s --- ik_materials %s, Houdini %s, pid %d\n%s" % (
                time.strftime("%Y-%m-%d"), __version__, hou.applicationVersionString(), os.getpid(), line)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass                    # the log is never a reason to fail


def debug_log():
    """The last things the editor window did (opening, pinning, closing), oldest first."""
    return list(_log)


# ------------------------------------------------------------------ the editor panels

def _floating_panels():
    # hou.ui, not the desktop: panels made with createFloatingPanel are not attached to the desktop
    # and Desktop.floatingPanels() does not list them
    return hou.ui.floatingPanels()


def _free_link_group():
    used = set()
    for tab in hou.ui.paneTabs():
        try:
            used.add(tab.linkGroup())
        except (hou.Error, AttributeError):
            pass
    for name in _GROUPS:
        group = getattr(hou.paneLinkType, name)
        if group not in used:
            return group
    return hou.paneLinkType.Group9


def _find(name):
    for panel in _floating_panels():
        try:
            if panel.name() == name and panel.paneTabOfType(hou.paneTabType.NetworkEditor) is not None:
                return panel
        except hou.Error:
            pass
    return None


def _new_name():
    names = set(p.name() for p in _floating_panels())
    i = 2
    while "%s_%d" % (PANEL_NAME, i) in names:
        i += 1
    return "%s_%d" % (PANEL_NAME, i)


def _editor_panels():
    panels = []
    for panel in _floating_panels():
        try:
            if panel.name().startswith(PANEL_NAME):
                panels.append(panel)
        except hou.Error:
            pass
    return panels


def open_editors():
    """The material windows that are on screen."""
    panels = []
    for panel in _editor_panels():
        try:
            window = panel.qtParentWindow()
            if window is not None and window.isVisible():
                panels.append(panel)
        except (hou.Error, RuntimeError):
            pass
    return panels


def _ptr(widget):
    try:
        import shiboken6
        return shiboken6.getCppPointer(widget)[0]
    except Exception:
        return id(widget)


# ------------------------------------------------------------------ the main Network Editor stays put
#
# A Network Editor linked as "Follow Selection" goes wherever another pane navigates and to
# whatever node becomes current: opening a material, a click or a Tab node inside the material
# window would take the main Network Editor into the material too. So from the moment a material
# window opens until the last one is closed, those editors are pinned (their pin is lit), and
# then they follow selection again from where they are.
#
# Up to 0.6.4 they were pinned only while a material window was the active window. Houdini takes
# the activation away for a moment more often than it looks (the window that a new pane shows and
# hides at once, menus, dialogs), and a node made or picked in such a moment still took the main
# Network Editor into the material.

def hold_followers():
    """Pin the "Follow Selection" Network Editors outside the material windows (see above)."""
    if not _guard_on[0]:
        return
    own = set()
    for panel in _editor_panels():
        try:
            own.update(tab.name() for tab in panel.paneTabs())
        except hou.Error:
            pass
    held = set()
    for tab in _held:
        try:
            held.add(tab.name())
        except hou.Error:
            pass
    added = []
    for tab in hou.ui.paneTabs():
        try:
            if tab.type() == hou.paneTabType.NetworkEditor and tab.name() not in own \
                    and tab.name() not in held and tab.linkGroup() == hou.paneLinkType.FollowSelection:
                tab.setPin(True)
                _held.append(tab)
                added.append("%s at %s" % (tab.name(), tab.pwd().path()))
        except hou.Error:
            pass
    if added:
        _remember_held()
        _note("hold %s" % added)
    if _held:
        _watchdog().start()


def release_followers():
    """Let the pinned editors follow selection again. Each is first sent to where it already is:
    that makes it the last place visited, and relinked it stays there instead of jumping to the
    node that became current meanwhile (inside the material)."""
    if _held:
        _note("release %s" % [_tab_text(t) for t in _held])
    while _held:
        tab = _held.pop()
        try:
            if tab.linkGroup() != hou.paneLinkType.Pinned:
                continue            # relinked by hand meanwhile: that stays
            pwd = tab.pwd()
            if pwd is not None:
                tab.setPwd(pwd)
            tab.setLinkGroup(hou.paneLinkType.FollowSelection)
        except hou.Error:
            pass
    _remember_held()


def _tab_text(tab):
    try:
        return "%s at %s" % (tab.name(), tab.pwd().path())
    except (hou.Error, AttributeError):
        return "(gone)"


def _remember_held():
    """The names of the pinned editors are kept in the settings: should Houdini go down or this code
    be reloaded while they are pinned, the next start lets them go (_recover)."""
    names = []
    for tab in _held:
        try:
            names.append(tab.name())
        except hou.Error:
            pass
    if names:
        _settings.setValue("held_editors", names)
    else:
        _settings.remove("held_editors")


def _release_unless_open():
    if _held and not _building[0] and not open_editors():
        release_followers()


_timer = []


def _watchdog():
    """A check twice a second while editors are held: once no material window is on screen, they
    are let go, whether or not the event of the last window going away has come."""
    if not _timer:
        timer = QtCore.QTimer()
        timer.setInterval(500)

        def check():
            try:
                if not _held:
                    timer.stop()
                elif not _building[0] and not open_editors():
                    _note("watchdog: no material window on screen")
                    release_followers()
                    timer.stop()
            except Exception as e:
                _note("watchdog error: %r" % e)
                timer.stop()
                release_followers()     # rather free than stuck
        timer.timeout.connect(check)
        _timer.append(timer)
    return _timer[0]


class _WindowWatch(QtCore.QObject):
    """On each material window. Remembers where the user put the main one and how big it is; a
    material window showing holds the main Network Editors, the last one going away lets them go."""

    def __init__(self, window, remember):
        QtCore.QObject.__init__(self, window)
        self.remember = remember

    def eventFilter(self, obj, ev):
        kind = ev.type()
        try:
            if kind in (QtCore.QEvent.Move, QtCore.QEvent.Resize):
                if self.remember and obj.isVisible():
                    g = obj.geometry()
                    if g.width() > 200 and g.height() > 150:
                        _settings.setValue("editor_geometry", [g.x(), g.y(), g.width(), g.height()])
            elif kind == QtCore.QEvent.Show:
                hold_followers()
            elif kind == QtCore.QEvent.Hide:
                _note("window hidden")
                QtCore.QTimer.singleShot(0, _release_unless_open)
        except Exception as e:
            _note("watch error: %r" % e)
        return False


def _watch(panel):
    """Put a _WindowWatch on the panel's window (once)."""
    try:
        name, window = panel.name(), panel.qtParentWindow()
    except (hou.Error, RuntimeError):
        return
    if window is None:
        return
    old = _watches.get(name)
    if old is not None:
        try:
            if _ptr(old.parent()) == _ptr(window):
                return
        except RuntimeError:
            pass
    watch = _WindowWatch(window, remember=name == PANEL_NAME)
    window.installEventFilter(watch)
    _watches[name] = watch


def _recover():
    """When this code starts (Houdini started, or the code was reloaded): editors that it left
    pinned are taken back into its care while a material window is open, or let go if none is."""
    if not hou.isUIAvailable():
        return
    names = _settings.value("held_editors") or []
    if isinstance(names, str):
        names = [names]
    if not names:
        return
    tabs = []
    for tab in hou.ui.paneTabs():
        try:
            if tab.name() in names and tab.type() == hou.paneTabType.NetworkEditor \
                    and tab.linkGroup() == hou.paneLinkType.Pinned:
                tabs.append(tab)
        except hou.Error:
            pass
    panels = open_editors()
    for panel in panels:
        _watch(panel)
    if not tabs:
        _remember_held()        # nothing of it is pinned any more: the record goes
        return
    _held.extend(tabs)
    if panels:
        _note("started: %s stay pinned, a material window is open" % [_tab_text(t) for t in tabs])
        _watchdog().start()
    else:
        _note("started: letting go of %s left pinned" % [_tab_text(t) for t in tabs])
        release_followers()


# ------------------------------------------------------------------ building the window

def _fit(rect, screen):
    """The rect moved (and if need be shrunk) into the screen's free area, room left above for the
    title bar. macOS does the same to a window that sticks out, and then it is not where it was
    asked to be (measured: a window remembered half below the screen opened 588 px higher)."""
    area = screen.availableGeometry()
    rect = QtCore.QRect(rect)
    rect.setWidth(min(rect.width(), area.width()))
    rect.setHeight(min(rect.height(), area.height() - 28 - 8))
    rect.moveLeft(max(area.left(), min(rect.left(), area.right() - rect.width())))
    rect.moveTop(max(area.top() + 28, min(rect.top(), area.bottom() - 8 - rect.height())))
    return rect


def _stored_geometry():
    """The remembered place of the main editor window, fitted into the screen that holds most of it."""
    value = _settings.value("editor_geometry")
    try:
        x, y, w, h = [int(v) for v in value]
    except (TypeError, ValueError):
        return None
    rect = QtCore.QRect(x, y, w, h)
    best, most = None, 0
    for screen in QtWidgets.QApplication.screens():
        part = screen.availableGeometry().intersected(rect)
        if part.width() * part.height() > most:
            best, most = screen, part.width() * part.height()
    return _fit(rect, best) if best is not None else None      # None: that monitor is gone


def _target_rect(remember):
    """Where the window's content goes, in Qt's screen coordinates: the remembered place of the
    main editor window, else the middle of Houdini's window (extra windows a little off it)."""
    rect = _stored_geometry() if remember else None
    if rect is not None:
        return rect
    rect = QtCore.QRect(0, 0, SIZE[0], SIZE[1])
    main = hou.qt.mainWindow()
    if main is not None:
        rect.moveCenter(main.frameGeometry().center())
        screen = main.screen()
    else:
        screen = QtWidgets.QApplication.primaryScreen()
        rect.moveCenter(screen.availableGeometry().center())
    if not remember:
        rect.translate(30, 30)
    return _fit(rect, screen)


class _HideOwnWindow(QtCore.QObject):
    """On the application while a material window is being built. Houdini draws the window as it
    is put together: the network alone, then the parameters next to it, then the material. The
    window is made fully transparent the moment it is about to show (the Show event comes before
    it reaches the screen) and revealed complete (_reveal).

    Only the panel's own window. Houdini shows windows of its own while a pane is built (measured:
    a 0x0 one that lives as long as the panel and a 307x20 one that shows and hides at once). Up
    to 0.6.4 every window shown meanwhile was made transparent and back, those included; the likely
    cause of other windows drawn with a wrong picture (the Tab menu)."""

    def __init__(self):
        QtCore.QObject.__init__(self)
        self.hidden = None          # pointer of the window made transparent

    def eventFilter(self, obj, ev):
        if self.hidden is None and ev.type() == QtCore.QEvent.Show and obj.isWidgetType() \
                and obj.isWindow() and obj.objectName() == "RE_Window" \
                and obj.width() > 200 and obj.height() > 150:
            obj.setWindowOpacity(0.0)
            self.hidden = _ptr(obj)
        return False


def _reveal(pointer):
    """Make the window that _HideOwnWindow made transparent visible again (that one only)."""
    for window in QtWidgets.QApplication.topLevelWidgets():
        try:
            if _ptr(window) == pointer:
                if window.windowOpacity() < 1.0:
                    window.setWindowOpacity(1.0)
                return
        except RuntimeError:
            pass


def _open_panel(rect):
    """A floating panel with one Network Editor, to be opened straight at rect.

    The window must be born where it stays: opened at Houdini's default place and moved
    afterwards it visibly appears, vanishes and reappears (and a move made through Qt does not
    last: Houdini puts the window back). Houdini wants the position as x from the left and the y
    of the content's bottom edge counted up from the bottom of the primary screen, and the size
    in device pixels. "Immediate": the window is put on screen inside the call. Without it Houdini
    opens it later, at the first call that needs it, and on a second monitor it lands off the mark
    (measured: 584 px too high) and stays there."""
    screen = QtWidgets.QApplication.screenAt(rect.center()) or QtWidgets.QApplication.primaryScreen()
    ratio = screen.devicePixelRatio()
    height = QtWidgets.QApplication.primaryScreen().geometry().height()
    position = (rect.x(), height - (rect.y() + rect.height()))
    size = (int(rect.width() * ratio), int(rect.height() * ratio))
    return hou.ui.curDesktop().createFloatingPanel(hou.paneTabType.NetworkEditor, position, size, None, True)


def _nudge(panel, rect):
    """'Near this position', says Houdini: if the window landed off the mark, move it the rest of
    the way, through Houdini (it is not revealed yet, so the move is not seen)."""
    window = panel.qtParentWindow()
    if window is None:
        return
    got = window.geometry()
    dx, dy = rect.x() - got.x(), rect.y() - got.y()
    if abs(dx) > 2 or abs(dy) > 2:
        x, y = panel.position()
        panel.setPosition((int(round(x + dx)), int(round(y - dy))))     # ints, or Houdini refuses
        _note("nudged by %d, %d" % (dx, dy))


def _create(name, material):
    """Build a material window showing the material. Returns the panel and the pointer of the
    window made transparent meanwhile (None if none was)."""
    rect = _target_rect(name == PANEL_NAME)
    app = QtWidgets.QApplication.instance()
    hider = _HideOwnWindow()
    app.installEventFilter(hider)
    _building[0] = True
    try:
        panel = _open_panel(rect)
        _nudge(panel, rect)
        panel.setName(name)
        net = panel.paneTabOfType(hou.paneTabType.NetworkEditor)
        group = _free_link_group()
        net.setLinkGroup(group)
        pane = net.pane()
        parms = pane.splitHorizontally().tabs()[0].setType(hou.paneTabType.Parm)
        parms.setLinkGroup(group)
        pane.setSplitFraction(SPLIT)
        _show_material(panel, material)
    except Exception:
        if hider.hidden is not None:
            _reveal(hider.hidden)       # never leave a half-built window invisible
        raise
    finally:
        _building[0] = False
        app.removeEventFilter(hider)
    window = panel.qtParentWindow()
    if hider.hidden is not None and (window is None or _ptr(window) != hider.hidden):
        _note("made transparent a window that is not the panel's: revealed at once")
        _reveal(hider.hidden)
        hider.hidden = None
    if window is not None:
        g = window.geometry()
        _note("built %s at %s (wanted %s)%s" % (name, [g.x(), g.y(), g.width(), g.height()],
                                                 [rect.x(), rect.y(), rect.width(), rect.height()],
                                                 "" if hider.hidden is not None else ", not hidden while built"))
    return panel, hider.hidden


def _main_shader(material):
    """The node wired into the material output's Surface (what you want the parameters of)."""
    for child in material.children():
        if child.type().name() == scene.OUTPUT_TYPE:
            return child.input(0) or child
    return None


def _show_material(panel, material):
    """Take the window's network into the material, its shader current (its parameters shown).
    The main Network Editors are pinned by then (hold_followers), or they would follow."""
    net = panel.paneTabOfType(hou.paneTabType.NetworkEditor)
    net.setPwd(material)
    shader = _main_shader(material)
    if shader is not None:
        net.setCurrentNode(shader)
    net.requestZoomReset()


def open_material(material, new_window=False):
    """Show the material in the editor window (one shared window, or a new one of its own)."""
    _note("open %s%s" % (material.path(), " (new window)" if new_window else ""))
    started = time.time()
    hold_followers()            # before anything navigates
    panel = None if new_window else _find(PANEL_NAME)
    if panel is not None:
        try:
            window = panel.qtParentWindow()
            if window is None or not window.isVisible():
                # a window off screen is not shown again: Houdini does not redraw one shown that way
                # (it kept the picture of the previous material, 0.4.0 - 0.6.3). A new one instead.
                _note("closing a material window that is off screen")
                panel.close()
                panel = None
            else:
                _show_material(panel, material)
        except hou.ObjectWasDeleted:
            panel = None        # Houdini was closing that window itself (its panes died under us)
    created = panel is None
    if created:
        panel, hidden = _create(_new_name() if new_window else PANEL_NAME, material)
        if hidden is not None:
            # revealed a moment later, once Houdini has drawn the finished layout
            QtCore.QTimer.singleShot(REVEAL_MS, lambda: _reveal(hidden))
    _watch(panel)
    window = panel.qtParentWindow()
    if window is not None:
        window.raise_()
        window.activateWindow()
    _note("opened in %.0f ms (%s)" % ((time.time() - started) * 1000.0, "new window" if created else "shown"))
    return panel


def main_network_editor():
    """The Network Editor of the main window (the one showing, if there are several)."""
    tabs = [tab for tab in hou.ui.paneTabs()
            if tab.type() == hou.paneTabType.NetworkEditor and not tab.isFloating()]
    showing = [tab for tab in tabs if tab.isCurrentTab()]
    return (showing or tabs or [None])[0]


def go_to(nodes):
    """Take the main Network Editor to the nodes: into their network, the nodes selected and in
    the middle of the view (the zoom stays, unless it is so far out or in that they would be lost)."""
    nodes = [n for n in nodes if scene.alive(n)]
    if not nodes:
        return None
    net = main_network_editor()
    if net is None:
        raise hou.OperationFailed("there is no Network View in the main window")
    if not net.isCurrentTab():
        net.setIsCurrentTab()
    net.setPwd(nodes[0].parent())
    nodes[0].setCurrent(True, clear_all_selected=True)
    for node in nodes[1:]:
        node.setSelected(True)
    box = hou.BoundingRect(nodes[0].position(), nodes[0].position() + nodes[0].size())
    for node in nodes[1:]:
        box.enlargeToContain(hou.BoundingRect(node.position(), node.position() + node.size()))
    view = net.visibleBounds().size()
    aspect = view[1] / view[0] if view[0] and view[1] else 1.0
    width = min(max(view[0], box.size()[0] + 8.0, 14.0), max(box.size()[0] + 8.0, 40.0))
    height = width * aspect
    if height < box.size()[1] + 4.0:
        # a low, wide pane: the nodes need more height, and the width follows the pane's shape
        # (asked for another shape, Houdini widens the view itself and the nodes slide off the mark)
        height = box.size()[1] + 4.0
        width = height / aspect
    center = box.center()
    # With the parameter dialog open inside the editor (P) the right part of the view is covered,
    # and how much is not something Houdini tells: aim at the left part then, not at the middle.
    # Houdini zooms in no further than MAX_SCALE (times its UI scale) screen pixels per network
    # unit, and when asked to it widens the view on its next redraw, keeping the middle: the nodes
    # slide off the mark (measured on a wide pane: asked 14 wide, shown 20, at 200 pixels per unit
    # with UI scale 2). So the width starts at that limit.
    try:
        pixels = net.screenBounds().size()[0]
        ui_scale = hou.ui.globalScaleFactor() or 1.0
    except (hou.Error, AttributeError):
        pixels, ui_scale = 0.0, 1.0
    if pixels > 0 and width < pixels / (MAX_SCALE * ui_scale):
        width = pixels / (MAX_SCALE * ui_scale)
        height = width * aspect
    share = 0.22 if net.getPref("showparmdialog") == "1" else 0.5
    net.setVisibleBounds(hou.BoundingRect(center[0] - width * share, center[1] - height / 2.0,
                                          center[0] + width * (1.0 - share), center[1] + height / 2.0))
    return net


try:
    _recover()
except Exception as _e:
    _note("recover error: %r" % _e)
