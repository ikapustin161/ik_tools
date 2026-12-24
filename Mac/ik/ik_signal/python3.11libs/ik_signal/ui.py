"""IK Signal window: the scene's signals, a graph of the selected one, and Houdini's own parameter
editor for it on the right (hou.qt.ParmDialog inside the panel). Opened by Add Signal / Edit Signal or
Open IK Signal in the right-click menu of a parameter, or as a pane tab (Python Panel > IK Signal).

Nothing here changes the current node or the selection: a Parameter pane tab would (even pinned,
setCurrentNode / setPwd make the node current and the Network Editor dives into the CHOP network),
ParmDialog.setNode does not.
"""
import hou

from . import core, style, vex
from .qt import QtCore, QtGui, QtWidgets, Qt

INTERFACE = "ik_signal"          # name of the Python Panel interface (python_panels/ik_signal.pypanel)
_panels = []                     # live SignalPanel widgets


# --------------------------------------------------------------------------- #
#  Opening the window
# --------------------------------------------------------------------------- #

def _python_tab():
    try:
        for t in hou.ui.paneTabs():
            if t.type() == hou.paneTabType.PythonPanel:
                iface = t.activeInterface()
                if iface is not None and iface.name() == INTERFACE:
                    return t
    except Exception:
        pass
    return None


def _create_window():
    desk = hou.ui.curDesktop()
    try:
        scale = float(hou.ui.globalScaleFactor()) or 1.0
    except Exception:
        scale = 1.0
    # python_panel_interface takes the interface name (a hou.PythonPanelInterface is refused);
    # the size is divided by Houdini's UI scale (2 on a big monitor), so multiply it here.
    panel = desk.createFloatingPanel(hou.paneTabType.PythonPanel,
                                     size=(int(WINDOW_SIZE[0] * scale), int(WINDOW_SIZE[1] * scale)),
                                     python_panel_interface=INTERFACE, immediate=True)
    panel.setName("IK Signal")
    tab = panel.paneTabs()[0]
    try:
        tab.showToolbar(False)
        tab.pane().setShowPaneTabs(False)
    except Exception:
        pass
    # macOS places a new window after it is shown: center it on the next events and once more a bit later
    for ms in (0, 250):
        QtCore.QTimer.singleShot(ms, lambda: _center(tab))
    return tab


WINDOW_SIZE = (1100, 760)       # Qt points


