"""IK Timeline main widget: menu bar, toolbar, tree | ruler + Dope Sheet / F-Curve, status bar."""

import math

from ..qt import QtCore, QtGui, QtWidgets, Qt, event_pos
from .. import hou_io
from ..core import loops
from ..core.model import LINEAR, SPLINE, STEP, frame_key
from . import icons, theme
from .controller import Controller
from .dopesheet import DopeSheetView
from .graph import GraphView
from .hotkeys import HotkeyFilter
from .ruler import RulerView
from .tree import TreeView



class ToolGroup(QtWidgets.QFrame):
    def __init__(self, parent=None):
        QtWidgets.QFrame.__init__(self, parent)
        self.setObjectName("ToolGroup")
        self.setStyleSheet("#ToolGroup { background: %s; border-radius: 4px; }" % theme.TOOL_GROUP_BG)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(1)
        self.lay = lay

    def add(self, btn):
        self.lay.addWidget(btn)
        return btn


class ToolButton(QtWidgets.QToolButton):
    STYLE = """
    QToolButton { background: transparent; border: none; border-radius: 3px; padding: 2px; }
    QToolButton:hover { background: %s; }
    QToolButton:checked { background: %s; }
    QToolButton:pressed { background: %s; }
    """ % (theme.TOOL_HOVER, theme.TOOL_CHECKED, theme.TOOL_CHECKED)

    def __init__(self, icon_name, tip, cb=None, checkable=False, parent=None):
        QtWidgets.QToolButton.__init__(self, parent)
        self.setIcon(icons.icon(icon_name, 20))
        self.setIconSize(QtCore.QSize(20, 20))
        self.setFixedSize(26, 26)
        self.setToolTip(tip)
        self.setCheckable(checkable)
        self.setStyleSheet(self.STYLE)
        self.setFocusPolicy(Qt.NoFocus)
        if cb is not None:
            self.clicked.connect(lambda checked=False: cb())


class _Field(QtWidgets.QLineEdit):
    """Frame / Value field: remembers the text it showed (Enter on unchanged text changes nothing -
    the shown text is rounded), Esc reverts, and Enter / Esc hand the keyboard back to the views
    so the panel's hotkeys don't type into the field."""

    def __init__(self, done=None):
        QtWidgets.QLineEdit.__init__(self)
        self.shown = ""
        self.done = done
        self.by_key = False        # being committed with Return / reverted with Esc (not by a click elsewhere)

    def show_text(self, txt):
        self.shown = txt
        self.setText(txt)

    def changed(self):
        return self.text().strip() != self.shown.strip()

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape:
            self.setText(self.shown)
            self._finish()
            return
        enter = ev.key() in (Qt.Key_Return, Qt.Key_Enter)
        self.by_key = enter
        try:
            QtWidgets.QLineEdit.keyPressEvent(self, ev)
            if enter:
                # (QLineEdit leaves Return unaccepted - for a dialog's default button; here it would
                # travel on to Houdini as one of its own hotkeys)
                ev.accept()
                self._finish()
        finally:
            self.by_key = False

    def _finish(self):
        was, self.by_key = self.by_key, True
        try:
            self.clearFocus()
        finally:
            self.by_key = was
        if self.done:
            self.done()


def _parse_number(txt, limit):
    """Field text -> finite float within +-limit (accepts a decimal comma), else None."""
    try:
        v = float(txt.replace(",", "."))
    except ValueError:
        return None
    return v if math.isfinite(v) and abs(v) <= limit else None


