"""Snippets Library. Preferences stores the selected library path in ik_snippets.json."""
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile

import hou
from hutil.Qt import QtCore, QtGui, QtWidgets

from . import backups, nodes, store, tabmenu, vexedit
from .nodes import SnippetError, append_below, sanitize_node_name, wrangle_entry
from .store import (
    DEFAULT_LIBRARY_PATH, ENTRY_KEYS, GENERAL_CATEGORY, WRANGLE_TYPE_LABELS, WRANGLE_TYPES,
    LibraryError, _empty_library, context_label, load_library, load_settings,
    merge_library, normalize_library, parse_library, read_bytes, safe_file_name,
    save_library, save_settings, write_file_atomic)

DATA_DIR = os.path.join(hou.homeHoudiniDirectory(), "ik_data", "snippets")

# "category" | "entry" | "recent" / "trash" (the Recent and Recently Deleted rows) |
# "trashed" (an entry in Recently Deleted)
KIND_ROLE = QtCore.Qt.UserRole
ID_ROLE = QtCore.Qt.UserRole + 1        # entry uuid
NAME_ROLE = QtCore.Qt.UserRole + 2      # last committed text (for rename revert)
IN_RECENT_ROLE = QtCore.Qt.UserRole + 3  # True on the copy of an entry shown under Recent

RECENT_LABEL = "Recent"
TRASH_LABEL = "Recently Deleted"


def _lines(text):
    """Text as a text field gives it back: line ends as \\n (a field turns \\r\\n into \\n,
    which is no edit)."""
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def is_virtual(item):
    """Rows of Recent and Recently Deleted: views of entries, not places in the library."""
    return (item.data(0, KIND_ROLE) in ("recent", "trash", "trashed") or
            bool(item.data(0, IN_RECENT_ROLE)))


# ---------------------------------------------------------------------------
# persistence
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _event_pos(event):
    try:
        return event.position().toPoint()
    except AttributeError:
        return event.pos()


def warn(parent, text):
    QtWidgets.QMessageBox.warning(parent, "Snippets Library", text)


