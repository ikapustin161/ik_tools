"""IK Controls panel: the Controls node's parameters in Houdini's own parameter editor
(hou.qt.ParmDialog), so the promoted parms can be tweaked from any network. A pane tab
(New Pane Tab Type > IK Controls) or a floating window (RMB > IK Controls > Open Panel).
Drag a parameter (its label, from any parameter editor, or a channel from a channel list) onto
the strip above the editor to add it. Not onto the editor itself: Houdini's parameter editor
handles drags over it on its own, they never reach Qt.
Arrange (the button next to the strip) shows tabs > node groups > controls as a tree instead of
the editor: drag to reorder, right-click > Rename... (the same dialogs as on a parameter) for a
control or a tab, Delete or right-click > Remove from Controls to take them out.

The panel never changes the current node or the selection: a Parameter pane would (setCurrentNode
makes the node current and the Network Editor jumps to /obj), ParmDialog.setNode does not.
No playbar callback (Houdini calls those on every frame); the editor updates values itself.
"""
import re
import time

import hou

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtCore import Qt
except ImportError:  # pragma: no cover
    from PySide2 import QtCore, QtGui, QtWidgets
    from PySide2.QtCore import Qt

import ik_controls as ct

INTERFACE = "ik_controls"        # python_panels/ik_controls.pypanel
WINDOW_SIZE = (460, 640)         # Qt points
HINT = "No controls yet.\n\nDrag a parameter here, or right-click it\nIK Controls > Add to Controls"
PARM_MIME = "application/sidefx-houdini-parm.path"         # hou.qt.mimeType.parmPath
CHANNEL_MIME = "application/sidefx-houdini-channel.path"   # hou.qt.mimeType.channelPath
DROP_TEXT = "Drop parameters here"
_DROP_STYLE = "QLabel { border: 1px dashed #6b6b6b; border-radius: 3px; color: #8c8c8c; padding: 5px; }"
_DROP_HOT = "QLabel { border: 1px solid rgb(230, 140, 40); border-radius: 3px; color: rgb(230, 140, 40); padding: 5px; }"
_panels = []                     # live ControlsPanel widgets
_LAST_DROP = {}                  # what the last drag carried (to check what Houdini sends)


def dropped_paths(mime):
    """Parm paths in a Houdini drag (a parameter label, channels from a channel list)."""
    paths = []
    for fmt in (PARM_MIME, CHANNEL_MIME):
        if mime.hasFormat(fmt):
            text = bytes(mime.data(fmt)).decode("utf-8", "replace")
            paths += [x for x in re.split(r"[\s,;]+", text) if x]
    return paths


def _is_parm_drag(mime):
    return mime is not None and (mime.hasFormat(PARM_MIME) or mime.hasFormat(CHANNEL_MIME))


# --------------------------------------------------------------------------- #
#  Floating window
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
    # the size is divided by Houdini's UI scale (2 on a big monitor), so multiply it here
    panel = desk.createFloatingPanel(hou.paneTabType.PythonPanel,
                                     size=(int(WINDOW_SIZE[0] * scale), int(WINDOW_SIZE[1] * scale)),
                                     python_panel_interface=INTERFACE, immediate=True)
    panel.setName("IK Controls")
    tab = panel.paneTabs()[0]
    try:
        tab.showToolbar(False)
        tab.pane().setShowPaneTabs(False)
    except Exception:
        pass
    # macOS places a new window after it is shown: place it on the next events and once more later
    for ms in (0, 250):
        QtCore.QTimer.singleShot(ms, lambda: _place(tab))
    return tab


def _place(tab):
    """Put the new window at the right edge of Houdini's main window."""
    try:
        win = tab.activeInterfaceRootWidget().window()
        if win.width() < WINDOW_SIZE[0] * 0.8:
            win.resize(*WINDOW_SIZE)
        main = hou.qt.mainWindow().geometry()
        win.move(main.right() - win.width() - 40, main.top() + 120)
    except Exception:
        pass


def open_window():
    """Show the IK Controls window (create it if there is no IK Controls panel yet)."""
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