class TimelinePanel(QtWidgets.QWidget):
    """Root widget handed to Houdini (Houdini renames it to "QT_Feel"). A thin host around the real
    UI (TimelineWidget) so a new version of the tool can be swapped in without closing the pane tab
    (hamburger menu > Reload). Attribute access falls through to the current TimelineWidget."""

    def __init__(self, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.inner = None
        self._mount(TimelineWidget)

    def _mount(self, cls, state=None):
        w = cls()
        w.host = self
        self.layout().addWidget(w)
        self.inner = w
        if state:
            w._restoring = True           # the saved state decides what is shown, not the default
            QtCore.QTimer.singleShot(0, lambda: w.restore_state(state))

    def __getattr__(self, name):
        inner = self.__dict__.get("inner")
        if inner is None:
            raise AttributeError(name)
        return getattr(inner, name)

    def hot_reload(self):
        """Reload every ik_timeline module and rebuild the UI in place, keeping nodes, mode and view."""
        import sys
        import ik_timeline
        old = self.inner
        state = old.save_state()
        old.shutdown()
        self.layout().removeWidget(old)
        old.hide()
        old.deleteLater()
        self.inner = None
        ik_timeline.reload_all()
        self._mount(sys.modules[__name__].TimelineWidget, state)
        self.inner.show_message("IK Timeline reloaded (v%s)" % ik_timeline.__version__)

    def shutdown(self):
        if self.inner is not None:
            self.inner.shutdown()

    def closeEvent(self, ev):
        self.shutdown()
        QtWidgets.QWidget.closeEvent(self, ev)


class TimelineWidget(QtWidgets.QWidget):
    """The editor itself; all styling lives on an inner body widget named IKTimeline."""

    def __init__(self, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self._stagger = {"step": 2, "lo": 0, "hi": 10, "whole": False}     # last Stagger settings
        self._cycles = 0                    # last number of loop cycles typed (0 = endless)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QtWidgets.QWidget()
        body.setObjectName("IKTimeline")
        body.setAttribute(Qt.WA_StyledBackground, True)
        body.setStyleSheet(theme.STYLE)
        outer.addWidget(body)
        self.body = body
        self.ctl = ctl = Controller(self)
        self._msg_timer = QtCore.QTimer(self)
        self._msg_timer.setSingleShot(True)
        self._msg_timer.timeout.connect(self._update_status)
        self._closed = False

        root = QtWidgets.QVBoxLayout(body)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_menubar())
        root.addWidget(self._build_toolbar())

        self.vscroll = QtWidgets.QScrollBar(Qt.Vertical)
        self.tree = TreeView(ctl, self.vscroll)
        self.tree.menu_cb = self.tree_menu
        self.tree.rows_cb = self._rows_clicked
        self.ruler = RulerView(ctl)
        self.dope = DopeSheetView(ctl, self.vscroll)
        self.graph = GraphView(ctl)
        for v in (self.dope, self.graph):
            v.menu_cb = self._context_menu
        self._hotkeys = HotkeyFilter(self.run_hotkey, self)
        for v in (self.dope, self.graph, self.ruler, self.tree):
            v.setFocusPolicy(Qt.StrongFocus)
            v.installEventFilter(self._hotkeys)
        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.dope)
        self.stack.addWidget(self.graph)

        right = QtWidgets.QWidget()
        rl = QtWidgets.QGridLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(self.ruler, 0, 0)
        spacer = QtWidgets.QWidget()
        spacer.setFixedWidth(10)
        rl.addWidget(spacer, 0, 1)
        rl.addWidget(self.stack, 1, 0)
        rl.addWidget(self.vscroll, 1, 1)

        split = QtWidgets.QSplitter(Qt.Horizontal)
        split.setHandleWidth(1)
        split.addWidget(self.tree)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([theme.TREE_W, 800])
        root.addWidget(split, 1)
        root.addWidget(self._build_statusbar())

        # many `changed` per user action (edit -> reload -> select...): refresh the panel once
        self._changed_timer = QtCore.QTimer(self)
        self._changed_timer.setSingleShot(True)
        self._changed_timer.setInterval(0)
        self._changed_timer.timeout.connect(self._on_changed)
        ctl.changed.connect(self._changed_timer.start)
        ctl.rows_changed.connect(self._update_scroll)
        ctl.reveal.connect(self.reveal_row)
        ctl.picked.connect(self._rows_clicked)
        ctl.frame_changed.connect(lambda f: self._update_status())
        ctl.status.connect(self.show_message)
        ctl.mode_changed.connect(self._on_mode)
        self.destroyed.connect(lambda *a: self.shutdown())
        QtCore.QTimer.singleShot(0, self._initial)

    # --------------------------------------------------------------------- building
    def _build_menubar(self):
        bar = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(bar)
        lay.setContentsMargins(4, 0, 0, 0)
        lay.setSpacing(0)
        ham = QtWidgets.QToolButton()
        ham.setIcon(icons.icon("menu", 18))
        ham.setIconSize(QtCore.QSize(18, 18))
        ham.setAutoRaise(True)
        ham.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        ham.setStyleSheet("QToolButton { border: none; padding: 3px; } QToolButton::menu-indicator { image: none; }")
        hm = QtWidgets.QMenu(ham)
        hm.addAction("Replace Houdini Animation Editor in this Desktop", self.replace_native_editor)
        hm.addAction("Reload IK Timeline (apply an update in place)", self.reload_tool)
        ham.setMenu(hm)
        lay.addWidget(ham)
        # parented + non-native: a parentless QMenuBar on macOS becomes the global app menu bar
        mb = QtWidgets.QMenuBar(bar)
        mb.setNativeMenuBar(False)
        lay.addWidget(mb, 1)
        mb.setVisible(True)
        self.menubar = mb
        self._menus = []           # PySide6 6.5 deletes menus made by addMenu(str) with their wrapper
        ctl = self.ctl

        def menu(title, owner=mb):
            m = QtWidgets.QMenu(title, owner)
            owner.addMenu(m)
            self._menus.append(m)
            return m

        m = menu("Edit")
        m.addAction("Undo\tCmd+Z", hou_io.undo)
        m.addAction("Redo\tCmd+Shift+Z", hou_io.redo)
        m.addSeparator()
        m.addAction("Copy Keys\tCmd+C", ctl.copy_keys)
        m.addAction("Paste Keys at Current Frame\tCmd+V", ctl.paste_keys)
        m.addAction("Delete Keys\tDel", ctl.delete_selected)
        m.addSeparator()
        m.addAction("Select All Keys\tCmd+A", ctl.select_all)
        m.addAction("Deselect All\tEsc", lambda: ctl.select_keys([], "replace"))
        m.addSeparator()
        self._ease_actions(m)

        m = menu("View")
        grp = (getattr(QtGui, 'QActionGroup', None) or QtWidgets.QActionGroup)(m)
        self.act_dope = m.addAction("Dope Sheet", lambda: ctl.set_mode("dope"))
        self.act_fcurve = m.addAction("F-Curve Mode", lambda: ctl.set_mode("fcurve"))
        for a in (self.act_dope, self.act_fcurve):
            a.setCheckable(True)
            grp.addAction(a)
        self.act_dope.setChecked(True)
        m.addSeparator()
        self.act_auto = m.addAction("Automatic Mode (follow selection)", self.toggle_auto)
        self.act_auto.setCheckable(True)
        self.act_auto.setChecked(True)
        m.addAction("Show All Animated Nodes", self.show_all)
        m.addSeparator()
        m.addAction("Frame Selected Keys (2+) or All\tH", self.frame_smart)
        m.addAction("Frame All\tShift+H", self.frame_all)
        m.addAction("Frame Selected", self.frame_selected)
        self.act_norm = m.addAction("Normalized View (F-Curve)", self.toggle_normalized)
        self.act_norm.setCheckable(True)
        m.addSeparator()
        self.act_snap = m.addAction("Enable Snap", self.toggle_snap)
        self.act_snap.setCheckable(True)
        self.act_snap.setChecked(ctl.snap)
        a = self.act_live = m.addAction("Live Viewport Update while Dragging")
        a.setCheckable(True)
        a.setChecked(ctl.live_update)
        a.toggled.connect(lambda on: setattr(ctl, "live_update", on))

        m = menu("Frame")
        m.addAction("Go to Start", lambda: ctl.set_frame(hou_io.playback_range()[0]))
        m.addAction("Go to End", lambda: ctl.set_frame(hou_io.playback_range()[1]))
        m.addAction("Previous Key\t[", lambda: self.jump_key(-1))
        m.addAction("Next Key\t]", lambda: self.jump_key(1))
        m.addSeparator()
        m.addAction("Preview Range to Selection", self.preview_to_selection)
        m.addAction("Preview Range to Scene Range", lambda: (hou_io.set_playback_range(*hou_io.global_range()),
                                                              self.ctl.changed.emit()))

        m = menu("Functions")
        m.addAction("Quantize (snap keys to frames)", ctl.quantize)
        m.addAction("All Keys in the Scene onto Whole Frames", ctl.keys_to_whole_frames_scene)
        m.addAction("Reverse Sequence", ctl.reverse_sequence)
        self._stagger_actions(m)

        m = menu("Key")
        self._key_actions(m)

        m = menu("F-Curve")
        m.addAction(self.act_norm)
        self.act_link = m.addAction(icons.icon("link_handles"), "Link Handles", self.toggle_link)
        self.act_link.setCheckable(True)
        m.addSeparator()
        self._loop_actions(m)

        m = menu("Marker")
        m.addAction("Add Marker at Current Frame", lambda: hou_io.add_bookmark(ctl.frame))
        m.addAction("Remove Markers at Current Frame", lambda: hou_io.remove_bookmarks_at(ctl.frame))
        return bar

    def _ease_actions(self, m):
        ctl = self.ctl
        m.addAction(icons.icon("copy_ease"), "Copy Ease\tCmd+Shift+C", ctl.copy_ease)
        m.addAction(icons.icon("paste_ease"), "Paste Ease\tCmd+Shift+V", ctl.paste_ease)
        m.addAction("Paste Ease In", lambda: ctl.paste_ease(("in",)))
        m.addAction("Paste Ease Out", lambda: ctl.paste_ease(("out",)))

    def _loop_actions(self, m):
        """Loop Before / Loop After submenus (C4D track Before/After); the check marks show the
        mode of the selected tracks when they all share one (and its number of cycles). The modes
        that repeat ask for the number of cycles first (loop_cycles_popup)."""
        ctl = self.ctl
        subs = getattr(m, "_ik_subs", None)
        if subs is None:
            subs = m._ik_subs = []            # keep the wrappers alive (PySide6 6.5)
        for before, title in ((True, "Loop Before"), (False, "Loop After")):
            sm = QtWidgets.QMenu(title, m)
            m.addMenu(sm)
            acts = []
            for label, mode in loops.MENU:
                if mode in loops.COUNTED:
                    # (after the menu has closed: the popup is a menu of its own)
                    cb = lambda b=before, md=mode: self._cycles_popup_later(b, md)
                else:
                    cb = lambda b=before, md=mode: ctl.set_extrapolation(b, md)
                a = sm.addAction(label, cb)
                a.setCheckable(True)
                acts.append((a, label, mode))

            def sync(before=before, acts=acts):
                cur = ctl.loop_mode(before)
                n = ctl.loop_cycles(before)
                for a, label, mode in acts:
                    a.setChecked(cur == mode)
                    a.setText(label + ("\t" + ("∞" if not n else "×%d" % n)
                                       if cur == mode and mode in loops.COUNTED and n is not None else ""))
            sm.aboutToShow.connect(sync)
            sync()
            subs.append(sm)

    def _cycles_popup_later(self, before, mode):
        pos = QtGui.QCursor.pos()
        QtCore.QTimer.singleShot(0, lambda: self.loop_cycles_popup(before, mode, pos))

    def loop_cycles_popup(self, before, mode, pos=None):
        """Repeat / Offset Repeat / Oscillate: a small menu at the mouse with the number of cycles
        (0 = endless; prefilled with the selected tracks' count, else the last one typed). Enter or
        OK gives the selected tracks this mode with that many cycles (one undo step); Esc or a click
        elsewhere leaves them as they are."""
        ctl = self.ctl
        if not (ctl.selected_cids() or ctl.row_cids()):
            self.show_message("Select keys or tracks first")
            return
        shared = ctl.loop_cycles(before) if ctl.loop_mode(before) == mode else None
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(theme.STYLE + " QLabel { color: %s; } QSpinBox { background: #1f1f1f; color: #ddd; "
                           "border: 1px solid #151515; padding: 1px 2px; } QPushButton { background: #3a3a3a; "
                           "color: #ddd; border: 1px solid #1c1c1c; border-radius: 2px; padding: 2px 10px; }"
                           % theme.TEXT)
        box = QtWidgets.QWidget(menu)
        col = QtWidgets.QVBoxLayout(box)
        col.setContentsMargins(10, 6, 10, 6)
        col.setSpacing(5)
        title = QtWidgets.QLabel("%s: %s" % ("Loop Before" if before else "Loop After",
                                             dict((md, lb) for lb, md in loops.MENU)[mode]))
        title.setStyleSheet("color: %s;" % theme.TEXT_DIM)
        col.addWidget(title)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        col.addLayout(row)
        row.addWidget(QtWidgets.QLabel("Cycles"))
        sb = QtWidgets.QSpinBox()
        sb.setRange(0, loops.MAX_CYCLES)
        sb.setSpecialValueText("∞")              # 0: endless
        sb.setToolTip("Number of cycles, 0 - %d (0 = endless)" % loops.MAX_CYCLES)
        sb.setValue(shared if shared is not None else self._cycles)
        sb.setMinimumWidth(64)
        row.addWidget(sb)
        hint = QtWidgets.QLabel("0 = ∞")
        hint.setStyleSheet("color: %s;" % theme.TEXT_DIM)
        row.addWidget(hint)
        ok = QtWidgets.QPushButton("OK")
        row.addWidget(ok)
        act = QtWidgets.QWidgetAction(menu)
        act.setDefaultWidget(box)
        menu.addAction(act)
        chosen = []

        def accept():
            sb.interpretText()
            chosen.append(sb.value())
            menu.close()

        class _Enter(QtCore.QObject):
            def eventFilter(self, obj, ev):
                if ev.type() == QtCore.QEvent.KeyPress and ev.key() in (Qt.Key_Return, Qt.Key_Enter):
                    accept()
                    return True
                return False
        enter = _Enter(menu)
        sb.installEventFilter(enter)
        sb.lineEdit().installEventFilter(enter)
        ok.clicked.connect(accept)
        focus = QtCore.QTimer(menu)          # (the menu's own: never fires on a menu that is already gone)
        focus.setSingleShot(True)
        focus.timeout.connect(lambda: (sb.setFocus(Qt.PopupFocusReason), sb.selectAll()))
        focus.start(0)
        self._cycles_menu = menu                       # (tests drive it)
        try:
            (menu.exec_ if hasattr(menu, "exec_") else menu.exec)(pos or QtGui.QCursor.pos())
        finally:
            self._cycles_menu = None
            menu.deleteLater()
        if chosen:
            self._cycles = chosen[0]
            ctl.set_extrapolation(before, mode, chosen[0])

    def _stagger_actions(self, m):
        m.addAction(icons.icon("stagger_down"), "Stagger Down...", lambda: self.stagger_dialog("down"))
        m.addAction(icons.icon("stagger_up"), "Stagger Up...", lambda: self.stagger_dialog("up"))
        m.addAction(icons.icon("stagger_random"), "Random Stagger...", lambda: self.stagger_dialog("random"))

    def stagger_dialog(self, mode):
        """Stagger settings (remembered): the offset between tracks, or the random range; tracks or
        whole objects. OK staggers the selected keys (one undo step)."""
        ctl = self.ctl
        if not any(ctl.is_editable(c) for c in ctl.selected_cids()):
            self.show_message("Stagger: select keys on two or more tracks first")
            return
        st = self._stagger
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle({"down": "Stagger Down", "up": "Stagger Up"}.get(mode, "Random Stagger"))
        dlg.setStyleSheet(theme.STYLE + " QDialog { background: %s; } QLabel, QCheckBox { color: %s; }"
                          % (theme.BG, theme.TEXT))
        form = QtWidgets.QFormLayout(dlg)

        def spin(v):
            sb = QtWidgets.QSpinBox()
            sb.setRange(0, 100000)
            sb.setValue(int(v))
            sb.setSuffix(" f")
            return sb
        if mode == "random":
            lo, hi = spin(st["lo"]), spin(st["hi"])
            form.addRow("Offset from", lo)
            form.addRow("to", hi)
            first = lo
        else:
            step = spin(st["step"])
            form.addRow("Offset between tracks", step)
            first = step
        whole = QtWidgets.QCheckBox("Whole objects (all their tracks move together)")
        whole.setChecked(st["whole"])
        form.addRow(whole)
        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        btns.button(QtWidgets.QDialogButtonBox.Ok).setText("Stagger")
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        form.addRow(btns)
        first.selectAll()
        first.setFocus()
        self._stagger_dlg = dlg                   # (tests drive it)
        try:
            res = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        finally:
            self._stagger_dlg = None
        if not res:
            dlg.deleteLater()
            return
        st["whole"] = whole.isChecked()
        if mode == "random":
            st["lo"], st["hi"] = sorted((lo.value(), hi.value()))
            ctl.stagger("random", lo=st["lo"], hi=st["hi"], whole_objects=st["whole"])
        else:
            st["step"] = step.value()
            ctl.stagger(mode, step=st["step"], whole_objects=st["whole"])
        dlg.deleteLater()

    def _key_actions(self, m):
        ctl = self.ctl
        m.addAction(icons.icon("spline"), "Spline", lambda: ctl.set_interp(SPLINE))
        m.addAction(icons.icon("linear"), "Linear", lambda: ctl.set_interp(LINEAR))
        m.addAction(icons.icon("step"), "Step", lambda: ctl.set_interp(STEP))
        m.addSeparator()
        m.addAction(icons.icon("soft"), "Auto Tangents (Soft)", ctl.soft)
        m.addAction(icons.icon("ease_ease"), "Ease Ease", ctl.ease_ease)
        m.addAction(icons.icon("ease_in"), "Ease In", ctl.ease_in)
        m.addAction(icons.icon("ease_out"), "Ease Out", ctl.ease_out)
        m.addAction(icons.icon("zero_angle"), "Zero Angle", ctl.zero_angle)
        m.addAction(icons.icon("zero_length"), "Zero Length", ctl.zero_length)
        m.addSeparator()
        m.addAction(icons.icon("break"), "Break Tangents", lambda: ctl.break_tangents(True))
        m.addAction(icons.icon("unify"), "Unify Tangents", ctl.unify)
        m.addAction("Reset Tangents", ctl.reset_tangents)

    def _build_toolbar(self):
        ctl = self.ctl
        bar = QtWidgets.QWidget()
        bar.setFixedHeight(theme.TOOLBAR_H + 4)
        lay = QtWidgets.QHBoxLayout(bar)
        lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(8)

        g = ToolGroup()
        self.btn_dope = g.add(ToolButton("dope", "Dope Sheet", lambda: ctl.set_mode("dope"), True))
        self.btn_fcurve = g.add(ToolButton("fcurve", "F-Curve Mode", lambda: ctl.set_mode("fcurve"), True))
        self.btn_dope.setChecked(True)
        self._mode_group = QtWidgets.QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_group.addButton(self.btn_dope)
        self._mode_group.addButton(self.btn_fcurve)
        lay.addWidget(g)
        g = ToolGroup()
        self.btn_auto = g.add(ToolButton("auto", "Automatic Mode: show the nodes selected in Houdini",
                                         self.toggle_auto, True))
        self.btn_auto.setChecked(True)
        g.add(ToolButton("animated", "Show All Animated Nodes", self.show_all))
        lay.addWidget(g)
        g = ToolGroup()
        self.btn_snap = g.add(ToolButton("snap", "Enable Snap: dragged keys (Dope Sheet and F-Curve) snap to "
                                         "other keys, the current frame, markers and the range ends", self.toggle_snap, True))
        self.btn_snap.setChecked(ctl.snap)
        lay.addWidget(g)
        g = ToolGroup()
        g.add(ToolButton("frame_all", "Frame All", self.frame_all))
        g.add(ToolButton("frame_sel", "Frame Selected Keys", self.frame_selected))
        self.btn_norm = g.add(ToolButton("normalize", "Normalized View (F-Curve): every curve scaled to the same "
                                         "height (0..1), so curves with different ranges - rotation and "
                                         "scale - can be compared and edited together", self.toggle_normalized,
                                         True))
        lay.addWidget(g)
        g = ToolGroup()
        g.add(ToolButton("linear", "Linear", lambda: ctl.set_interp(LINEAR)))
        g.add(ToolButton("step", "Step", lambda: ctl.set_interp(STEP)))
        g.add(ToolButton("spline", "Spline", lambda: ctl.set_interp(SPLINE)))
        lay.addWidget(g)
        g = ToolGroup()
        g.add(ToolButton("soft", "Auto Tangents (Soft)", ctl.soft))
        g.add(ToolButton("ease_in", "Ease In", ctl.ease_in))
        g.add(ToolButton("ease_ease", "Ease Ease", ctl.ease_ease))
        g.add(ToolButton("ease_out", "Ease Out", ctl.ease_out))
        lay.addWidget(g)
        g = ToolGroup()
        g.add(ToolButton("break", "Break Tangents", lambda: ctl.break_tangents(True)))
        g.add(ToolButton("unify", "Unify Tangents", ctl.unify))
        g.add(ToolButton("zero_angle", "Zero Angle", ctl.zero_angle))
        g.add(ToolButton("zero_length", "Zero Length", ctl.zero_length))
        self.btn_link = g.add(ToolButton("link_handles", "Link Handles (F-Curve): dragging a handle also moves the "
                                         "handle at the other end of the same segment, mirrored - the ease out of "
                                         "one key and the ease in of the next are shaped together", self.toggle_link,
                                         True))
        lay.addWidget(g)
        g = ToolGroup()
        g.add(ToolButton("copy_ease", "Copy Ease", ctl.copy_ease))
        g.add(ToolButton("paste_ease", "Paste Ease", ctl.paste_ease))
        lay.addWidget(g)
        g = ToolGroup()
        g.add(ToolButton("stagger_down", "Stagger Down: each next track (top to bottom) starts N frames later",
                         lambda: self.stagger_dialog("down")))
        g.add(ToolButton("stagger_up", "Stagger Up: each next track (bottom to top) starts N frames later",
                         lambda: self.stagger_dialog("up")))
        g.add(ToolButton("stagger_random", "Random Stagger: each track starts somewhere in a range of frames",
                         lambda: self.stagger_dialog("random")))
        lay.addWidget(g)
        lay.addStretch(1)
        return bar

    def _build_statusbar(self):
        bar = QtWidgets.QWidget()
        bar.setFixedHeight(theme.STATUS_H + 2)
        lay = QtWidgets.QHBoxLayout(bar)
        lay.setContentsMargins(8, 0, 8, 0)
        lay.setSpacing(6)
        self.status_label = QtWidgets.QLabel("")
        self.status_label.setStyleSheet("color: %s;" % theme.TEXT)
        lay.addWidget(self.status_label, 1)
        def back():
            self.stack.currentWidget().setFocus(Qt.OtherFocusReason)
            self._update_fields()
        self.fld_frame = _Field(back)
        self.fld_value = _Field(back)
        for lab, fld in (("Frame", self.fld_frame), ("Value", self.fld_value)):
            l = QtWidgets.QLabel(lab)
            l.setStyleSheet("color: %s;" % theme.TEXT_DIM)
            lay.addWidget(l)
            fld.setFixedWidth(80)
            fld.setFixedHeight(18)
            lay.addWidget(fld)
        self.fld_frame.editingFinished.connect(self._frame_edited)
        self.fld_value.editingFinished.connect(self._value_edited)
        return bar

    # --------------------------------------------------------------------- behaviour
    def _initial(self):
        # the panel starts showing every animated node of the scene (the list follows the scene);
        # A switches to following the Houdini selection
        if getattr(self, "_restoring", False):
            return
        self.show_all()

    def _rows_clicked(self):
        """Objects / parameters picked in the tree: the F-Curve shows their curves - framed, so none
        of their keys is off screen (no H needed after each pick)."""
        if self.ctl.mode == "fcurve":
            self.frame_all()

    def _on_changed(self):
        self._update_scroll()
        self._update_status()
        self._update_fields()
        ctl = self.ctl
        if not ctl._framed_once and ctl.channels and self.stack.width() > 50:
            ctl._framed_once = True
            ctl.reframe_pending = False
            self.frame_all()
        elif getattr(ctl, "reframe_pending", False) and ctl.channels and self.stack.width() > 50:
            ctl.reframe_pending = False
            if not ctl.view_touched or not self._any_key_on_screen():
                self.frame_all()

    def _any_key_on_screen(self):
        ctl = self.ctl
        v = self.stack.currentWidget()
        f0, f1 = ctl.frame_at(0), ctl.frame_at(v.width())
        cids = ctl.graph_cids() if ctl.mode == "fcurve" else ctl.order
        for cid in cids:
            ks = ctl.channels[cid].keys
            if ks and ks[0].frame <= f1 and ks[-1].frame >= f0:
                if ctl.mode != "fcurve":
                    return True
                v0, v1 = ctl.value_at(v.height()), ctl.value_at(0)
                if any(v0 <= ctl.to_disp(cid, k.value) <= v1 for k in ks if f0 <= k.frame <= f1):
                    return True
        return False

    def _on_mode(self, mode):
        fc = mode == "fcurve"
        switched = self.stack.currentWidget() is not (self.graph if fc else self.dope)
        self.stack.setCurrentWidget(self.graph if fc else self.dope)
        self.btn_dope.setChecked(not fc)
        self.btn_fcurve.setChecked(fc)
        self.act_dope.setChecked(not fc)
        self.act_fcurve.setChecked(fc)
        if fc and switched:
            self._frame_values()
        if switched:
            self._reveal_picked()
        self.tree.update()

    def _reveal_picked(self):
        """After a mode switch what is picked stays in sight: the picked rows, else the rows of the
        selected keys (their object's row when they are folded away) - unless one is on screen already."""
        c = self.ctl
        rows = c.rows
        want = [i for i, r in enumerate(rows) if r.rid in c.row_sel]
        if not want:
            cids = set(c.selected_cids())
            want = [i for i, r in enumerate(rows) if r.kind == "channel" and r.rid in cids]
            if not want and cids:
                nodes = {c.channels[x].node_path for x in cids}
                want = [i for i, r in enumerate(rows) if r.kind == "node" and r.rid in nodes]
        if not want:
            return
        self._update_scroll()
        h = theme.ROW_H
        view = max(h, self.tree.height() - theme.RULER_H)
        v = self.vscroll.value()
        if any(v <= i * h and (i + 1) * h <= v + view for i in want):
            return
        self.vscroll.setValue(int(max(0, (want[0] - 1) * h)))

    def _frame_values(self):
        ctl = self.ctl
        b = None
        for cid in ctl.graph_cids():
            bb = ctl.disp_bounds(cid)
            if bb:
                b = bb if b is None else (min(b[0], bb[0]), max(b[1], bb[1]), min(b[2], bb[2]), max(b[3], bb[3]))
        if b:
            ctl.frame_value_range(b[2], b[3], self.graph.height())

    def _update_scroll(self):
        total = len(self.ctl.rows) * theme.ROW_H
        view = max(1, self.dope.height())
        self.vscroll.setRange(0, max(0, total - view + theme.ROW_H))
        self.vscroll.setPageStep(view)

    def reveal_row(self, rid):
        """Scroll the tree / Dope Sheet so a node's rows are in view (its own row first) - nothing
        moves when they already are."""
        rows = self.ctl.rows
        idx = [i for i, r in enumerate(rows) if r.kind in ("node", "group", "channel") and r.node_path == rid]
        if not idx:
            return
        self._update_scroll()
        h = theme.ROW_H
        view = max(h, self.tree.height() - theme.RULER_H)
        top, bottom = idx[0] * h, (idx[-1] + 1) * h
        v = self.vscroll.value()
        if top < v or bottom > v + view:
            # out of sight: the node's row a third of the way down, with what is around it in view
            v = max(0, top - int(view / 3))
            if bottom > v + view:
                v = max(0, bottom - view)
            self.vscroll.setValue(int(min(v, self.vscroll.maximum())))

    def resizeEvent(self, ev):
        QtWidgets.QWidget.resizeEvent(self, ev)
        self._update_scroll()
        if not self.ctl.view_touched and self.ctl.channels:
            QtCore.QTimer.singleShot(0, self.frame_all)

    def _update_status(self):
        if not self._msg_timer.isActive():
            self.status_label.setText(self.ctl.status_text())

    def show_message(self, text):
        self.status_label.setText(text)
        self._msg_timer.start(2500)

    def _update_fields(self):
        if self.ctl.dragging:
            return
        frame, value, n = self.ctl.selection_summary()
        en = n > 0
        for f in (self.fld_frame, self.fld_value):
            f.setEnabled(en)
        if not en:
            self.fld_frame.show_text("")
            self.fld_value.show_text("")
            return
        if not self.fld_frame.hasFocus():
            self.fld_frame.show_text("%g" % frame if frame is not None else "")
            self.fld_frame.setPlaceholderText("" if frame is not None else "multiple")
        if not self.fld_value.hasFocus():
            self.fld_value.show_text("%.6g" % value if value is not None else "")
            self.fld_value.setPlaceholderText("" if value is not None else "multiple")

    def _frame_edited(self):
        txt = self.fld_frame.text().strip()
        if not txt or not self.fld_frame.changed():
            return
        f = _parse_number(txt, 1e6)
        if f is None:
            self._update_fields()
            return
        frame, _, n = self.ctl.selection_summary()
        if not n:
            return
        if frame is None:
            # keys on different frames would all land on one frame and merge
            self.show_message("Frame: the selected keys are on different frames - select keys on one frame")
            self._update_fields()
            return
        # the keys stay selected and the fields go on showing them - also when the edit was committed
        # by clicking somewhere else (a click on empty space would deselect them at once)
        if not self.fld_frame.by_key:
            self.ctl.guard_selection()
        if abs(frame - f) > 1e-9:
            self.ctl.set_key_values(frame=f)

    def _value_edited(self):
        txt = self.fld_value.text().strip()
        if not txt or not self.fld_value.changed():
            return
        v = _parse_number(txt, 1e12)
        if v is None:
            self._update_fields()
            return
        _, value, n = self.ctl.selection_summary()
        if n and not self.fld_value.by_key:
            self.ctl.guard_selection()
        if n and value != v:
            self.ctl.set_key_values(value=v)

    def toggle_auto(self):
        on = not self.ctl.auto_mode
        self.ctl.auto_mode = on
        self.ctl.show_all = False       # auto off again pins the shown nodes, it doesn't bring back Show All
        self.btn_auto.setChecked(on)
        self.act_auto.setChecked(on)
        if on:
            self.ctl.follow_selection()

    def show_all(self):
        self.ctl.show_all_animated()
        self.btn_auto.setChecked(False)
        self.act_auto.setChecked(False)
        self.frame_all()

    def frame_all(self):
        v = self.stack.currentWidget()
        self.ctl.frame_all(max(100, v.width()), v.height())

    def frame_smart(self):
        """H: zoom to the selected keys when 2 or more are selected, otherwise to everything."""
        n = sum(len(self.ctl.sel_frames(c)) for c in self.ctl.selected_cids())    # (what's on screen)
        if n >= 2:
            self.frame_selected()
        else:
            self.frame_all()

    def frame_selected(self):
        v = self.stack.currentWidget()
        self.ctl.frame_all(max(100, v.width()), v.height(), selected_only=True)

    def run_hotkey(self, action):
        ctl = self.ctl
        if action == "escape" and self.ruler._drag is not None:
            self.ruler.cancel_press()          # Esc during a ruler drag (preview range, scale) puts it back
            return
        if ctl.dragging and action not in ("frame", "frame_all", "copy_keys", "copy_ease"):
            # Esc / Cmd+Z mid-drag put the keys back; editing keys (Delete, paste...) wait for the
            # release - applied in the middle of a drag they would be undone by the drag again
            if action in ("escape", "undo", "redo"):
                self.cancel_drags()
            return
        if action == "escape":
            ctl.select_keys([], "replace")
            return
        if action in ("undo", "redo"):
            # after this key event returns (not from inside Qt's key handling); the Houdini change
            # events then refresh the panel like any other change
            QtCore.QTimer.singleShot(0, hou_io.undo if action == "undo" else hou_io.redo)
            return
        {"copy_keys": ctl.copy_keys, "paste_keys": ctl.paste_keys, "copy_ease": ctl.copy_ease,
         "paste_ease": ctl.paste_ease, "delete": ctl.delete_selected, "frame_all": self.frame_all,
         "frame": self.frame_smart, "select_all": ctl.select_all,
         "prev_key": lambda: self.jump_key(-1), "next_key": lambda: self.jump_key(1)}[action]()

    def cancel_drags(self):
        """Put an open drag back and reset the view that runs it (no label or snap line left)."""
        for v in (self.dope, self.graph):
            if getattr(v, "_press", None) is not None:
                v.cancel_press()
        self.ruler.cancel_press()
        if self.ctl.dragging:
            self.ctl.cancel_drag()

    def jump_key(self, direction):
        ctl = self.ctl
        cur = ctl.frame
        best = None
        # only what is on screen: in F-Curve the displayed curves (just the chosen one when a
        # single curve is picked in the tree), in the Dope Sheet every visible track
        cids = ctl.graph_cids() if ctl.mode == "fcurve" else [c for c in ctl.order if ctl.channel_visible(c)]
        for cid in cids:
            for k in ctl.channels[cid].keys:
                f = k.frame
                if direction > 0 and f > cur + 1e-6 and (best is None or f < best):
                    best = f
                elif direction < 0 and f < cur - 1e-6 and (best is None or f > best):
                    best = f
        if best is not None:
            ctl.set_frame(best)

    def preview_to_selection(self):
        r = self.ctl.selection_range()
        if r and r[1] > r[0]:
            # whole frames (sub-frame keys would make the ranges fractional); the scene grows if needed
            hou_io.set_playback_range(math.floor(r[0] + 1e-6), math.ceil(r[1] - 1e-6))
            self.ruler.update()
            self._update_status()

    def _context_menu(self, view, ev):
        ctl = self.ctl
        pos = event_pos(ev)
        # right-click on an unselected key selects it first (like C4D)
        if view is self.graph:
            h = self.graph.hit(pos)
            if h and h[0] == "key":
                f = ctl.channels[h[1]].keys[h[2]].frame
                if not ctl.is_selected(h[1], f):
                    ctl.select_keys([(h[1], f)])
        else:
            i, hit = self.dope.hit_key(pos)
            if hit is not None and not any(ctl.is_selected(c, fr) for c, fr in hit[1]):
                ctl.select_keys(hit[1])
        # the track under the cursor (Dope Sheet row / F-Curve curve): Go to Object
        rid = None
        if view is self.graph:
            h = self.graph.hit(pos)
            rid = h[1] if h and h[0] in ("key", "handle", "curve") else None
        else:
            i = self.dope.row_at(pos.y())
            rid = ctl.rows[i].rid if i is not None and ctl.rows[i].kind != "summary" else None
        m = QtWidgets.QMenu(self)
        m.setStyleSheet(theme.STYLE)
        if rid is not None:
            self._goto_action(m, rid)
            if view is not self.graph:
                self._group_actions(m, rid)
            m.addSeparator()
        self._ease_actions(m)
        m.addSeparator()
        self._key_actions(m)
        m.addSeparator()
        m.addAction("Reverse Sequence", ctl.reverse_sequence)
        self._stagger_actions(m)
        self._loop_actions(m)
        m.addSeparator()
        m.addAction("Copy Keys\tCmd+C", ctl.copy_keys)
        m.addAction("Paste Keys at Current Frame\tCmd+V", ctl.paste_keys)
        m.addAction("Delete Keys\tDel", ctl.delete_selected)
        m.addSeparator()
        m.addAction("Frame Selected\tH", self.frame_selected)
        gp = ev.globalPosition().toPoint() if hasattr(ev, "globalPosition") else ev.globalPos()
        try:
            m.exec_(gp) if hasattr(m, "exec_") else m.exec(gp)
        finally:
            m.deleteLater()        # a new menu per right-click: don't pile them up under the panel

    def _goto_action(self, m, rid):
        path, pname = self.ctl.row_target(rid)
        if path is None:
            return
        label = path.rsplit("/", 1)[-1] + ((" : " + pname) if pname else "")
        m.addAction("Go to Object  (%s)" % label, lambda: self.ctl.go_to_object(rid))

    def _group_actions(self, m, rid):
        """Object groups: Group (2+ selected objects), Rename / Ungroup (a group row), Remove from
        Group (a grouped object)."""
        ctl = self.ctl
        row = next((r for r in ctl.rows if r.rid == rid), None)
        if row is None:
            return
        if row.kind == "ogroup":
            # (after the menu has closed and handed the focus back: the field keeps it)
            m.addAction("Rename Group", lambda: QtCore.QTimer.singleShot(0, lambda: self.tree.start_rename(rid)))
            m.addAction("Ungroup", lambda: ctl.ungroup(rid))
            return
        if row.kind != "node":
            return
        sel = ctl.selected_node_paths()
        paths = sel if rid in sel else [rid]
        a = m.addAction("Group" if len(paths) > 1 else "Group  (select 2+ objects)",
                        lambda: ctl.group_nodes(paths))
        a.setEnabled(len(paths) > 1)
        if ctl.group_of(rid) is not None:
            m.addAction("Remove from Group", lambda: ctl.remove_from_group(rid))

    def tree_menu(self, rid, gpos):
        """RMB on a tree row."""
        m = QtWidgets.QMenu(self)
        m.setStyleSheet(theme.STYLE)
        self._goto_action(m, rid)
        if m.actions():
            m.addSeparator()
        self._group_actions(m, rid)
        if not m.actions():
            m.deleteLater()
            return
        try:
            m.exec_(gpos) if hasattr(m, "exec_") else m.exec(gpos)
        finally:
            m.deleteLater()

    # --------------------------------------------------------------------- Houdini integration
    def replace_native_editor(self):
        import hou
        n = 0
        for tab in hou.ui.curDesktop().paneTabs():
            if tab.type() == hou.paneTabType.ChannelEditor and tab.pane() is not None:
                new = tab.pane().createTab(hou.paneTabType.PythonPanel)
                iface = hou.pypanel.interfaceByName("ik_timeline")
                if iface is not None:
                    new.setActiveInterface(iface)
                    new.showToolbar(False)
                new.setIsCurrentTab()
                n += 1
        self.show_message("Added IK Timeline next to %d Animation Editor tab(s) - save the desktop to keep it" % n
                          if n else "No Animation Editor tab in this desktop")

    def reload_tool(self):
        host = getattr(self, "host", None)
        if host is not None:
            QtCore.QTimer.singleShot(0, host.hot_reload)     # not from inside our own menu handler
            return
        import ik_timeline
        ik_timeline.reload_all()
        self.show_message("Reloaded - close and reopen the pane tab to use the new code")

    def toggle_normalized(self, on=None, quiet=False):
        """F-Curve Normalized View on / off: each curve drawn between 0 and 1 (keys keep their values).
        Turning it on in the Dope Sheet opens the F-Curve."""
        c = self.ctl
        on = (not c.normalized) if on is None else bool(on)
        c.set_normalized(on)
        self.btn_norm.setChecked(on)
        self.act_norm.setChecked(on)
        if on and c.mode != "fcurve" and not quiet:
            c.set_mode("fcurve")
        if c.mode == "fcurve" and not quiet:
            self._frame_values()             # the value axis changed units: show the curves
        if not quiet:
            self.show_message("Normalized View %s" % ("on: every curve between 0 and 1" if on else "off"))

    def toggle_link(self, on=None, quiet=False):
        """Link Handles on / off (F-Curve handle drags, see GraphView)."""
        c = self.ctl
        c.link_handles = (not c.link_handles) if on is None else bool(on)
        self.btn_link.setChecked(c.link_handles)
        self.act_link.setChecked(c.link_handles)
        if not quiet:
            self.show_message("Link Handles %s" % ("on: both handles of a segment move together"
                                                   if c.link_handles else "off"))

    def toggle_snap(self, on=None, quiet=False):
        c = self.ctl
        c.snap = (not c.snap) if on is None else bool(on)
        self.btn_snap.setChecked(c.snap)
        self.act_snap.setChecked(c.snap)
        if not quiet:
            self.show_message("Snap %s" % ("on" if c.snap else "off"))

    def save_state(self):
        c = self.ctl
        return {"mode": c.mode, "auto": c.auto_mode, "node_ids": list(c.node_ids), "expanded": dict(c.expanded),
                "view": (c.f0, c.ppf, c.vtop, c.ppv, c.view_touched), "live": c.live_update,
                "sel": set(c.key_sel), "snap": c.snap, "rows": set(c.row_sel), "show_all": c.show_all,
                "clips": (list(c.ease_clip), c.key_clip), "stagger": dict(self._stagger), "normalized": c.normalized, "link": c.link_handles,
                "cycles": self._cycles}

    def restore_state(self, st):
        c = self.ctl
        c.expanded = st["expanded"]
        c.hidden, c.solo, c.locked = set(), set(), set()      # (no eye / solo / lock buttons any more)
        c.live_update = st.get("live", True)
        self.act_live.setChecked(c.live_update)
        self.toggle_snap(st.get("snap", True), quiet=True)
        self.toggle_normalized(st.get("normalized", False), quiet=True)
        self.toggle_link(st.get("link", False), quiet=True)
        c.ease_clip, c.key_clip = st.get("clips", ([], None))
        self._stagger.update(st.get("stagger", {}))
        self._cycles = st.get("cycles", 0)
        if st["auto"]:
            c.auto_mode, c.show_all = True, False
            self.btn_auto.setChecked(True)
            self.act_auto.setChecked(True)
            c.follow_selection(force=True)
        else:
            c.auto_mode = False
            c.show_all = st.get("show_all", False)
            c.node_ids = st["node_ids"]
            c.reload()
            self.btn_auto.setChecked(False)
            self.act_auto.setChecked(False)
        c.row_sel.update(r for r in st.get("rows", ()) if c.rid_cids(r))
        c.set_mode(st["mode"])
        c.f0, c.ppf, c.vtop, c.ppv, c.view_touched = st["view"]
        c._framed_once = True
        c.reframe_pending = False
        c.key_sel = {(cid, f) for cid, f in st["sel"] if cid in c.channels}
        c.changed.emit()

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.ctl.close()
        except Exception:
            pass

    def closeEvent(self, ev):
        self.shutdown()
        QtWidgets.QWidget.closeEvent(self, ev)