def confirm(parent, text):
    result = QtWidgets.QMessageBox.question(
        parent, "Snippets Library", text,
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
    return result == QtWidgets.QMessageBox.Yes


def show_in_file_browser(path, select=False):
    """Open a folder (or, with select, the folder of a file with the file selected)."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path] if select else ["open", path])
    elif sys.platform.startswith("win"):
        path = os.path.normpath(path)
        subprocess.Popen(["explorer", "/select,", path] if select else ["explorer", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path) if select else path])


# ---------------------------------------------------------------------------
# drag and drop with Houdini
#
# Out of the library: Houdini's Network Editor does not take a drag from a Python panel. While
# a drag of ours hovers a Network Editor, an application event filter answers for it (the same
# way as ik_materials), and the panel acts on the drop once the drag is over.
# Into the library: a node dragged out of a Network Editor carries its path
# (hou.qt.mimeType.nodePath, tab separated), the way ik_controls takes parameters. The action
# runs after the drag: changing things while Houdini still delivers its drop crashed
# Houdini 21.0.
# ---------------------------------------------------------------------------

NODE_PATH_MIME = "application/sidefx-houdini-node.path"    # hou.qt.mimeType.nodePath
ENTRY_MIME = "application/x-ik-snippets-entries"            # our own drags; Houdini ignores it
_LAST_DROP = {}             # what the last drag from Houdini carried (to check what it sends)
_button_state = []          # macOS CGEventSourceButtonState, looked up once


def alive(widget):
    """Is the Qt side of widget still there? (A panel can be closed while a timer waits.)"""
    try:
        import shiboken6
        return shiboken6.isValid(widget)
    except ImportError:
        return True


def after_drag(fn, owner):
    """Run fn once Houdini has finished the drag: Houdini's idle queue first, then a moment more.
    Not at all when owner (the widget fn works on) was closed in the meantime."""
    def run():
        if alive(owner):
            fn()

    def later():
        QtCore.QTimer.singleShot(150, run)
    if hou.isUIAvailable():
        try:
            import hdefereval
            hdefereval.executeDeferred(later)
            return
        except ImportError:
            pass
    later()


def left_button_down():
    """Is the left mouse button physically down right now? (Qt's own state is stale after a native
    drag, and Esc ends a drag with the button still held.)"""
    if sys.platform == "darwin":
        try:
            if not _button_state:
                import ctypes
                cg = ctypes.cdll.LoadLibrary(
                    "/System/Library/Frameworks/ApplicationServices.framework/"
                    "ApplicationServices")
                cg.CGEventSourceButtonState.restype = ctypes.c_bool
                cg.CGEventSourceButtonState.argtypes = [ctypes.c_int32, ctypes.c_uint32]
                _button_state.append(cg.CGEventSourceButtonState)
            return bool(_button_state[0](0, 0))
        except Exception:
            pass
    return bool(QtWidgets.QApplication.mouseButtons() & QtCore.Qt.LeftButton)


def dropped_node_paths(mime):
    if mime is None or not mime.hasFormat(NODE_PATH_MIME):
        return []
    text = bytes(mime.data(NODE_PATH_MIME)).decode("utf-8", "replace")
    return [path for path in re.split(r"[\t\r\n]+", text) if path.strip()]


def dropped_nodes(paths):
    """The nodes a drag from a Network Editor carried, all from one network. When a dragged node
    is selected, the rest of the selection in its network goes along (Houdini moves them all)."""
    # not "/" and not the managers under it (/obj, /out...): those are no node trees
    nodes = [n for n in (hou.node(p) for p in paths)
             if n is not None and n.parent() is not None and n.parent().parent() is not None]
    if not nodes:
        return []
    parent = nodes[0].parent()
    nodes = [n for n in nodes if n.parent() == parent]
    if any(n.isSelected() for n in nodes):
        nodes += [n for n in parent.selectedChildren() if n not in nodes]
    return nodes


def network_under_cursor():
    try:
        tab = hou.ui.paneTabUnderCursor()
    except hou.Error:
        return None
    if tab is not None and tab.type() == hou.paneTabType.NetworkEditor:
        return tab
    return None


def drop_point(editor):
    """(editor, network position of the cursor, node under the cursor) at the moment of a drop."""
    try:
        position = editor.cursorPosition()
    except hou.Error:
        return editor, None, None
    target = None
    try:
        screen = editor.posToScreen(position)
        for item, _part, _index in editor.networkItemsInBox(screen, screen, for_select=True):
            if isinstance(item, hou.Node):
                target = item
                break
    except hou.Error:
        pass
    return editor, position, target


class NetworkDropFilter(QtCore.QObject):
    """Lives on the application for the length of one drag out of the library. While the drag
    hovers a Network Editor the move is accepted (the cursor gets its + badge, and macOS does not
    play its "the item flies back" animation) and the drop point is kept. Everywhere else Houdini
    and the panel handle the drag themselves."""

    def __init__(self, parent=None):
        super(NetworkDropFilter, self).__init__(parent)
        self.drop = None            # drop_point() of the drop, once it happened

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind != QtCore.QEvent.DragMove and kind != QtCore.QEvent.Drop:
            return False
        # obj is only asked this one thing: PySide's wrapper for a Houdini widget does not
        # survive much (ik_materials)
        if not obj.isWidgetType():
            return False            # the same event on its way through the QWindow
        editor = network_under_cursor()
        if editor is None:
            return False            # also our own list: the pane under the cursor is the panel
        event.setDropAction(QtCore.Qt.CopyAction)
        event.accept()
        if kind == QtCore.QEvent.Drop:
            self.drop = drop_point(editor)
        return True


# ---------------------------------------------------------------------------
# tree widget with constrained internal drag & drop
# ---------------------------------------------------------------------------

class LibraryTree(QtWidgets.QTreeWidget):
    """Categories are top-level items, entries are their children.

    Drag & drop rules: categories reorder at the top level only; entries can
    be dropped onto a category or between entries, never at the top level.
    Entries dragged out onto a Network Editor are used there (the section's
    drop_on_network); nodes dragged in from a Network Editor are added to the
    library (the section's add_nodes), on the tabs that take nodes.
    """

    order_changed = QtCore.Signal()

    def __init__(self, columns, section, parent=None):
        super(LibraryTree, self).__init__(parent)
        self.section = section
        self.setColumnCount(len(columns))
        self.setHeaderLabels(columns)
        self.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setDropIndicatorShown(True)
        self.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setIndentation(16)

    # -- out of the library -------------------------------------------------

    def startDrag(self, supported_actions):
        items = self.selectedItems()
        if not items:
            return
        mime = self.model().mimeData(self.selectedIndexes())     # the list's own move
        drag = QtGui.QDrag(self)
        drag.setMimeData(mime)
        rect = self.visualItemRect(items[0])
        drag.setPixmap(self.viewport().grab(rect))
        drag.setHotSpot(QtCore.QPoint(12, rect.height() // 2))
        entry_ids = [item.data(0, ID_ROLE) for item in items
                     if item.data(0, KIND_ROLE) == "entry"]
        panel = self.section.panel
        panel.drag_depth += 1               # no reload of the lists under a drag
        try:
            if len(entry_ids) != len(items):
                # categories move within the list only
                drag.exec(QtCore.Qt.MoveAction, QtCore.Qt.MoveAction)
                return
            mime.setData(ENTRY_MIME, "\t".join(entry_ids).encode("utf-8"))
            app = QtWidgets.QApplication.instance()
            net_filter = NetworkDropFilter()
            app.installEventFilter(net_filter)
            try:
                # the items are never removed here, whatever the result: a move inside the
                # list is done by QTreeWidget.dropEvent itself
                drag.exec(QtCore.Qt.MoveAction | QtCore.Qt.CopyAction, QtCore.Qt.MoveAction)
            finally:
                app.removeEventFilter(net_filter)
        finally:
            panel.drag_depth -= 1
        inside = self.rect().contains(self.mapFromGlobal(QtGui.QCursor.pos()))
        if not inside:
            # no mouse moves reached the list during the drag: drop its stale hover highlight
            QtWidgets.QApplication.sendEvent(self.viewport(), QtCore.QEvent(QtCore.QEvent.Leave))
        drop = net_filter.drop
        if drop is None:
            # fallback for a Network Editor the filter did not get to answer for;
            # the button still down = the drag was cancelled with Esc, not dropped
            editor = None if inside or left_button_down() else network_under_cursor()
            if editor is not None:
                drop = drop_point(editor)
        if drop is not None:
            entries = [e for e in (self.section.entry_by_id(i) for i in entry_ids)
                       if e is not None]
            if entries:
                self.section.drop_on_network(entries, *drop)

    # -- into the library ---------------------------------------------------

    def _takes_nodes(self, event):
        """Accept a node drag from a Network Editor, on the tabs that take nodes."""
        mime = event.mimeData()
        if (event.source() is self or not self.section.takes_nodes or
                mime is None or not mime.hasFormat(NODE_PATH_MIME)):
            return False
        event.setDropAction(QtCore.Qt.CopyAction)
        event.accept()
        return True

    def category_at(self, pos):
        item = self.itemAt(pos)
        if item is None or is_virtual(item):
            return None
        if item.data(0, KIND_ROLE) == "entry":
            item = item.parent()
        return item.text(0)

    def dragEnterEvent(self, event):
        self.section.panel.drag_seen = time.time()
        if event.source() is not self:
            mime = event.mimeData()
            _LAST_DROP.clear()
            _LAST_DROP["formats"] = list(mime.formats()) if mime is not None else []
        if not self._takes_nodes(event):
            super(LibraryTree, self).dragEnterEvent(event)

    def dragMoveEvent(self, event):
        self.section.panel.drag_seen = time.time()
        if not self._takes_nodes(event):
            super(LibraryTree, self).dragMoveEvent(event)

    def dropEvent(self, event):
        if self._takes_nodes(event):
            paths = dropped_node_paths(event.mimeData())
            category = self.category_at(_event_pos(event))
            _LAST_DROP["dropped"] = paths
            section = self.section
            after_drag(lambda: section.add_nodes(paths, category), section)
            return
        dragged = self.selectedItems()
        kinds = {item.data(0, KIND_ROLE) for item in dragged}
        target = self.itemAt(_event_pos(event))
        # Recent and Recently Deleted are views: nothing is moved into, out of or inside them
        if (len(kinds) != 1 or any(is_virtual(item) for item in dragged) or
                (target is not None and is_virtual(target))):
            event.ignore()
            return
        kind = kinds.pop()

        indicator = self.dropIndicatorPosition()
        on_item = indicator == QtWidgets.QAbstractItemView.OnItem

        if kind == "category":
            # only reordering among top-level items
            if target is not None and (
                    target.data(0, KIND_ROLE) == "entry" or on_item):
                event.ignore()
                return
        else:
            if target is None:
                event.ignore()
                return
            target_kind = target.data(0, KIND_ROLE)
            if target_kind == "category" and not on_item:
                event.ignore()
                return
            if target_kind == "entry" and on_item:
                event.ignore()
                return

        super(LibraryTree, self).dropEvent(event)
        self.order_changed.emit()


# ---------------------------------------------------------------------------
# shared section logic (wrangles / notes)
# ---------------------------------------------------------------------------

class LibrarySection(QtWidgets.QWidget):
    """One tab: a category tree of entries plus an editor form below."""

    entries_key = ""
    categories_key = ""
    tree_columns = ("Name",)
    takes_nodes = False         # nodes dragged in from a Network Editor are added (add_nodes)

    def __init__(self, panel, parent=None):
        super(LibrarySection, self).__init__(parent)
        self.panel = panel
        self._building = False

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        layout.addWidget(splitter, 1)

        # left column: filter/category bar + saved entries tree
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        bar = QtWidgets.QHBoxLayout()
        self.filter_field = QtWidgets.QLineEdit()
        self.filter_field.setPlaceholderText("Filter...")
        self.filter_field.setClearButtonEnabled(True)
        self.filter_field.textChanged.connect(self.apply_filter)
        add_cat_btn = QtWidgets.QPushButton("+ Category")
        add_cat_btn.clicked.connect(self.add_category)
        bar.addWidget(self.filter_field, 1)
        bar.addWidget(add_cat_btn)
        left_layout.addLayout(bar)

        self.tree = LibraryTree(self.tree_columns, self)
        self.tree.order_changed.connect(self.sync_from_tree)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)
        self.tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        left_layout.addWidget(self.tree, 1)
        splitter.addWidget(left)

        # right column: name + code editor
        editor = self.build_editor()
        splitter.addWidget(editor)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)

    # -- data access --------------------------------------------------------

    @property
    def data(self):
        return self.panel.data

    def entries(self):
        return self.data[self.entries_key]

    def categories(self):
        return self.data[self.categories_key]

    def entry_by_id(self, entry_id):
        for entry in self.entries():
            if entry["id"] == entry_id:
                return entry
        return None

    # -- tree construction --------------------------------------------------

    def rebuild_tree(self, keep_selection=False, editor_clean=None):
        """Fill the tree from the data. keep_selection: the selected entry stays selected; the
        editor keeps what is typed in it, and takes the new version of the entry only when it
        had no unsaved edits (a reload from disk). editor_clean: whether it had none, told by a
        caller that has already put the new library in place (then the editor can no longer
        be compared with the old version here)."""
        kept = None
        current = self.current_item()
        if keep_selection and current is not None and current.data(0, KIND_ROLE) == "entry":
            kept = current.data(0, ID_ROLE)
        if editor_clean is None:
            editor_clean = not self.editor_changes()
        editor_clean = kept is not None and editor_clean
        trash_open = any(self.tree.topLevelItem(i).data(0, KIND_ROLE) == "trash" and
                         self.tree.topLevelItem(i).isExpanded()
                         for i in range(self.tree.topLevelItemCount()))
        self._building = True
        self.tree.clear()
        recent = [e for e in (self.entry_by_id(i) for i in
                              store.recent_ids(self.panel.settings, self.entries_key)) if e]
        if recent:
            header = self._make_virtual_item(RECENT_LABEL, "recent")
            for entry in recent:
                item = self._make_entry_item(entry)
                item.setData(0, IN_RECENT_ROLE, True)
                item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable |
                              QtCore.Qt.ItemIsDragEnabled)
                header.addChild(item)
        cat_items = {}
        for cat in self.categories():
            cat_items[cat] = self._make_category_item(cat)
        for entry in self.entries():
            cat = entry.get("category") or GENERAL_CATEGORY
            if cat not in cat_items:
                self.categories().append(cat)
                cat_items[cat] = self._make_category_item(cat)
            item = self._make_entry_item(entry)
            cat_items[cat].addChild(item)
        self.tree.expandAll()
        trashed = store.trash_items(self.data, self.entries_key)
        if trashed:
            header = self._make_virtual_item(TRASH_LABEL, "trash")
            for trash_item in sorted(trashed, key=lambda t: t["deleted"], reverse=True):
                header.addChild(self._make_trashed_item(trash_item))
            header.setExpanded(trash_open)
        # fit columns to the longest entry, with some headroom
        for col in range(self.tree.columnCount()):
            self.tree.resizeColumnToContents(col)
        self.tree.setColumnWidth(0, self.tree.columnWidth(0) + 40)
        self.update_item_looks()
        if kept is not None:
            self.select_entry(kept)         # still _building: the editor is left alone
            entry = self.entry_by_id(kept)
            if editor_clean and entry is not None and self.editor_changes():
                self.load_entry_to_editor(entry)    # changed elsewhere, nothing typed here
        self._building = False
        self.apply_filter(self.filter_field.text())
        self.update_save_state()

    def _dim(self, item):
        color = self.tree.palette().color(QtGui.QPalette.Disabled, QtGui.QPalette.Text)
        for col in range(self.tree.columnCount()):
            item.setForeground(col, QtGui.QBrush(color))

    def _make_virtual_item(self, label, kind):
        item = QtWidgets.QTreeWidgetItem([label])
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        item.setData(0, KIND_ROLE, kind)
        item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
        item.setFirstColumnSpanned(True)
        self._dim(item)
        self.tree.addTopLevelItem(item)
        return item

    def _make_trashed_item(self, trash_item):
        entry = trash_item["entry"]
        item = QtWidgets.QTreeWidgetItem(self.entry_columns(entry))
        item.setData(0, KIND_ROLE, "trashed")
        item.setData(0, ID_ROLE, entry["id"])
        item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
        deleted = trash_item["deleted"].replace("T", " ")[:16]
        item.setToolTip(0, "Deleted %s, kept %d days. Right-click: Restore." % (
            deleted, store.TRASH_DAYS))
        self._dim(item)
        return item

    def update_item_looks(self):
        """Hook for a tab to grey out rows (Presets: the ones that do not fit the network)."""
        pass

    def _make_category_item(self, name):
        item = QtWidgets.QTreeWidgetItem([name])
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        item.setData(0, KIND_ROLE, "category")
        item.setData(0, NAME_ROLE, name)
        item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable |
                      QtCore.Qt.ItemIsEditable | QtCore.Qt.ItemIsDragEnabled |
                      QtCore.Qt.ItemIsDropEnabled)
        item.setFirstColumnSpanned(True)
        self.tree.addTopLevelItem(item)
        return item

    def _make_entry_item(self, entry):
        item = QtWidgets.QTreeWidgetItem(self.entry_columns(entry))
        item.setData(0, KIND_ROLE, "entry")
        item.setData(0, ID_ROLE, entry["id"])
        item.setData(0, NAME_ROLE, entry["name"])
        item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable |
                      QtCore.Qt.ItemIsEditable | QtCore.Qt.ItemIsDragEnabled)
        tooltip = self.entry_tooltip(entry)
        if tooltip:
            item.setToolTip(0, tooltip)
        return item

    # -- persistence --------------------------------------------------------

    def sync_from_tree(self):
        """Rebuild category and entry order from the current tree state."""
        by_id = {e["id"]: e for e in self.entries()}
        categories = []
        entries = []
        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            cat_item = root.child(i)
            if is_virtual(cat_item):
                continue
            cat_name = cat_item.text(0)
            categories.append(cat_name)
            for j in range(cat_item.childCount()):
                child = cat_item.child(j)
                entry = by_id.get(child.data(0, ID_ROLE))
                if entry is not None:
                    entry["category"] = cat_name
                    entries.append(entry)
        self.data[self.categories_key] = categories
        self.data[self.entries_key] = entries
        self.panel.save()

    # -- selection helpers --------------------------------------------------

    def current_item(self):
        items = self.tree.selectedItems()
        return items[0] if items else None

    def current_entry(self):
        item = self.current_item()
        if item is not None and item.data(0, KIND_ROLE) == "entry":
            return self.entry_by_id(item.data(0, ID_ROLE))
        return None

    def target_category(self):
        item = self.current_item()
        if item is not None and not is_virtual(item):
            if item.data(0, KIND_ROLE) == "category":
                return item.text(0)
            return item.parent().text(0)
        cats = self.categories()
        return cats[0] if cats else GENERAL_CATEGORY

    def trashed_entry(self, entry_id):
        for trash_item in store.trash_items(self.data, self.entries_key):
            if trash_item["entry"]["id"] == entry_id:
                return trash_item["entry"]
        return None

    # -- categories ---------------------------------------------------------

    def add_category(self):
        if not self.panel.writable():
            return
        name, ok = QtWidgets.QInputDialog.getText(
            self, "New Category", "Category name:")
        name = name.strip()
        if not ok or not name:
            return
        if name in self.categories():
            warn(self, "Category '%s' already exists." % name)
            return
        self.categories().append(name)
        self.panel.save()
        self.rebuild_tree()

    def delete_item(self, item):
        if not self.panel.writable():
            return
        kind = item.data(0, KIND_ROLE)
        if kind == "trashed":
            self.delete_forever([item.data(0, ID_ROLE)])
            return
        if kind in ("recent", "trash"):
            return
        if kind == "entry":
            entry = self.entry_by_id(item.data(0, ID_ROLE))
            if entry is None:
                return
            # no question: it goes to Recently Deleted and comes back with Restore
            self.panel.backup(force=True)
            store.move_to_trash(self.data, self.entries_key, entry)
        else:
            name = item.text(0)
            if len(self.categories()) <= 1:
                warn(self, "Cannot delete the last category.")
                return
            has_children = item.childCount() > 0
            if has_children:
                if not confirm(self, "Delete category '%s'?\n"
                               "Its items will be moved to the first "
                               "remaining category." % name):
                    return
            self.panel.backup(force=True)
            self.categories().remove(name)
            fallback = self.categories()[0]
            for entry in self.entries():
                if entry.get("category") == name:
                    entry["category"] = fallback
        self.panel.save()
        self.rebuild_tree()

    # -- Recently Deleted ---------------------------------------------------

    def restore_entry(self, entry_id):
        if not self.panel.writable():
            return
        restored = store.restore_from_trash(self.data, entry_id)
        if restored is None:
            return
        self.panel.save()
        self.rebuild_tree()
        self.select_entry(restored[1]["id"])

    def delete_forever(self, entry_ids, ask=True):
        """Take entries out of Recently Deleted for good (a preset's file goes too)."""
        if not self.panel.writable() or not entry_ids:
            return
        names = [e["name"] for e in (self.trashed_entry(i) for i in entry_ids) if e]
        if ask and not confirm(self, "Delete %s for good?\nA backup keeps the library as it is "
                               "now." % ("'%s'" % names[0] if len(names) == 1 else
                                         "%d entries" % len(names))):
            return
        self.panel.backup(force=True)
        for trash_item in store.drop_from_trash(self.data, set(entry_ids)):
            self.on_entry_deleted(trash_item["entry"])
        self.panel.save()
        self.rebuild_tree()

    def empty_trash(self):
        self.delete_forever([t["entry"]["id"] for t in
                             store.trash_items(self.data, self.entries_key)])

    def forget_recent(self, entry_ids=None):
        self.panel.settings["recent"] = store.forget_recent(
            self.entries_key, entry_ids).get("recent", {})
        self.rebuild_tree(keep_selection=True)

    def mark_used(self, entries):
        """Entries were just used (created in a network): Recent gets them on top."""
        ids = [e["id"] for e in entries if e.get("id")]
        if not ids:
            return
        self.panel.settings["recent"] = store.mark_used(self.entries_key, ids).get("recent", {})
        # later: this runs inside a double-click or right after a drag of the tree itself
        self.panel.when_idle(lambda: self.rebuild_tree(keep_selection=True))

    # -- signals ------------------------------------------------------------

    def _on_double_click(self, item, column):
        kind = item.data(0, KIND_ROLE)
        if kind == "category":
            self.tree.editItem(item, 0)
        elif kind == "entry":
            entry = self.entry_by_id(item.data(0, ID_ROLE))
            if entry is not None:
                self.on_entry_activated(entry)

    def _on_item_changed(self, item, column):
        if self._building or column != 0:
            return
        old_name = item.data(0, NAME_ROLE)
        new_name = item.text(0).strip()
        kind = item.data(0, KIND_ROLE)

        def revert():
            self._building = True
            item.setText(0, old_name)
            self._building = False

        if not new_name:
            revert()
            return
        if new_name == old_name:
            return                          # not a rename (a colour or tooltip changed)
        if kind == "category":
            siblings = [self.tree.topLevelItem(i).text(0)
                        for i in range(self.tree.topLevelItemCount())
                        if self.tree.topLevelItem(i) is not item]
            if new_name in siblings:
                warn(self, "Category '%s' already exists." % new_name)
                revert()
                return
            self._building = True
            item.setData(0, NAME_ROLE, new_name)
            self._building = False
            self.sync_from_tree()
        else:
            entry = self.entry_by_id(item.data(0, ID_ROLE))
            if entry is not None:
                entry["name"] = new_name
                self._building = True
                item.setData(0, NAME_ROLE, new_name)
                self._building = False
                self.panel.save()
                self._on_selection_changed()

    def _on_selection_changed(self):
        if self._building:
            return
        entry = self.current_entry()
        item = self.current_item()
        if entry is not None:
            self.load_entry_to_editor(entry)
        elif item is not None and item.data(0, KIND_ROLE) == "trashed":
            # a look at what was deleted (Save New makes a copy of it)
            trashed = self.trashed_entry(item.data(0, ID_ROLE))
            if trashed is not None:
                self.load_entry_to_editor(trashed)
        elif not self.tree.selectedItems():
            # click on empty space cleared the selection
            self.clear_editor()
        self.update_save_state()

    # -- Save Changes ---------------------------------------------------------

    def editor_changes(self):
        """Does the editor hold edits of the selected entry that are not saved? (For a tab
        whose editor can be saved into an entry; the others have none.)"""
        return False

    def update_save_state(self):
        """Save Changes is grey while there is nothing to save."""
        button = getattr(self, "save_changes_btn", None)
        if button is not None:
            button.setEnabled(self.editor_changes())

    def _make_save_changes_button(self, what):
        self.save_changes_btn = QtWidgets.QPushButton("Save Changes")
        self.save_changes_btn.setToolTip(
            "Save the edits to the selected %s (a backup keeps the old version)" % what)
        self.save_changes_btn.setEnabled(False)
        self.save_changes_btn.clicked.connect(self.update_selected)
        return self.save_changes_btn

    def _show_context_menu(self, pos):
        item = self.tree.itemAt(pos)
        kind = item.data(0, KIND_ROLE) if item is not None else None
        menu = QtWidgets.QMenu(self)
        actions = {}
        if kind == "trashed":
            actions[menu.addAction("Restore")] = lambda: self.restore_entry(item.data(0, ID_ROLE))
            actions[menu.addAction("Delete Forever...")] = lambda: self.delete_item(item)
        elif kind == "trash":
            actions[menu.addAction("Empty Recently Deleted...")] = self.empty_trash
        elif kind == "recent":
            actions[menu.addAction("Clear Recent")] = lambda: self.forget_recent()
        elif item is not None and item.data(0, IN_RECENT_ROLE):
            entry_id = item.data(0, ID_ROLE)
            actions[menu.addAction("Remove from Recent")] = lambda: self.forget_recent([entry_id])
            actions[menu.addAction("Delete")] = lambda: self.delete_item(item)
        else:
            if item is not None:
                actions[menu.addAction("Rename")] = lambda: self.tree.editItem(item, 0)
                actions[menu.addAction("Delete")] = lambda: self.delete_item(item)
            actions[menu.addAction("New Category...")] = self.add_category
        # while the menu is open Houdini goes on: a reload from disk now would pull the row
        # out from under the chosen action
        self.panel.drag_depth += 1
        try:
            chosen = menu.exec_(self.tree.viewport().mapToGlobal(pos))
        finally:
            self.panel.drag_depth -= 1
        if chosen in actions:
            actions[chosen]()

    # -- filter -------------------------------------------------------------

    def apply_filter(self, text):
        text = text.strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            cat_item = self.tree.topLevelItem(i)
            cat_match = text in cat_item.text(0).lower()
            any_child = False
            for j in range(cat_item.childCount()):
                child = cat_item.child(j)
                match = (not text or cat_match or
                         text in child.text(0).lower())
                child.setHidden(not match)
                any_child = any_child or match
            cat_item.setHidden(bool(text) and not cat_match and not any_child)

    # -- editor helpers -----------------------------------------------------

    def add_entry(self, entry, category=None):
        if not self.panel.writable():
            return
        entry["id"] = entry.get("id") or uuid.uuid4().hex
        entry["category"] = category or self.target_category()
        self.entries().append(entry)
        self.panel.save()
        self.rebuild_tree()
        self.select_entry(entry["id"])

    def _items_of(self, entry_id):
        """The rows of an entry: in its category first, then its copy under Recent."""
        found = []
        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            cat_item = root.child(i)
            for j in range(cat_item.childCount()):
                child = cat_item.child(j)
                if child.data(0, ID_ROLE) == entry_id and child.data(0, KIND_ROLE) == "entry":
                    found.append(child)
        return sorted(found, key=lambda c: bool(c.data(0, IN_RECENT_ROLE)))

    def select_entry(self, entry_id):
        items = self._items_of(entry_id)
        if items:
            self.tree.setCurrentItem(items[0])

    def refresh_entry_item(self, entry):
        self._building = True
        for child in self._items_of(entry["id"]):
            for col, value in enumerate(self.entry_columns(entry)):
                child.setText(col, value)
            child.setData(0, NAME_ROLE, entry["name"])
            tooltip = self.entry_tooltip(entry)
            if tooltip:
                child.setToolTip(0, tooltip)
        self._building = False

    # -- to be implemented by subclasses ------------------------------------

    def build_editor(self):
        raise NotImplementedError

    def entry_columns(self, entry):
        return [entry["name"]]

    def entry_tooltip(self, entry):
        return ""

    def on_entry_activated(self, entry):
        pass

    def drop_on_network(self, entries, editor, position, target):
        """Entries dragged out of the list landed on a Network Editor: position is the network
        position of the drop (None if unknown), target the node under it (or None)."""
        pass

    def add_nodes(self, paths, category):
        """Nodes dragged in from a Network Editor (their paths), dropped on category (or None)."""
        pass

    def load_entry_to_editor(self, entry):
        pass

    def clear_editor(self):
        pass

    def on_entry_deleted(self, entry):
        pass


# ---------------------------------------------------------------------------
# wrangles tab
# ---------------------------------------------------------------------------

class WranglesSection(LibrarySection):

    entries_key = "wrangles"
    categories_key = "wrangle_categories"
    tree_columns = ("Name", "Type")
    takes_nodes = True

    def build_editor(self):
        box = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        row = QtWidgets.QHBoxLayout()
        self.name_field = QtWidgets.QLineEdit()
        self.name_field.setPlaceholderText("Wrangle name")
        self.type_combo = QtWidgets.QComboBox()
        self.type_combo.addItems(WRANGLE_TYPE_LABELS)
        row.addWidget(QtWidgets.QLabel("Name"))
        row.addWidget(self.name_field, 1)
        row.addWidget(QtWidgets.QLabel("Type"))
        row.addWidget(self.type_combo)
        layout.addLayout(row)

        self.code_field = vexedit.CodeEditor()      # VEX colours and line numbers
        self.code_field.setPlaceholderText("// VEX code")
        font = QtGui.QFont("Menlo")
        font.setStyleHint(QtGui.QFont.Monospace)
        self.code_field.setFont(font)
        self.code_field.setTabStopDistance(
            4 * QtGui.QFontMetricsF(font).horizontalAdvance(" "))
        layout.addWidget(self.code_field, 1)

        # the stored values of the ch() parameters, one line (hidden when there are none)
        self.channels_label = QtWidgets.QLabel()
        self.channels_label.setStyleSheet("color: #999;")
        self.channels_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.channels_label.hide()
        self._grabbed_channels = None
        layout.addWidget(self.channels_label)

        buttons = QtWidgets.QHBoxLayout()
        from_node_btn = QtWidgets.QPushButton("From Selected Node")
        from_node_btn.setToolTip(
            "Grab name, type and VEX code from the wrangle node "
            "selected in the network editor")
        from_node_btn.clicked.connect(self.grab_from_node)
        save_btn = QtWidgets.QPushButton("Save New")
        save_btn.clicked.connect(self.save_new)
        buttons.addWidget(from_node_btn)
        buttons.addWidget(self._make_save_changes_button("wrangle"))
        buttons.addStretch(1)
        buttons.addWidget(save_btn)
        layout.addLayout(buttons)

        self.name_field.textChanged.connect(self.update_save_state)
        self.type_combo.currentIndexChanged.connect(self.update_save_state)
        self.code_field.textChanged.connect(self.update_save_state)
        return box

    def entry_columns(self, entry):
        return [entry["name"], entry.get("type", "Point")]

    def entry_tooltip(self, entry):
        code = entry.get("code", "")
        lines = code.splitlines()
        preview = "\n".join(lines[:20])
        if len(lines) > 20:
            preview += "\n..."
        return preview

    def load_entry_to_editor(self, entry):
        self.name_field.setText(entry["name"])
        entry_type = entry.get("type", "Point")
        if entry_type in WRANGLE_TYPE_LABELS:
            self.type_combo.setCurrentIndex(
                WRANGLE_TYPE_LABELS.index(entry_type))
        self.code_field.setPlainText(entry.get("code", ""))
        self._show_channels(entry.get("channels") or {})
        self._grabbed_channels = None

    def clear_editor(self):
        self.name_field.clear()
        self.code_field.clear()
        self._show_channels({})
        self._grabbed_channels = None

    def editor_changes(self):
        target = self.current_entry()
        if target is None:
            return False
        return (self.name_field.text().strip() != target["name"].strip() or
                self.type_combo.currentText() != target.get("type", "Point") or
                _lines(self.code_field.toPlainText()) != _lines(target.get("code", "")) or
                (self._grabbed_channels is not None and
                 self._grabbed_channels != (target.get("channels") or {})))

    def _show_channels(self, channels):
        text = nodes.describe_channels(channels)
        self.channels_label.setText("Channels: " + text if text else "")
        self.channels_label.setToolTip(text.replace(" · ", "\n"))
        self.channels_label.setVisible(bool(text))

    def _editor_entry(self):
        name = self.name_field.text().strip()
        if not name:
            warn(self, "Enter a wrangle name first.")
            return None
        entry = {
            "name": name,
            "type": self.type_combo.currentText(),
            "code": self.code_field.toPlainText(),
        }
        # From Selected Node also brought the node's channel values
        if self._grabbed_channels is not None:
            entry["channels"] = self._grabbed_channels
        return entry

    def save_new(self):
        entry = self._editor_entry()
        if entry is not None:
            self.add_entry(entry)

    def update_selected(self):
        target = self.current_entry()
        if target is None:
            warn(self, "Select a saved wrangle in the list first.")
            return
        entry = self._editor_entry()
        if entry is None:
            return
        self.panel.backup(force=True)       # the old code is replaced
        target.update(entry)
        self._grabbed_channels = None
        self.panel.save()
        self.refresh_entry_item(target)
        self.update_save_state()

    def grab_from_node(self):
        for node in hou.selectedNodes():
            if node.parm("snippet") is None:
                continue
            entry = wrangle_entry(node)
            self.name_field.setText(entry["name"])
            self.type_combo.setCurrentIndex(WRANGLE_TYPE_LABELS.index(entry["type"]))
            self.code_field.setPlainText(entry["code"])
            self._show_channels(entry["channels"])
            self._grabbed_channels = entry["channels"]
            self.update_save_state()
            return
        warn(self, "Select a wrangle node in the network editor first.")

    def add_nodes(self, paths, category):
        """Wrangle nodes dragged in from a Network Editor: one entry each."""
        wrangles = [n for n in dropped_nodes(paths) if nodes.is_wrangle(n)]
        if not wrangles:
            if paths:
                warn(self, "Only wrangle nodes go to Wrangles.\n"
                     "Drop node trees on the Presets tab.")
            return
        for node in wrangles:
            self.add_entry(wrangle_entry(node), category)

    def drop_on_network(self, entries, editor, position, target):
        """Wrangles dropped on a Network Editor: on a node they are wired below it, on empty
        space they land under the cursor; several dropped together make a chain."""
        parent = editor.pwd()
        if target is not None and (target.parent() != parent or
                                   not target.outputConnectors()):
            target = None
        with hou.undos.group("Snippets Library: Drop Wrangle"):
            previous = target
            for entry in entries:
                node = self.create_node(entry, parent)
                if node is None:
                    return
                if previous is not None and node.inputConnectors():
                    append_below(previous, node)
                elif position is not None:
                    node.setPosition(position - hou.Vector2(0.5, 0.15))
                else:
                    try:
                        node.setPosition(editor.visibleBounds().center())
                    except hou.Error:
                        pass
                previous = node
            node.setSelected(True, clear_all_selected=True)
        self.mark_used(entries)

    def create_node(self, entry, parent):
        """The wrangle node of an entry inside parent, with spare parameters for its ch() calls
        and their stored values. None (after a warning) when parent takes no such node."""
        try:
            return nodes.create_wrangle(entry, parent)
        except SnippetError as exc:
            warn(self, str(exc))
            return None

    def on_entry_activated(self, entry):
        """Double-click on a saved wrangle: create the node."""
        pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
        if pane is None:
            warn(self, "No network editor pane found.")
            return
        parent = pane.pwd()
        selected = [n for n in hou.selectedNodes() if n.parent() == parent]
        with hou.undos.group("Snippets Library: Create Wrangle"):
            node = self.create_node(entry, parent)
            if node is None:
                return
            if selected and node.inputConnectors():
                node.setFirstInput(selected[-1])
                node.moveToGoodPosition()
            else:
                try:
                    node.setPosition(pane.visibleBounds().center())
                except hou.Error:
                    pass
            node.setSelected(True, clear_all_selected=True)
        self.mark_used([entry])


# ---------------------------------------------------------------------------
# notes tab
# ---------------------------------------------------------------------------

class NotesSection(LibrarySection):

    entries_key = "notes"
    categories_key = "note_categories"
    tree_columns = ("Name",)

    def build_editor(self):
        box = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        row = QtWidgets.QHBoxLayout()
        self.name_field = QtWidgets.QLineEdit()
        self.name_field.setPlaceholderText("Note name")
        row.addWidget(QtWidgets.QLabel("Name"))
        row.addWidget(self.name_field, 1)
        layout.addLayout(row)

        self.text_field = QtWidgets.QPlainTextEdit()
        self.text_field.setPlaceholderText("Note text...")
        layout.addWidget(self.text_field, 1)

        buttons = QtWidgets.QHBoxLayout()
        save_btn = QtWidgets.QPushButton("Save New")
        save_btn.clicked.connect(self.save_new)
        buttons.addWidget(self._make_save_changes_button("note"))
        buttons.addStretch(1)
        buttons.addWidget(save_btn)
        layout.addLayout(buttons)

        self.name_field.textChanged.connect(self.update_save_state)
        self.text_field.textChanged.connect(self.update_save_state)
        return box

    def editor_changes(self):
        target = self.current_entry()
        if target is None:
            return False
        return (self.name_field.text().strip() != target["name"].strip() or
                _lines(self.text_field.toPlainText()) != _lines(target.get("text", "")))

    def entry_tooltip(self, entry):
        text = entry.get("text", "")
        lines = text.splitlines()
        preview = "\n".join(lines[:20])
        if len(lines) > 20:
            preview += "\n..."
        return preview

    def load_entry_to_editor(self, entry):
        self.name_field.setText(entry["name"])
        self.text_field.setPlainText(entry.get("text", ""))

    def clear_editor(self):
        self.name_field.clear()
        self.text_field.clear()

    def on_entry_activated(self, entry):
        self.load_entry_to_editor(entry)
        self.text_field.setFocus()

    def drop_on_network(self, entries, editor, position, target):
        """Notes dropped on a Network Editor become sticky notes under the cursor."""
        parent = editor.pwd()
        if position is None:
            try:
                position = editor.visibleBounds().center()
            except hou.Error:
                position = hou.Vector2(0, 0)
        with hou.undos.group("Snippets Library: Drop Note"):
            for index, entry in enumerate(entries):
                try:
                    sticky = parent.createStickyNote()
                except hou.PermissionError:
                    warn(self, "%s is a locked asset: nothing can be created inside it."
                         % parent.path())
                    return
                except hou.Error:
                    warn(self, "%s takes no sticky notes." % parent.path())
                    return
                sticky.setText(entry.get("text", ""))
                # the drop point is the note's top left corner; more notes go to the right
                size = sticky.size()
                sticky.setPosition(position + hou.Vector2(
                    index * (size[0] + 0.5), -size[1]))
        self.mark_used(entries)

    def _editor_entry(self):
        name = self.name_field.text().strip()
        if not name:
            warn(self, "Enter a note name first.")
            return None
        return {"name": name, "text": self.text_field.toPlainText()}

    def save_new(self):
        entry = self._editor_entry()
        if entry is not None:
            self.add_entry(entry)

    def update_selected(self):
        target = self.current_entry()
        if target is None:
            warn(self, "Select a saved note in the list first.")
            return
        entry = self._editor_entry()
        if entry is None:
            return
        self.panel.backup(force=True)       # the old text is replaced
        target.update(entry)
        self.panel.save()
        self.refresh_entry_item(target)
        self.update_save_state()


# ---------------------------------------------------------------------------
# presets tab (saved node trees)
# ---------------------------------------------------------------------------

class PresetsSection(LibrarySection):
    """Saved node selections, serialized with hou's native item format —
    parms, spare parms, wires, network boxes and sticky notes all survive.
    One .cpio file per preset in the presets/ folder next to the library."""

    entries_key = "presets"
    categories_key = "preset_categories"
    tree_columns = ("Name", "Context")
    takes_nodes = True

    def build_editor(self):
        box = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        row = QtWidgets.QHBoxLayout()
        self.name_field = QtWidgets.QLineEdit()
        self.name_field.setPlaceholderText("Preset name")
        row.addWidget(QtWidgets.QLabel("Name"))
        row.addWidget(self.name_field, 1)
        layout.addLayout(row)

        self.info_label = QtWidgets.QLabel()
        self.info_label.setWordWrap(True)
        self.info_label.setAlignment(QtCore.Qt.AlignTop)
        self.info_label.setStyleSheet("color: #999;")
        layout.addWidget(self.info_label, 1)
        self.clear_editor()

        buttons = QtWidgets.QHBoxLayout()
        save_btn = QtWidgets.QPushButton("Save Selection as New")
        save_btn.setToolTip("Save the nodes currently selected in the "
                            "network editor as a new preset")
        save_btn.clicked.connect(self.save_new)
        update_btn = QtWidgets.QPushButton("Update From Selection")
        update_btn.setToolTip("Re-capture the current node selection into "
                              "the preset selected in the list")
        update_btn.clicked.connect(self.update_selected)
        buttons.addStretch(1)
        buttons.addWidget(save_btn)
        buttons.addWidget(update_btn)
        layout.addLayout(buttons)
        return box

    # -- editor -------------------------------------------------------------

    def entry_columns(self, entry):
        return [entry["name"], context_label(entry.get("context", ""))]

    def entry_tooltip(self, entry):
        return "\n".join(entry.get("nodes", []))

    def update_item_looks(self):
        """Presets that do not fit the network being worked in (panel.network_context) are
        grey; they still paste where they fit."""
        context = self.panel.network_context
        dim = QtGui.QBrush(self.tree.palette().color(QtGui.QPalette.Disabled,
                                                     QtGui.QPalette.Text))
        contexts = dict((e["id"], e.get("context") or "") for e in self.entries())
        root = self.tree.invisibleRootItem()
        # a colour change is an itemChanged too: _building keeps it from being taken for a
        # rename (which saves the library)
        self._building, was_building = True, self._building
        try:
            for i in range(root.childCount()):
                cat_item = root.child(i)
                for j in range(cat_item.childCount()):
                    item = cat_item.child(j)
                    if item.data(0, KIND_ROLE) != "entry":
                        continue            # Recently Deleted is grey anyway
                    preset_ctx = contexts.get(item.data(0, ID_ROLE), "")
                    fits = not context or not preset_ctx or preset_ctx == context
                    for col in range(self.tree.columnCount()):
                        item.setData(col, QtCore.Qt.ForegroundRole, None if fits else dim)
                    item.setToolTip(1, "" if fits else "A %s preset: open a %s network to use "
                                    "it." % (context_label(preset_ctx), context_label(preset_ctx)))
        finally:
            self._building = was_building

    def load_entry_to_editor(self, entry):
        self.name_field.setText(entry["name"])
        nodes = entry.get("nodes", [])
        self.info_label.setText(
            "Context: %s\nNodes (%d): %s" % (
                context_label(entry.get("context", "")),
                len(nodes), ", ".join(nodes)))

    def clear_editor(self):
        self.name_field.clear()
        self.info_label.setText(
            "Drag nodes here from a network editor, or select them, enter "
            "a name and press 'Save Selection as New'.\n\n"
            "Drag a saved preset into a network editor (or double-click it) "
            "to paste its node tree. Works in any context (SOP, DOP, VOP, "
            "...) — the preset remembers where it came from.")

    # -- capture ------------------------------------------------------------

    def preset_path(self, entry):
        """The entry's file in presets/, or None when its name is not a plain file name."""
        name = safe_file_name(entry.get("file"))
        return os.path.join(self.panel.presets_dir, name) if name else None

    def _selection(self):
        nodes = hou.selectedNodes()
        if not nodes:
            warn(self, "Select some nodes in a network editor first.")
            return None
        # selection is per-network in Houdini; stale selections in other
        # networks are resolved in favor of the visible network editor
        by_parent = {}
        for node in nodes:
            by_parent.setdefault(node.parent(), []).append(node)
        if len(by_parent) == 1:
            parent = next(iter(by_parent))
        else:
            pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
            pwd = pane.pwd() if pane is not None else None
            if pwd in by_parent:
                parent = pwd
            else:
                warn(self, "Selected nodes live in several networks.\n"
                     "Open the network you want to capture in the "
                     "network editor.")
                return None
        nodes = by_parent[parent]
        # include selected network boxes / sticky notes from the same net
        items = [item for item in hou.selectedItems()
                 if item.parent() == parent]
        return parent, items, nodes

    def _capture(self, entry_id, filename, selection=None):
        """Save (parent, items, nodes) — the current selection by default — as a preset file."""
        if not self.panel.writable():
            return None
        selection = selection or self._selection()
        if selection is None:
            return None
        parent, items, nodes = selection
        filename = safe_file_name(filename) or (uuid.uuid4().hex + ".cpio")
        path = os.path.join(self.panel.presets_dir, filename)
        # an existing preset file is about to be overwritten (Update From Selection)
        self.panel.backup(force=os.path.exists(path))
        os.makedirs(self.panel.presets_dir, exist_ok=True)
        try:
            parent.saveItemsToFile(items, path)
        except hou.OperationFailed as exc:
            warn(self, "Failed to save the selection:\n%s" % exc)
            return None
        return {
            "id": entry_id,
            "context": parent.childTypeCategory().name(),
            "file": filename,
            "nodes": [n.name() for n in nodes],
        }

    def save_new(self):
        name = self.name_field.text().strip()
        if not name:
            warn(self, "Enter a preset name first.")
            return
        entry_id = uuid.uuid4().hex
        entry = self._capture(entry_id, entry_id + ".cpio")
        if entry is None:
            return
        entry["name"] = name
        self.add_entry(entry)

    def add_nodes(self, paths, category):
        """Nodes dragged in from a Network Editor become a new preset, named after the first one.
        Network boxes and sticky notes selected with them go along, as with the button."""
        nodes = dropped_nodes(paths)
        if not nodes:
            return
        parent = nodes[0].parent()
        items = list(nodes)
        if any(n.isSelected() for n in nodes):
            items += [item for item in hou.selectedItems()
                      if item.parent() == parent and not isinstance(item, hou.Node)]
        entry_id = uuid.uuid4().hex
        entry = self._capture(entry_id, entry_id + ".cpio", (parent, items, nodes))
        if entry is None:
            return
        entry["name"] = nodes[0].name().replace("_", " ")
        self.add_entry(entry, category)

    def update_selected(self):
        target = self.current_entry()
        if target is None:
            warn(self, "Select a saved preset in the list first.")
            return
        name = self.name_field.text().strip()
        if not name:
            warn(self, "Enter a preset name first.")
            return
        filename = safe_file_name(target.get("file")) or (target["id"] + ".cpio")
        captured = self._capture(target["id"], filename)
        if captured is None:
            return
        target.update(captured)
        target["name"] = name
        self.panel.save()
        self.refresh_entry_item(target)
        self.load_entry_to_editor(target)

    # -- paste --------------------------------------------------------------

    def on_entry_activated(self, entry):
        """Double-click on a preset: paste its node tree."""
        pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
        if pane is None:
            warn(self, "No network editor pane found.")
            return
        try:
            center = pane.visibleBounds().center()
        except hou.Error:
            center = None
        # the selection inside the undo step too: one Cmd+Z takes the paste away
        with hou.undos.group("Snippets Library: Paste Preset"):
            new_nodes = self.paste(entry, pane.pwd(), center)
            for index, node in enumerate(new_nodes or []):
                node.setSelected(True, clear_all_selected=(index == 0))
        if new_nodes is not None:
            self.mark_used([entry])

    def drop_on_network(self, entries, editor, position, target):
        """Presets dropped on a Network Editor: pasted around the cursor, several side by side."""
        if position is None:
            try:
                position = editor.visibleBounds().center()
            except hou.Error:
                position = None
        pasted = []
        with hou.undos.group("Snippets Library: Drop Preset"):
            for entry in entries:
                new_nodes = self.paste(entry, editor.pwd(), position)
                if new_nodes is None:
                    break
                pasted += new_nodes
                if position is not None and new_nodes:
                    right = max(n.position()[0] + n.size()[0] for n in new_nodes)
                    left = min(n.position()[0] for n in new_nodes)
                    position = position + hou.Vector2(right - left + 1.5, 0)
            for index, node in enumerate(pasted):
                node.setSelected(True, clear_all_selected=(index == 0))
        if pasted:
            self.mark_used(entries)

    def paste(self, entry, parent, center):
        """Paste a preset's tree into parent, centered on center (a network position, or None
        to leave it where it was saved). Returns the new nodes, or None (after a warning)."""
        try:
            return nodes.paste_preset(entry, self.preset_path(entry), parent, center)
        except SnippetError as exc:
            warn(self, str(exc))
            return None

    def on_entry_deleted(self, entry):
        """Deleted for good: its file goes, unless another preset still uses it."""
        path = self.preset_path(entry)
        in_use = any(e.get("file") == entry.get("file") for e in self.entries()) or any(
            t["entry"].get("file") == entry.get("file")
            for t in store.trash_items(self.data, self.entries_key))
        if path is not None and os.path.isfile(path) and not in_use:
            self.panel.backup()
            try:
                os.remove(path)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# preferences tab
# ---------------------------------------------------------------------------

class PreferencesSection(QtWidgets.QWidget):

    def __init__(self, panel, parent=None):
        super(PreferencesSection, self).__init__(parent)
        self.panel = panel

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Library file"))
        self.path_field = QtWidgets.QLineEdit(self.panel.library_path)
        row.addWidget(self.path_field, 1)
        browse_btn = QtWidgets.QPushButton("Browse...")
        browse_btn.clicked.connect(self.browse)
        row.addWidget(browse_btn)
        layout.addLayout(row)

        buttons = QtWidgets.QHBoxLayout()
        apply_btn = QtWidgets.QPushButton("Apply Path")
        apply_btn.setToolTip("Existing file is loaded; a new path gets the "
                             "current library written to it")
        apply_btn.clicked.connect(self.apply_path)
        reload_btn = QtWidgets.QPushButton("Reload From Disk")
        reload_btn.clicked.connect(self.reload_from_disk)
        reveal_btn = QtWidgets.QPushButton("Reveal in Finder")
        reveal_btn.clicked.connect(self.reveal)
        buttons.addWidget(apply_btn)
        buttons.addWidget(reload_btn)
        buttons.addWidget(reveal_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        separator = QtWidgets.QFrame()
        separator.setFrameShape(QtWidgets.QFrame.HLine)
        separator.setFrameShadow(QtWidgets.QFrame.Sunken)
        layout.addWidget(separator)

        backup_row = QtWidgets.QHBoxLayout()
        backup_row.addWidget(QtWidgets.QLabel("Backups"))
        self.backups_label = QtWidgets.QLabel()
        backup_row.addWidget(self.backups_label, 1)
        layout.addLayout(backup_row)

        backup_buttons = QtWidgets.QHBoxLayout()
        backup_now_btn = QtWidgets.QPushButton("Back Up Now")
        backup_now_btn.clicked.connect(self.backup_now)
        restore_btn = QtWidgets.QPushButton("Restore...")
        restore_btn.setToolTip("The current library is backed up first")
        restore_btn.clicked.connect(self.restore)
        show_btn = QtWidgets.QPushButton("Show Backups")
        show_btn.clicked.connect(self.show_backups)
        backup_buttons.addWidget(backup_now_btn)
        backup_buttons.addWidget(restore_btn)
        backup_buttons.addWidget(show_btn)
        backup_buttons.addStretch(1)
        layout.addLayout(backup_buttons)
        self.refresh_backups()

        info = QtWidgets.QLabel(
            "Settings: %s\n"
            "The library is stored as plain-text JSON — safe to back up, "
            "sync or edit by hand." % store.SETTINGS_PATH)
        info.setWordWrap(True)
        info.setStyleSheet("color: #888;")
        layout.addWidget(info)
        layout.addStretch(1)

    def browse(self):
        path, _filter = QtWidgets.QFileDialog.getSaveFileName(
            self, "Library JSON file", self.path_field.text(),
            "JSON files (*.json)", "",
            QtWidgets.QFileDialog.DontConfirmOverwrite)
        if path:
            self.path_field.setText(path)

    def apply_path(self):
        path = os.path.expanduser(self.path_field.text().strip())
        if not path:
            warn(self, "Enter a path to a JSON file.")
            return
        self.panel.set_library_path(path)
        self.path_field.setText(self.panel.library_path)

    def reload_from_disk(self):
        self.panel.reload_library(keep_selection=True)

    def reveal(self):
        path = self.panel.library_path
        if os.path.exists(path):
            show_in_file_browser(path, select=True)
        else:
            show_in_file_browser(os.path.dirname(path) if os.path.isdir(
                os.path.dirname(path)) else DATA_DIR)

    # -- backups ------------------------------------------------------------

    def refresh_backups(self):
        snapshots = backups.list_backups(self.panel.library_path)
        if snapshots:
            self.backups_label.setText("%d · latest %s" % (
                len(snapshots), snapshots[0][0].strftime("%Y-%m-%d %H:%M")))
        else:
            self.backups_label.setText("none yet")

    def backup_now(self):
        if not os.path.isfile(self.panel.library_path):
            warn(self, "There is no library file to back up yet.")
            return
        try:
            path = backups.snapshot(self.panel.library_path, force=True)
        except (OSError, zipfile.BadZipFile) as exc:
            warn(self, "Library backup failed:\n%s" % exc)
            return
        self.refresh_backups()
        if path is None:
            QtWidgets.QMessageBox.information(
                self, "Snippets Library",
                "The library is the same as in the latest backup.")

    def restore(self):
        library_path = self.panel.library_path
        snapshots = backups.list_backups(library_path)
        if not snapshots:
            warn(self, "No backups yet.")
            return
        labels = []
        for stamp, path in snapshots:
            when = stamp.strftime("%Y-%m-%d %H:%M:%S")
            try:
                counts = backups.describe(path, library_path)
            except (OSError, ValueError, KeyError, zipfile.BadZipFile):
                labels.append("%s · unreadable" % when)
                continue
            labels.append("%s · %d wrangles · %d presets · %d notes" % (
                when, counts["wrangles"], counts["presets"], counts["notes"]))
        choice, ok = QtWidgets.QInputDialog.getItem(
            self, "Restore Library", "Backup:", labels, 0, False)
        if not ok:
            return
        stamp, path = snapshots[labels.index(choice)]
        if confirm(self, "Replace the library with the backup from %s?\n"
                   "The current library is backed up first." %
                   stamp.strftime("%Y-%m-%d %H:%M")):
            self.panel.restore_backup(path)

    def show_backups(self):
        folder = backups.backups_dir(self.panel.library_path)
        if not os.path.isdir(folder):
            folder = os.path.dirname(self.panel.library_path)
        show_in_file_browser(folder)


# ---------------------------------------------------------------------------
# main panel
# ---------------------------------------------------------------------------

class SnippetsLibraryPanel(QtWidgets.QWidget):

    def __init__(self, parent=None):
        super(SnippetsLibraryPanel, self).__init__(parent)
        self.settings = load_settings()
        self._backup_failed = False
        self.drag_depth = 0         # a drag out of one of the lists is running
        self.drag_seen = 0.0        # time of the last drag event over a list
        self.network_context = None  # child category name of the network being worked in
        self._last_editor = None    # name of the Network Editor last under the cursor
        # a missing file is not created here: on a machine where a sync service
        # has not synced yet an empty file would compete with the real one;
        # the first save creates it
        self._load()

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.error_label = QtWidgets.QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setContentsMargins(8, 4, 8, 4)
        self.error_label.setStyleSheet("color: rgb(230, 140, 40);")
        layout.addWidget(self.error_label)
        tabs = QtWidgets.QTabWidget()
        # a node dragged from a network editor over a tab opens it, to be dropped in its list
        tabs.tabBar().setChangeCurrentOnDrag(True)
        tabs.tabBar().setAcceptDrops(True)
        layout.addWidget(tabs)

        self.wrangles = WranglesSection(self)
        self.notes = NotesSection(self)
        self.presets = PresetsSection(self)
        self.preferences = PreferencesSection(self)
        tabs.addTab(self.wrangles, "Wrangles")
        tabs.addTab(self.presets, "Presets")
        tabs.addTab(self.notes, "Notes")
        tabs.addTab(self.preferences, "Preferences")

        # another panel, another Houdini session or a sync service can change the file:
        # the lists follow it (see _check_disk)
        self._watcher = QtCore.QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._disk_changed)
        self._watcher.directoryChanged.connect(self._disk_changed)
        self._disk_timer = QtCore.QTimer(self)
        self._disk_timer.setSingleShot(True)
        self._disk_timer.setInterval(300)
        self._disk_timer.timeout.connect(self._check_disk)
        self._watch()

        # which network is being worked in: Presets that do not fit it are grey
        self._network_timer = QtCore.QTimer(self)
        self._network_timer.setInterval(500)
        self._network_timer.timeout.connect(self._poll_network)
        self._network_timer.start()

        self.rebuild_all()
        self._show_error()
        self._after_load()

    # -- the network being worked in ----------------------------------------

    def _poll_network(self):
        """Twice a second, only while the panel shows: the network of the Network Editor under
        the cursor, or of the one last under it. Cheap: no rebuild, the rows are recoloured
        only when the context changes."""
        if not self.isVisible() or not hou.isUIAvailable():
            return
        editor = network_under_cursor()
        if editor is not None:
            self._last_editor = editor.name()
        else:
            try:
                editor = (hou.ui.findPaneTab(self._last_editor) if self._last_editor else None) \
                    or hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
            except hou.Error:
                editor = None
        try:
            context = editor.pwd().childTypeCategory().name() if editor is not None else None
        except (hou.Error, AttributeError):
            context = None
        if context != self.network_context:
            self.network_context = context
            self.presets.update_item_looks()

    # -- after the library was read ------------------------------------------

    def _after_load(self):
        """Old Recently Deleted entries go for good; the Tab menu follows the library."""
        if self.load_error is not None:
            return
        expired = store.expired_trash(self.data)
        if expired:
            self.backup(force=True)
            for trash_item in store.drop_from_trash(self.data, expired):
                if trash_item["kind"] == "presets":
                    self.presets.on_entry_deleted(trash_item["entry"])
            self.save()
            self.rebuild_all(keep_selection=True)
        tabmenu.sync(self.data)

    # -- the file on disk ---------------------------------------------------

    def _load(self):
        """Read the library file. A file that is there but cannot be read leaves an empty
        library on screen and blocks saving (load_error), so it is never written over."""
        raw, error = None, None
        try:
            raw = read_bytes(self.library_path)
            data = parse_library(raw)
        except (OSError, LibraryError) as exc:
            data, error = _empty_library(), str(exc) or type(exc).__name__
        self.data = data
        self.load_error = error
        self._base = copy.deepcopy(data)    # the library as it is on disk
        self._seen_raw = raw                # the file's bytes as last read or written here

    def _show_error(self):
        if self.load_error is None:
            self.error_label.hide()
            return
        self.error_label.setText(
            "The library file can't be read, nothing is saved over it. Fix it or "
            "restore a backup (Preferences), then Reload From Disk.")
        self.error_label.setToolTip("%s\n%s" % (self.library_path, self.load_error))
        self.error_label.show()

    def writable(self):
        """False (after a message) while the library file could not be read."""
        if self.load_error is None:
            return True
        warn(self, "The library file could not be read, so nothing is saved over it:\n"
             "%s\n%s\n\nFix the file or restore a backup (Preferences > Restore...), "
             "then Reload From Disk." % (self.library_path, self.load_error))
        return False

    def _watch(self):
        """Watch the library file and its folder (a file swapped in by a save drops out of
        the watch list, the folder brings it back)."""
        watched = set(self._watcher.files() + self._watcher.directories())
        paths = [p for p in (self.library_path, os.path.dirname(self.library_path))
                 if p and os.path.exists(p) and p not in watched]
        if paths:
            self._watcher.addPaths(paths)

    def _unwatch(self):
        watched = self._watcher.files() + self._watcher.directories()
        if watched:
            self._watcher.removePaths(watched)

    def _disk_changed(self, _path=None):
        self._watch()
        self._disk_timer.start()

    def when_idle(self, fn):
        """Run fn once Houdini has finished a drag (after_drag) and no drag or menu of ours is
        open: a list rebuilt under one of them pulls the rows out from under it."""
        def attempt():
            if self.dragging():
                after_drag(attempt, self)
            else:
                fn()
        after_drag(attempt, self)

    def dragging(self):
        """A drag runs from or over the lists, or a context menu of a list is open: the lists
        are not rebuilt under it (ik_controls)."""
        return self.drag_depth > 0 or time.time() - self.drag_seen < 0.5

    def _check_disk(self):
        if self.dragging():
            self._disk_timer.start()
            return
        try:
            raw = read_bytes(self.library_path)
        except OSError:
            return
        # a file gone for a moment (a sync in progress) is not taken as an empty library
        if raw is None or raw == self._seen_raw:
            return
        self.reload_library(keep_selection=True)

    def _merge_from_disk(self, raw):
        """The file changed elsewhere since it was read here and the watcher has not caught up:
        that version goes to backups, and this panel's edits are put on top of it."""
        try:
            backups.snapshot(self.library_path, force=True)
        except (OSError, zipfile.BadZipFile):
            pass
        try:
            theirs = parse_library(raw)
        except LibraryError:
            return                          # not a library any more: ours is written over it
        self.data = merge_library(self._base, self.data, theirs)
        # not now: save() can run inside a drop on the list (ik_controls)
        self.when_idle(lambda: self.rebuild_all(keep_selection=True))

    @property
    def library_path(self):
        return self.settings.get("library_path", DEFAULT_LIBRARY_PATH)

    @property
    def presets_dir(self):
        return os.path.join(
            os.path.dirname(self.library_path) or DATA_DIR, "presets")

    def backup(self, force=False):
        """Snapshot the library before a write (see backups.py). force: before a delete or an
        overwrite, whatever the time since the last snapshot (an unchanged library still gives
        no new one).

        A failure is reported once per session and never stops the write.
        """
        try:
            path = backups.snapshot(self.library_path, force=force)
        except (OSError, zipfile.BadZipFile) as exc:
            if not self._backup_failed:
                self._backup_failed = True
                warn(self, "Library backup failed, the library is saved "
                     "without it:\n%s" % exc)
            return None
        if path is not None:
            self.preferences.refresh_backups()
        return path

    def restore_backup(self, zip_path):
        try:
            backups.restore(self.library_path, zip_path)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            warn(self, "Failed to restore the backup:\n%s" % exc)
            return False
        self.reload_library()
        return True

    def save(self):
        if not self.writable():
            return
        self.backup()
        try:
            disk = read_bytes(self.library_path)
        except OSError:
            disk = self._seen_raw           # cannot tell; the write below reports errors
        if disk is not None and disk != self._seen_raw:
            self._merge_from_disk(disk)
        try:
            self._seen_raw = save_library(self.library_path, self.data)
            self._base = copy.deepcopy(self.data)
        except OSError as exc:
            warn(self, "Failed to save library:\n%s" % exc)
        self._watch()
        tabmenu.sync(self.data)

    def recent_changed(self):
        """Recent changed elsewhere (the Tab menu): show it."""
        self.settings["recent"] = load_settings().get("recent", {})
        self.when_idle(lambda: self.rebuild_all(keep_selection=True))

    def rebuild_all(self, keep_selection=False, clean=None):
        for section in (self.wrangles, self.notes, self.presets):
            section.rebuild_tree(keep_selection, None if clean is None else clean[section])

    def reload_library(self, keep_selection=False):
        # asked before the new version replaces the old one: an editor without edits follows it
        clean = dict((section, not section.editor_changes())
                     for section in (self.wrangles, self.notes, self.presets))
        self._load()
        self.settings["recent"] = load_settings().get("recent", {})
        self.rebuild_all(keep_selection, clean)
        self._show_error()
        self.preferences.refresh_backups()
        self._after_load()

    def set_library_path(self, path):
        path = os.path.abspath(os.path.expanduser(path))
        if os.path.isdir(path):
            warn(self, "%s is a folder. Enter the path of a .json file." % path)
            return
        old_presets_dir = self.presets_dir
        if os.path.isfile(path):
            try:
                load_library(path)
            except LibraryError as exc:
                warn(self, "Cannot read %s:\n%s" % (path, exc))
                return
        else:
            try:
                save_library(path, self.data)
            except OSError as exc:
                warn(self, "Failed to write library file:\n%s" % exc)
                return
            # carry preset files over to the new location
            new_presets_dir = os.path.join(
                os.path.dirname(path) or DATA_DIR, "presets")
            if (os.path.isdir(old_presets_dir) and
                    os.path.abspath(old_presets_dir) !=
                    os.path.abspath(new_presets_dir)):
                try:
                    shutil.copytree(old_presets_dir, new_presets_dir,
                                    dirs_exist_ok=True)
                except OSError as exc:
                    warn(self, "Library saved, but preset files could not "
                         "be copied:\n%s" % exc)
        self._unwatch()
        self.settings["library_path"] = path
        try:
            save_settings(self.settings)
        except OSError as exc:
            warn(self, "The path is used now, but could not be kept for the next start:\n%s"
                 % exc)
        self._watch()
        self.reload_library()


def open_panels():
    """The Snippets Library panels open in this Houdini."""
    return [w for w in QtWidgets.QApplication.allWidgets()
            if type(w).__name__ == "SnippetsLibraryPanel" and alive(w)]


def createInterface():
    return SnippetsLibraryPanel()