# --------------------------------------------------------------------------- #
#  The panel
# --------------------------------------------------------------------------- #

def _alive(node):
    try:
        node.path()
        return True
    except (hou.ObjectWasDeleted, AttributeError):
        return False


def _event_pos(event):
    return event.position().toPoint() if hasattr(event, "position") else event.pos()


_MOVABLE = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled
_TAB = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDropEnabled


class _ArrangeTree(QtWidgets.QTreeWidget):
    """Tabs > node groups > controls of the Controls node. It never moves items itself: a drop
    asks the panel to change the node, and the tree is built again from the node."""

    def __init__(self, panel):
        super().__init__()
        self._panel = panel
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.setDropIndicatorShown(True)
        self.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(panel._tree_menu)

    def dropEvent(self, event):
        if event.source() is not self:
            event.ignore()
            return
        V = QtWidgets.QAbstractItemView
        where = {V.OnItem: "on", V.AboveItem: "above", V.BelowItem: "below"}.get(self.dropIndicatorPosition())
        item, target = self.currentItem(), self.itemAt(_event_pos(event))
        event.setDropAction(Qt.IgnoreAction)
        event.accept()
        if item is not None and target is not None and where is not None:
            a, b = item.data(0, Qt.UserRole), target.data(0, Qt.UserRole)
            QtCore.QTimer.singleShot(0, lambda: self._panel.arrange(a, b, where))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self._panel.remove_selected()
            return
        super().keyPressEvent(event)