def _center(tab):
    """Center the new window over Houdini's main window (once it is a real window)."""
    try:
        win = tab.activeInterfaceRootWidget().window()
        if win.width() < WINDOW_SIZE[0] * 0.8:
            win.resize(*WINDOW_SIZE)
        main = hou.qt.mainWindow().geometry()
        win.move(main.center().x() - win.width() // 2, main.center().y() - win.height() // 2)
    except Exception:
        pass


def open_window(sig=None):
    """Show the IK Signal window (create it if needed) with `sig` selected."""
    tab = _python_tab()
    if tab is None:
        tab = _create_window()
    try:
        root = tab.activeInterfaceRootWidget()
        if root is not None:
            win = root.window()
            win.raise_()
            win.activateWindow()
    except Exception:
        pass
    for p in list(_panels):
        p.refresh()
        if sig is not None:
            p.select(sig)


# --------------------------------------------------------------------------- #
#  Data of a signal for the graph
# --------------------------------------------------------------------------- #

def _sync_range(lay):
    """Houdini does not recook a clip when $FSTART/$FEND change: set the expressions again when
    the timeline moved (no undo step)."""
    a, b = hou.playbar.frameRange()
    try:
        # the parm already evaluates to the new range; the cooked clip is what goes stale
        rate = lay.sampleRate()
        s0, s1 = lay.sampleRange()
        f0, f1 = hou.timeToFrame(s0 / rate), hou.timeToFrame(s1 / rate)
        if abs(f0 - a) > 1e-3 or abs(f1 - b) > 1e-3:
            with hou.undos.disabler():
                lay.parm("vex_start").setExpression("$FSTART", hou.exprLanguage.Hscript)
                lay.parm("vex_end").setExpression("$FEND", hou.exprLanguage.Hscript)
    except Exception:
        pass


def signal_data(sig):
    """(frames, finals, layers) over the timeline from the LAYERS node: finals = [values per
    component] (what the parameter gets), layers = {(layer, c): values} with layer 0 = Base,
    1.. = modifiers, all in the units of the parameter."""
    lay = sig.node(core.LAYERS_NODE)
    if lay is None:
        return _data_from_parms(sig)
    _sync_range(lay)
    tracks = lay.tracks()
    if not tracks:
        return [], [], {}
    rate = lay.sampleRate()
    s0 = lay.sampleRange()[0]
    finals, layers = {}, {}
    for t in tracks:
        name = t.name()
        try:
            k, c = name.split("_")
            if k == "F":
                finals[int(c)] = list(t.allSamples())
            elif core.state(sig) == "active":
                layers[(int(k[1:]), int(c))] = list(t.allSamples())
        except ValueError:
            continue
    finals = [finals[c] for c in sorted(finals)]
    if not finals:
        return [], [], {}
    frames = [hou.timeToFrame((s0 + i) / rate) for i in range(len(finals[0]))]
    return frames, finals, layers


def _data_from_parms(sig):
    """No LAYERS node (deleted by hand): evaluate the target parameters over the timeline."""
    parms = [p for p in core.target_parms(sig) if p is not None]
    if not parms:
        return [], [], {}
    a, b = hou.playbar.frameRange()
    frames = list(range(int(a), int(b) + 1))
    return frames, [[p.evalAtFrame(f) for f in frames] for p in parms], {}


# --------------------------------------------------------------------------- #
#  Graph
# --------------------------------------------------------------------------- #

class GraphView(QtWidgets.QWidget):
    """Final value of every component over the frame range, the Base and each modifier as faint
    lines, and the current frame. Click or drag to change the frame.

    Playback calls set_frame() every frame, so the curves, grid and labels are drawn once into a
    pixmap (rebuilt only when the data or the size changes) and a frame only blits it and draws the
    playhead, the dots and the values on top (a full redraw cost ~40 ms on a Retina screen and
    dragged playback down to 15 fps)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(150)
        self.setMouseTracking(False)
        self.frames, self.finals, self.layers = [], [], {}
        self.names = []
        self.frame = 1.0
        self.empty_text = "Right-click a parameter > IK Signal > Add Signal"
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self._static = None          # QPixmap with everything but the current frame
        self._geo = None             # (plot rect, f0, f1, lo, hi) of the cached picture
        self.static_builds = 0       # how many times the picture was rebuilt (tests)

    def set_data(self, frames, finals, layers, names):
        self.frames, self.finals, self.layers, self.names = frames, finals, layers, names
        self._static = None
        self.update()

    def clear(self, text=None):
        self.frames, self.finals, self.layers, self.names = [], [], {}, []
        if text is not None:
            self.empty_text = text
        self._static = None
        self.update()

    def set_frame(self, frame):
        if frame == self.frame:
            return
        old = self.frame
        self.frame = frame
        if self._static is None or self._geo is None:
            self.update()
            return
        # only what moves: the values line on top and narrow bands at the old and new playhead
        r = self._geo[0]
        fm = self.fontMetrics()
        region = QtGui.QRegion(0, 0, self.width(), int(r.top()) + 1)
        for f in (old, frame):
            x = int(self._x_of(f))
            region += QtGui.QRegion(x - 5, int(r.top()) - 4, 11, int(r.height()) + 9)
        self.update(region)

    def _x_of(self, frame):
        r, f0, f1, lo, hi = self._geo
        fr = min(max(frame, f0), f1)
        return r.left() + (fr - f0) / max(f1 - f0, 1e-6) * r.width()

    def resizeEvent(self, event):
        self._static = None
        super().resizeEvent(event)

    def _colors(self):
        if len(self.finals) == 1:
            return [QtGui.QColor(*style.SINGLE_RGB)]
        return [QtGui.QColor(*style.COMPONENT_RGB[i % 4]) for i in range(len(self.finals))]

    def _plot_rect(self):
        fm = self.fontMetrics()
        left = fm.horizontalAdvance("-000.00") + 10
        right = fm.horizontalAdvance("0000") / 2.0 + 8
        return QtCore.QRectF(left, fm.height() + 10, self.width() - left - right,
                             self.height() - 2 * fm.height() - 16)

    def _layer_component(self):
        """Layers are drawn for one component only (the one that moves most), to keep it readable."""
        ranges = [_span(c) for c in self.finals]
        return ranges.index(max(ranges)) if ranges else 0

    def _y_range(self):
        lc = self._layer_component()
        vals = [v for c in self.finals for v in c if v == v]
        vals += [v for (k, c), vs in self.layers.items() if c == lc for v in vs if v == v]
        if not vals:
            return -1.0, 1.0
        lo, hi = min(vals), max(vals)
        if hi - lo < 1e-9:
            pad = max(abs(hi) * 0.5, 0.5)
            return lo - pad, hi + pad
        pad = (hi - lo) * 0.08
        return lo - pad, hi + pad

    def _mappers(self):
        r, f0, f1, lo, hi = self._geo
        span_f = max(f1 - f0, 1e-6)
        return (lambda f: r.left() + (f - f0) / span_f * r.width(),
                lambda v: r.bottom() - (v - lo) / (hi - lo) * r.height())

    def _build_static(self):
        dpr = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 1.0
        pix = QtGui.QPixmap(max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)))
        pix.setDevicePixelRatio(dpr)
        pal = self.palette()
        pix.fill(pal.color(QtGui.QPalette.Base))
        r = self._plot_rect()
        f0, f1 = self.frames[0], self.frames[-1]
        lo, hi = self._y_range()
        self._geo = (r, f0, f1, lo, hi)
        X, Y = self._mappers()
        span_f = max(f1 - f0, 1e-6)
        p = QtGui.QPainter(pix)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setFont(self.font())
        fm = self.fontMetrics()
        text = QtGui.QColor(pal.color(QtGui.QPalette.Text))
        muted = QtGui.QColor(text)
        muted.setAlpha(140)
        grid = QtGui.QColor(text)
        grid.setAlpha(28)
        p.setPen(QtGui.QPen(grid, 1))
        for i in range(5):
            y = Y(lo + (hi - lo) * i / 4.0)
            p.drawLine(QtCore.QPointF(r.left(), y), QtCore.QPointF(r.right(), y))
        p.setPen(muted)
        for i in range(5):
            v = lo + (hi - lo) * i / 4.0
            p.drawText(QtCore.QRectF(0, Y(v) - fm.height() / 2.0, r.left() - 6, fm.height()),
                       Qt.AlignRight | Qt.AlignVCenter, "%.3g" % v)
        step = _nice_step(span_f, max(2, int(r.width() / 70)))
        f = step * int(f0 // step)
        while f <= f1:
            if f >= f0:
                x = X(f)
                p.setPen(QtGui.QPen(grid, 1))
                p.drawLine(QtCore.QPointF(x, r.top()), QtCore.QPointF(x, r.bottom()))
                p.setPen(muted)
                p.drawText(QtCore.QRectF(x - 30, r.bottom() + 3, 60, fm.height()), Qt.AlignHCenter, "%g" % f)
            f += step
        colors = self._colors()
        lc = self._layer_component()
        for (k, c), vals in sorted(self.layers.items()):
            if c != lc:
                continue
            col = QtGui.QColor(colors[c % len(colors)])
            col.setAlpha(110 if k == 0 else 70)      # Base a bit stronger than the modifiers
            p.setPen(QtGui.QPen(col, 1))
            p.drawPolyline(_poly(self.frames, vals, X, Y))
        for c, vals in enumerate(self.finals):
            p.setPen(QtGui.QPen(colors[c], 1.6))
            p.drawPolyline(_poly(self.frames, vals, X, Y))
        p.end()
        self.static_builds += 1
        return pix

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        pal = self.palette()
        if not self.frames or not self.finals:
            p.fillRect(self.rect(), pal.color(QtGui.QPalette.Base))
            muted = QtGui.QColor(pal.color(QtGui.QPalette.Text))
            muted.setAlpha(140)
            p.setPen(muted)
            p.drawText(self.rect(), Qt.AlignCenter, self.empty_text)
            return
        if self._static is None:
            self._static = self._build_static()
        p.drawPixmap(0, 0, self._static)
        # the current frame on top
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        r, f0, f1, lo, hi = self._geo
        X, Y = self._mappers()
        fr = min(max(self.frame, f0), f1)
        x = X(fr)
        p.setPen(QtGui.QPen(style.accent(), 1.2))
        p.drawLine(QtCore.QPointF(x, r.top()), QtCore.QPointF(x, r.bottom()))
        n = len(self.frames)
        idx = min(n - 1, max(0, int(round((fr - f0) / max(f1 - f0, 1e-6) * (n - 1)))))
        colors = self._colors()
        parts = ["f %g" % self.frame]
        p.setPen(Qt.NoPen)
        for c, vals in enumerate(self.finals):
            v = vals[idx]
            if v == v:
                p.setBrush(colors[c])
                p.drawEllipse(QtCore.QPointF(x, Y(v)), 3, 3)
            nm = self.names[c] if c < len(self.names) else str(c)
            parts.append("%s %.4g" % (nm, v))
        muted = QtGui.QColor(pal.color(QtGui.QPalette.Text))
        muted.setAlpha(140)
        p.setPen(muted)
        fm = self.fontMetrics()
        p.drawText(QtCore.QRectF(r.left(), 2, r.width(), fm.height() + 4), Qt.AlignLeft | Qt.AlignVCenter,
                   "   ".join(parts))

    def _frame_at(self, x):
        r = self._plot_rect()
        if not self.frames:
            return None
        f0, f1 = self.frames[0], self.frames[-1]
        t = min(max((x - r.left()) / max(r.width(), 1.0), 0.0), 1.0)
        return round(f0 + t * (f1 - f0))

    def mousePressEvent(self, event):
        self._scrub(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._scrub(event)

    def _scrub(self, event):
        f = self._frame_at(event.position().x() if hasattr(event, "position") else event.x())
        if f is not None:
            try:
                hou.setFrame(f)
            except Exception:
                pass
            self.set_frame(f)


def _span(vals):
    vals = [v for v in vals if v == v]
    return (max(vals) - min(vals)) if vals else 0.0


def _poly(frames, vals, X, Y):
    return QtGui.QPolygonF([QtCore.QPointF(X(f), Y(v)) for f, v in zip(frames, vals)])


def _nice_step(span, n):
    raw = span / float(n)
    mag = 10 ** int(_floor_log10(raw))
    for m in (1, 2, 5, 10):
        if m * mag >= raw:
            return m * mag
    return 10 * mag


def _floor_log10(x):
    import math
    return math.floor(math.log10(max(x, 1e-9)))


# --------------------------------------------------------------------------- #
#  The panel
# --------------------------------------------------------------------------- #

class SignalPanel(QtWidgets.QWidget):

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sig = None
        self._sig_cb = None
        self._nets = {}            # sessionId -> signal network we listen to
        self._muted = QtGui.QColor(style.theme_color("TextColorDisabled", "#8a8a8a"))
        self.setStyleSheet(style.houdini_style_sheet() + style.panel_style() + style.menu_style())

        outer = QtWidgets.QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.hsplit = QtWidgets.QSplitter(Qt.Horizontal)
        self.hsplit.setChildrenCollapsible(False)
        outer.addWidget(self.hsplit)
        left = QtWidgets.QWidget()
        self.hsplit.addWidget(left)
        self.parm_stack = QtWidgets.QStackedWidget()
        self.parm_hint = QtWidgets.QLabel("Select a signal", objectName="muted")
        self.parm_hint.setAlignment(Qt.AlignCenter)
        self.parm_stack.addWidget(self.parm_hint)
        self.parm_dialog = None
        self.hsplit.addWidget(self.parm_stack)
        self.hsplit.setSizes([440, 660])

        lay = QtWidgets.QVBoxLayout(left)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        self.counts = QtWidgets.QLabel("", objectName="counts")
        lay.addWidget(self.counts)

        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QtCore.QSize(10, 10))
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.header().setStretchLastSection(True)
        self.tree.currentItemChanged.connect(self._on_current)
        self.tree.customContextMenuRequested.connect(self._context_menu)

        self.graph = GraphView()
        split = QtWidgets.QSplitter(Qt.Vertical)
        split.addWidget(self.tree)
        split.addWidget(self.graph)
        split.setChildrenCollapsible(False)
        split.setSizes([230, 400])
        lay.addWidget(split, 1)

        bar = QtWidgets.QHBoxLayout()
        self.add_btn = QtWidgets.QPushButton("Add Modifier")
        menu = QtWidgets.QMenu(self.add_btn)
        for i, lab in enumerate(vex.MOD_LABELS):
            menu.addAction(lab, lambda i=i: self._add_modifier(i))
        self.add_btn.setMenu(menu)
        self.bake_btn = QtWidgets.QPushButton("Convert to Keyframes")
        self.bake_btn.clicked.connect(self._bake_toggle)
        self.remove_btn = QtWidgets.QPushButton("Remove")
        self.remove_btn.clicked.connect(self._remove)
        self.goto_btn = QtWidgets.QPushButton("Go to Target")
        self.goto_btn.clicked.connect(self._goto_target)
        for b in (self.add_btn, self.bake_btn, self.remove_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        bar.addWidget(self.goto_btn)
        lay.addLayout(bar)

        self._graph_timer = QtCore.QTimer(self, singleShot=True, interval=60)
        self._graph_timer.timeout.connect(self._reload_graph)
        self._list_timer = QtCore.QTimer(self, singleShot=True, interval=120)
        self._list_timer.timeout.connect(self.refresh)


        self._registered = []      # (remove function) for each Houdini callback we added
        # No playbar callback: Houdini calls Python callbacks synchronously on every frame of
        # playback, and even an empty one costs a few fps. The frame and range are polled instead.
        try:
            hou.hipFile.addEventCallback(self._on_hip)
            self._registered.append((hou.hipFile.removeEventCallback, self._on_hip))
        except Exception:
            pass
        self._last_range = None
        self._poll_timer = QtCore.QTimer(self, interval=self.POLL_MS)
        self._poll_timer.timeout.connect(self._poll_frame)
        self._poll_timer.start()
        self._obj = None
        self._attach_obj()
        self._editor_sid = None      # node the parameter editor showed before core detached it
        self._editor_scroll = None
        core.add_editor(self._editor)
        _panels.append(self)
        self.refresh()

    # ---- lifetime -------------------------------------------------------- #

    def shutdown(self):
        if self in _panels:
            _panels.remove(self)
        core.remove_editor(self._editor)
        try:
            # A pending refresh would subscribe the closed panel to node events again.
            self._list_timer.stop()
            self._graph_timer.stop()
            self._poll_timer.stop()
        except Exception:
            pass
        self._detach_sig()
        self._detach_net()
        self._detach_obj()
        for remove, fn in self._registered:
            try:
                remove(fn)
            except Exception:
                pass
        self._registered = []

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    # ---- Houdini events --------------------------------------------------- #

    POLL_MS = 66      # the graph follows Houdini's frame and range at ~15 Hz

    def _poll_frame(self):
        """Follow the current frame and the timeline range while the panel is visible. Polling
        instead of a playbar callback: a Python playbar callback slows Houdini's playback, and a
        repaint of this window on every frame cost ~10 fps on macOS (61 -> 52 fps)."""
        if not self.isVisible():
            return
        try:
            f = hou.frame()
            rng = tuple(hou.playbar.frameRange())
        except Exception:
            return
        if rng != self._last_range:
            if self._last_range is not None:
                self._graph_timer.start()
            self._last_range = rng
        self.graph.set_frame(f)

    def _on_hip(self, event_type):
        if event_type in (hou.hipFileEventType.AfterLoad, hou.hipFileEventType.AfterClear,
                          hou.hipFileEventType.AfterMerge):
            self._sig = None
            self._sig_cb = None
            self._nets = {}
            self._attach_obj()
            self._list_timer.start()

    def _on_sig_event(self, event_type, **kwargs):
        if event_type == hou.nodeEventType.BeingDeleted:
            self._sig_cb = None
            self._sig = None
            self._drop_parm_dialog()
            self._list_timer.start()
            return
        self._graph_timer.start()
        self._update_current_item()

    def _on_net_event(self, event_type, **kwargs):
        if event_type == hou.nodeEventType.BeingDeleted:
            try:
                self._nets.pop(kwargs["node"].sessionId(), None)
            except Exception:
                self._nets = {}
        self._list_timer.start()

    def _detach_sig(self):
        if self._sig is not None and self._sig_cb is not None:
            try:
                self._sig.removeEventCallback((hou.nodeEventType.ParmTupleChanged, hou.nodeEventType.NameChanged,
                                               hou.nodeEventType.BeingDeleted), self._sig_cb)
            except Exception:
                pass
        self._sig_cb = None

    _NET_EVENTS = (hou.nodeEventType.ChildCreated, hou.nodeEventType.ChildDeleted,
                   hou.nodeEventType.BeingDeleted)
    _OBJ_EVENTS = (hou.nodeEventType.ChildCreated, hou.nodeEventType.ChildDeleted)

    def _attach_obj(self):
        """A signal network can appear at any time (first Add Signal, undo, File > Merge, paste):
        watch /obj for new or deleted CHOP networks."""
        self._detach_obj()
        obj = hou.node("/obj")
        if obj is not None:
            obj.addEventCallback(self._OBJ_EVENTS, self._on_obj_event)
            self._obj = obj

    def _detach_obj(self):
        if self._obj is not None:
            try:
                self._obj.removeEventCallback(self._OBJ_EVENTS, self._on_obj_event)
            except Exception:
                pass
        self._obj = None

    def _on_obj_event(self, event_type, **kwargs):
        child = kwargs.get("child_node")
        try:
            if child is not None and child.type().name() != "chopnet":
                return
        except hou.ObjectWasDeleted:
            pass
        self._list_timer.start()

    def _detach_net(self):
        for net in list(self._nets.values()):
            try:
                net.removeEventCallback(self._NET_EVENTS, self._on_net_event)
            except Exception:
                pass
        self._nets = {}

    def _attach_net(self):
        """Listen to every signal network (several after File > Merge)."""
        for net in core.nets():
            sid = net.sessionId()
            if sid in self._nets:
                continue
            net.addEventCallback(self._NET_EVENTS, self._on_net_event)
            self._nets[sid] = net

    # ---- list ------------------------------------------------------------- #

    def refresh(self):
        try:
            self._attach_net()
            core.watch_all()
            sigs = sorted(core.signals(), key=lambda s: core.label(s).lower())
        except hou.ObjectWasDeleted:
            sigs = []
        keep = self._sig.path() if self._sig is not None and _alive(self._sig) else None
        self.tree.blockSignals(True)
        self.tree.clear()
        counts = {}
        select = None
        for s in sigs:
            st = core.status(s)
            counts[st] = counts.get(st, 0) + 1
            it = QtWidgets.QTreeWidgetItem([core.label(s), ", ".join(core.modifier_names(s))])
            it.setIcon(0, style.dot_icon(style.STATUS_LEVEL.get(st, "grey")))
            it.setData(0, Qt.UserRole, s.path())
            it.setToolTip(0, "%s\n%s" % (s.path(), _status_text(st)))
            it.setForeground(1, QtGui.QBrush(self._muted))
            self.tree.addTopLevelItem(it)
            if s.path() == keep:
                select = it
        self.tree.resizeColumnToContents(0)
        self.tree.blockSignals(False)
        parts = ["signals: %d" % len(sigs)]
        for st in ("off", "baked", "broken"):
            if counts.get(st):
                parts.append("%s: %d" % (st, counts[st]))
        self.counts.setText("   ".join(parts))
        if select is None and self.tree.topLevelItemCount():
            select = self.tree.topLevelItem(0)
        if select is not None:
            self.tree.setCurrentItem(select)
            self._on_current(select, None)
        else:
            self._set_signal(None)

    def select(self, sig):
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it.data(0, Qt.UserRole) == sig.path():
                self.tree.setCurrentItem(it)
                return

    def _update_current_item(self):
        it = self.tree.currentItem()
        if it is None or self._sig is None or not _alive(self._sig):
            return
        st = core.status(self._sig)
        it.setText(0, core.label(self._sig))
        it.setText(1, ", ".join(core.modifier_names(self._sig)))
        it.setIcon(0, style.dot_icon(style.STATUS_LEVEL.get(st, "grey")))
        self._update_buttons()

    def _on_current(self, item, previous):
        sig = hou.node(item.data(0, Qt.UserRole)) if item is not None else None
        self._set_signal(sig if core.is_signal(sig) else None)

    def _set_signal(self, sig):
        if sig is not None and self._sig is not None and _alive(self._sig) and sig.path() == self._sig.path() \
                and self._sig_cb is not None:
            if self.parm_dialog is not None and _dialog_node(self.parm_dialog) is None:
                self._show_parms(sig)          # left detached (core._Detached)
            self._reload_graph()
            return
        self._detach_sig()
        self._sig = sig
        if sig is not None:
            self._sig_cb = self._on_sig_event
            sig.addEventCallback((hou.nodeEventType.ParmTupleChanged, hou.nodeEventType.NameChanged,
                                  hou.nodeEventType.BeingDeleted), self._sig_cb)
        self._show_parms(sig)
        self._update_buttons()
        self._reload_graph()

    def _show_parms(self, sig):
        """Show the signal's parameters on the right, in Houdini's own parameter editor widget.
        It does not touch the current node or the selection (the Network Editor stays put)."""
        if sig is None:
            self.parm_stack.setCurrentWidget(self.parm_hint)
            if self.parm_dialog is not None and _dialog_node(self.parm_dialog) is not None:
                self.parm_dialog.setNode(None)      # a hidden editor still rebuilds on changes
            return
        self._editor_sid = None
        try:
            if self.parm_dialog is None:
                self.parm_dialog = hou.qt.ParmDialog(sig, False, False)
                self.parm_stack.addWidget(self.parm_dialog)
            else:
                self.parm_dialog.setNode(sig)
            self.parm_stack.setCurrentWidget(self.parm_dialog)
        except Exception:
            self.parm_hint.setText("Parameters: %s" % sig.path())
            self.parm_stack.setCurrentWidget(self.parm_hint)

    def _editor(self, attach, tab=None):
        """core._Detached: Houdini crashes when hou.qt.ParmDialog rebuilds in the middle of a
        multiparm change, so the editor lets go of its node for the change and takes it back
        after, with the same scroll position, on modifier `tab` (1-based) when given."""
        d = self.parm_dialog
        if d is None:
            return
        if not attach:
            node = _dialog_node(d)
            if node is None:
                return
            self._editor_sid = node.sessionId()
            try:
                self._editor_scroll = d.scrollPosition()
            except Exception:
                self._editor_scroll = None
            d.setNode(None)
            return
        sid, self._editor_sid = self._editor_sid, None
        if sid is None or _dialog_node(d) is not None:
            return
        node = hou.nodeBySessionId(sid)
        if not core.is_signal(node):
            node = self._sig if self._sig is not None and _alive(self._sig) else None
        if node is None:
            self.parm_stack.setCurrentWidget(self.parm_hint)
            return
        d.setNode(node)
        try:
            n = node.parm("mods").eval()
            if tab and n:
                d.setMultiParmTab("mods", min(tab, n) - 1)
            if self._editor_scroll is not None:
                d.setScrollPosition(self._editor_scroll)
        except Exception:
            pass

    def _drop_parm_dialog(self):
        """The shown signal is being deleted: drop the editor so it never holds a dead node."""
        self.parm_stack.setCurrentWidget(self.parm_hint)
        if self.parm_dialog is not None:
            self.parm_stack.removeWidget(self.parm_dialog)
            self.parm_dialog.deleteLater()
            self.parm_dialog = None

    def _update_buttons(self):
        sig = self._sig if self._sig is not None and _alive(self._sig) else None
        for b in (self.add_btn, self.bake_btn, self.remove_btn, self.goto_btn):
            b.setEnabled(sig is not None)
        if sig is not None:
            st = core.status(sig)
            self.bake_btn.setText("Restore Signal" if st == "baked" else "Convert to Keyframes")
            self.bake_btn.setEnabled(st != "broken")
            self.add_btn.setEnabled(st != "baked")
            self.goto_btn.setEnabled(st != "broken")

    def _reload_graph(self):
        sig = self._sig if self._sig is not None and _alive(self._sig) else None
        if sig is None:
            self.graph.clear("Right-click a parameter > IK Signal > Add Signal" if not self.tree.topLevelItemCount()
                             else "")
            return
        try:
            frames, finals, layers = signal_data(sig)
        except Exception as e:
            self.graph.clear("No data: %s" % e)
            return
        info = core.target_info(sig)
        names = info.get("parms", [])
        if len(names) > 1:
            names = [n[-1:] for n in names]
        self.graph.set_data(frames, finals, layers, names)
        try:
            self.graph.set_frame(hou.frame())
        except Exception:
            pass

    # ---- actions ---------------------------------------------------------- #

    def _run(self, fn):
        if self._sig is None or not _alive(self._sig):
            return
        try:
            fn(self._sig)
        except core.SignalError as e:
            try:
                hou.ui.setStatusMessage("IK Signal: %s" % e, hou.severityType.Warning)
            except Exception:
                pass
        self._list_timer.start()

    def _add_modifier(self, i):
        self._run(lambda s: core.add_modifier(s, i))

    def _bake_toggle(self):
        self._run(lambda s: core.unbake(s) if core.state(s) == "baked" else core.bake(s))

    def _remove(self):
        self._run(core.remove)

    def _goto_target(self):
        self._run(lambda s: core.cb("go_target", {"node": s}))

    def _goto_node(self):
        def go(s):
            s.setCurrent(True, clear_all_selected=True)
            try:
                pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
                if pane is not None:
                    pane.setPwd(s.parent())
                    pane.setCurrentNode(s)
                    pane.homeToSelection()
            except Exception:
                pass
        self._run(go)

    def _context_menu(self, pos):
        if self.tree.itemAt(pos) is None or self._sig is None:
            return
        st = core.status(self._sig)
        m = QtWidgets.QMenu(self)
        m.addAction("Go to Target", self._goto_target).setEnabled(st != "broken")
        m.addAction("Go to Signal Node", self._goto_node)
        m.addSeparator()
        m.addAction("Restore Signal" if st == "baked" else "Convert to Keyframes",
                    self._bake_toggle).setEnabled(st != "broken")
        m.addAction("Remove Signal", self._remove)
        m.exec_(self.tree.viewport().mapToGlobal(pos))


def _alive(node):
    try:
        node.path()
        return True
    except hou.ObjectWasDeleted:
        return False


def _dialog_node(dialog):
    """The node a ParmDialog shows, or None (also when that node is gone)."""
    try:
        node = dialog.node()
        return node if node is not None and _alive(node) else None
    except Exception:
        return None


def _status_text(st):
    return {"active": "drives the parameter", "off": "off (Enable or Volume)",
            "baked": "converted to keyframes", "broken": "the target parameter is gone"}.get(st, st)