class ControlsPanel(QtWidgets.QWidget):
    _OBJ_EVENTS = (hou.nodeEventType.ChildCreated, hou.nodeEventType.ChildDeleted)
    _NODE_EVENTS = (hou.nodeEventType.BeingDeleted, hou.nodeEventType.SpareParmTemplatesChanged)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        # several Controls nodes happen only by accident (Clean Unused merges them): a picker then
        self.picker = QtWidgets.QComboBox()
        self.picker.activated.connect(self._on_pick)
        bar = QtWidgets.QWidget()
        bl = QtWidgets.QHBoxLayout(bar)
        bl.setContentsMargins(6, 4, 6, 4)
        bl.addWidget(self.picker, 1)
        self.bar = bar
        lay.addWidget(bar)
        # Houdini's parameter editor takes drags over itself (they never reach Qt): parameters are
        # dropped on this strip above it, or anywhere on the panel while it is empty
        self.drop = QtWidgets.QLabel(DROP_TEXT)
        self.drop.setAlignment(Qt.AlignCenter)
        self.drop.setStyleSheet(_DROP_STYLE)
        self.drop.setAcceptDrops(True)
        self.drop_box = QtWidgets.QWidget()
        dl = QtWidgets.QHBoxLayout(self.drop_box)
        dl.setContentsMargins(6, 6, 6, 6)
        dl.addWidget(self.drop, 1)
        self.arrange_btn = QtWidgets.QToolButton()
        self.arrange_btn.setText("Arrange")
        self.arrange_btn.setCheckable(True)
        self.arrange_btn.setToolTip("Reorder node groups and controls by dragging; Delete removes them")
        self.arrange_btn.toggled.connect(self._set_arrange)
        dl.addWidget(self.arrange_btn)
        self.drop_box.hide()
        lay.addWidget(self.drop_box)
        self.stack = QtWidgets.QStackedWidget()
        self.hint = QtWidgets.QLabel(HINT)
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setEnabled(False)               # theme's disabled text color
        self.stack.addWidget(self.hint)
        self.tree = _ArrangeTree(self)
        self.stack.addWidget(self.tree)
        lay.addWidget(self.stack, 1)
        self.setAcceptDrops(True)
        for w in (self, self.stack, self.hint, self.drop, self.tree.viewport()):
            w.installEventFilter(self)

        self.dialog = None
        self._drag_at = 0.0          # time of the last parameter drag event over the panel
        self._is_hot = False
        self._node = None            # node shown in the editor
        self._watched = None         # node our BeingDeleted callback is on
        self._obj = None
        self._timer = QtCore.QTimer(self, singleShot=True, interval=100)
        self._timer.timeout.connect(self.refresh)
        self._tree_timer = QtCore.QTimer(self, singleShot=True, interval=80)
        self._tree_timer.timeout.connect(self._rebuild_tree)
        # /obj events miss a Controls node that comes back inside a subnet (Undo after it was moved
        # there by hand): a cheap look once a second
        self._seen = None
        self._poll = QtCore.QTimer(self, interval=1000)
        self._poll.timeout.connect(self._poll_controls)
        self._poll.start()
        try:
            hou.hipFile.addEventCallback(self._on_hip)
        except Exception:
            pass
        self._attach_obj()
        _panels.append(self)
        self.refresh()

    # ---- lifetime -------------------------------------------------------- #

    def shutdown(self):
        if self in _panels:
            _panels.remove(self)
        self._timer.stop()
        self._tree_timer.stop()
        self._poll.stop()
        try:
            hou.hipFile.removeEventCallback(self._on_hip)
        except Exception:
            pass
        self._detach_obj()
        # Unsubscribe before Qt destroys the panel and its timers.
        self._watch(None)
        self._drop_dialog()

    def _attach_obj(self):
        """Controls appear and go at any time (first Add to Controls, delete, undo, a new scene)."""
        self._detach_obj()
        obj = hou.node(ct.CONTROLS_PARENT)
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

    def _watch(self, node):
        if self._watched is not None:
            try:
                self._watched.removeEventCallback(self._NODE_EVENTS, self._on_node_event)
            except Exception:
                pass
        self._watched = None
        if node is not None:
            node.addEventCallback(self._NODE_EVENTS, self._on_node_event)
            self._watched = node

    # ---- Houdini events (UI only: nothing here touches the scene) --------- #

    def _on_obj_event(self, event_type, **kwargs):
        self._timer.start()

    def _on_node_event(self, event_type, **kwargs):
        if event_type != hou.nodeEventType.BeingDeleted:
            self._tree_timer.start()                  # controls added, moved, removed, undone
            return
        # drop the editor now, so it never holds a dead node; the timer finds what is left
        self._watched = None
        self._drop_dialog()
        self._timer.start()

    def _on_hip(self, event_type):
        if event_type in (hou.hipFileEventType.BeforeClear, hou.hipFileEventType.BeforeLoad):
            self._watch(None)
            self._drop_dialog()
        elif event_type in (hou.hipFileEventType.AfterClear, hou.hipFileEventType.AfterLoad,
                            hou.hipFileEventType.AfterMerge):
            self._attach_obj()
            self._timer.start()

    # ---- dropping parameters ---------------------------------------------- #

    def eventFilter(self, obj, event):
        """Parameter drags over the strip (or the empty panel): a drop adds the parms."""
        t = event.type()
        try:
            if t in (QtCore.QEvent.DragEnter, QtCore.QEvent.DragMove, QtCore.QEvent.Drop):
                mime = event.mimeData()
                if t == QtCore.QEvent.DragEnter:
                    _LAST_DROP.clear()
                    _LAST_DROP.update(formats=list(mime.formats()) if mime else [], widget=type(obj).__name__,
                                      text=[bytes(mime.data(f)).decode("utf-8", "replace")[:300]
                                            for f in (PARM_MIME, CHANNEL_MIME) if mime and mime.hasFormat(f)])
                if not _is_parm_drag(mime):
                    return False
                event.setDropAction(Qt.CopyAction)
                event.accept()
                if t == QtCore.QEvent.Drop:
                    self._drag_at = 0.0
                    self._hot(False)
                    paths = dropped_paths(mime)
                    _LAST_DROP["dropped"] = paths
                    self._after_drag(lambda: self._add(paths))
                else:
                    self._drag_at = time.time()
                    self._hot(True)
                return True
            if t == QtCore.QEvent.DragLeave:
                self._drag_at = 0.0
                self._hot(False)
        except Exception:
            pass
        return False

    def _after_drag(self, fn):
        """Run fn once Houdini has finished the drag. Changing Controls (and so the editor in this
        panel) while Houdini was still delivering the drop crashed Houdini 21.0 in
        UI_WinReceiver::receive: a QTimer(0) fires inside the drag's own event loop. So: first
        Houdini's idle queue (after the drag's event), then a moment more."""
        def later():
            QtCore.QTimer.singleShot(150, fn)
        if hou.isUIAvailable():
            try:
                import hdefereval
                hdefereval.executeDeferred(later)
                return
            except ImportError:
                pass
        later()

    def _poll_controls(self):
        try:
            seen = (tuple(n.path() for n in ct.all_controls()), self.shown_node() is not None)
        except Exception:
            return
        if seen != self._seen:
            self._seen = seen
            self._timer.start()

    def _dragging(self):
        """A parameter drag is over the panel now (no rebuilding under it)."""
        return time.time() - self._drag_at < 0.5

    def _add(self, paths):
        try:
            ct.drop_parms(paths)
        finally:
            self._timer.start()

    def _hot(self, on):
        """Orange while a parameter is dragged over the drop place (styles change only on a
        change, not on every move of the mouse)."""
        if self._is_hot == on:
            return
        self._is_hot = on
        self.drop.setStyleSheet(_DROP_HOT if on else _DROP_STYLE)
        self.hint.setStyleSheet("color: rgb(230, 140, 40);" if on else "")

    # ---- showing ---------------------------------------------------------- #

    def refresh(self):
        if self._dragging():                         # never rebuild under a drag: try again later
            self._timer.start()
            return
        try:
            nodes = ct.all_controls()
        except Exception:
            nodes = []
        node = self._node if self._node is not None and _alive(self._node) and \
            any(n.path() == self._node.path() for n in nodes) else ct.primary_controls(False)
        self.picker.blockSignals(True)
        self.picker.clear()
        for n in nodes:
            self.picker.addItem(n.name(), n.path())
        if node is not None:
            self.picker.setCurrentIndex(max(0, self.picker.findData(node.path())))
        self.picker.blockSignals(False)
        self.bar.setVisible(len(nodes) > 1)
        self._show(node)

    def _on_pick(self, index):
        node = hou.node(self.picker.itemData(index) or "")
        if node is not None:
            self._show(node)

    def shown_node(self):
        return self._node if self.dialog is not None and self._node is not None and _alive(self._node) else None

    def _show(self, node):
        if node is None:
            self._watch(None)
            self._drop_dialog()
            self._node = None
            return
        if self.shown_node() is not None and self._node.path() == node.path():
            return
        self._watch(node)
        self._node = node
        try:
            if self.dialog is None:
                self.dialog = hou.qt.ParmDialog(node, False, False)
                self.stack.addWidget(self.dialog)
            else:
                self.dialog.setNode(node)
            self.drop_box.show()
            self._show_body()
        except Exception:
            self._drop_dialog()
            self.hint.setText("Parameters of %s can't be shown here." % node.path())

    def _show_body(self):
        """The editor, or the Arrange tree, or the hint when there is nothing to show."""
        if self.dialog is None:
            self.stack.setCurrentWidget(self.hint)
        elif self.arrange_btn.isChecked():
            self._rebuild_tree()
            self.stack.setCurrentWidget(self.tree)
        else:
            self.stack.setCurrentWidget(self.dialog)

    # ---- Arrange ------------------------------------------------------------ #

    def _set_arrange(self, on):
        self._show_body()

    def _control_item(self, node, name):
        pt = node.parmTuple(name)
        t = pt.parmTemplate() if pt is not None else None
        it = QtWidgets.QTreeWidgetItem([t.label() if t is not None else name])
        it.setData(0, Qt.UserRole, ["control", name])
        it.setFlags(_MOVABLE)
        if t is not None:
            it.setToolTip(0, t.tags().get(ct.TAG_SOURCE, name))
        return it

    def _rebuild_tree(self):
        """Tabs > node groups > controls, from the node (keeps the selection by key)."""
        if not self.arrange_btn.isChecked():
            return
        if self._dragging():
            self._tree_timer.start()
            return
        node = self.shown_node()
        keep = [list(i.data(0, Qt.UserRole)) for i in self.tree.selectedItems()]
        self.tree.clear()
        if node is None:
            return
        try:
            lay = ct.layout(node)
        except Exception:
            return
        bold = QtGui.QFont(self.tree.font())
        bold.setBold(True)
        for fname, label, entries in lay:
            fi = QtWidgets.QTreeWidgetItem([label])
            fi.setData(0, Qt.UserRole, ["folder", fname])
            fi.setFont(0, bold)
            fi.setFlags(_TAB)
            self.tree.addTopLevelItem(fi)
            for e in entries:
                if e[0] == "section":
                    si = QtWidgets.QTreeWidgetItem([e[3]])
                    si.setData(0, Qt.UserRole, ["section", e[1]])
                    si.setFont(0, bold)
                    si.setFlags(_MOVABLE)
                    si.setToolTip(0, e[2])
                    try:
                        si.setIcon(0, hou.qt.Icon(hou.node(e[2]).type().icon(), 16, 16))
                    except Exception:
                        pass
                    fi.addChild(si)
                    for name in e[4]:
                        si.addChild(self._control_item(node, name))
                elif e[0] == "control":
                    fi.addChild(self._control_item(node, e[1]))
        self.tree.expandAll()
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value():
            if list(it.value().data(0, Qt.UserRole)) in keep:
                it.value().setSelected(True)
            it += 1

    def arrange(self, item, target, where):
        """A drop in the tree: move a node group or a control (one undo step)."""
        node = self.shown_node()
        if node is None:
            return
        try:
            lay = ct.layout(node)
            new = ct.arrange_move(lay, item, target, where)
        except ct.ControlsError:
            return
        if new != lay:
            ct._run("arrange", lambda: ct.set_layout(node, new))
        self._rebuild_tree()

    def remove_selected(self):
        """Delete / Remove from Controls on the selected controls and node groups: the parms get
        the controls' values and animation back (one undo step)."""
        node = self.shown_node()
        if node is None:
            return
        groups = {e[1]: e[4] for f in ct.layout(node) for e in f[2] if e[0] == "section"}
        names = []
        for it in self.tree.selectedItems():
            kind, key = it.data(0, Qt.UserRole)
            names += [key] if kind == "control" else groups.get(key, []) if kind == "section" else []
        names = list(dict.fromkeys(names))
        if not names:
            return
        res = {}

        def work():
            res["r"] = ct.remove_controls(node, names)
            return True
        if ct._run("remove", work):
            ct._status("IK Controls: removed %d control(s), the parameters got their values back" % len(names))
            ct._show_warnings("Removed, but check these:", res["r"][1])
        self._rebuild_tree()

    def _tree_menu(self, pos):
        it = self.tree.itemAt(pos)
        if it is not None and not it.isSelected():
            self.tree.clearSelection()
            it.setSelected(True)
        menu = QtWidgets.QMenu(self.tree)
        if it is not None and it.data(0, Qt.UserRole)[0] in ("control", "folder"):
            kind, key = it.data(0, Qt.UserRole)
            menu.addAction("Rename...", lambda: self.rename(kind, key))
        if any(i.data(0, Qt.UserRole)[0] in ("control", "section") for i in self.tree.selectedItems()):
            menu.addAction("Remove from Controls", self.remove_selected)
        if not menu.isEmpty():
            menu.exec(self.tree.viewport().mapToGlobal(pos))

    def rename(self, kind, key):
        """Rename... in the tree: the same dialogs as right-click > IK Controls on a parameter
        (Label and Name of a control, the name of a tab). One undo step."""
        node = self.shown_node()
        if node is None:
            return
        if kind == "control" and node.parmTuple(key) is not None:
            ct.menu_rename({"parms": tuple(node.parmTuple(key))})
        elif kind == "folder":
            ct.rename_folder_dialog(node, key)
        self._tree_timer.start()

    def _drop_dialog(self):
        self.drop_box.hide()                       # the whole empty panel takes drops
        self.stack.setCurrentWidget(self.hint)
        self.hint.setText(HINT)
        if self.dialog is not None:
            self.stack.removeWidget(self.dialog)
            self.dialog.deleteLater()
            self.dialog = None
