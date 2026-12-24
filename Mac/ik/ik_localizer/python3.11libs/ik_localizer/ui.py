"""IK Localizer window: two tabs, Assets and Refs.

  Assets   every file the scene reads or writes, grouped (Geometry, Materials,
           Lights, USD, Images, HDA, Other, Outputs)
  Refs     node paths in parameters, expressions and VEX / Python code

  Locate All      copy outside files into the project ($HIP/geo, tex, hda...),
                  reuse files already there, relink, install HDAs from $HIP/hda
  Make Relative   rewrite absolute node paths as relative ones

  double-click / Return    go to the node
  right-click              menu (Locate, Replace Path..., Remove, Ignore...)
  F5                       refresh       Cmd+F   filter
"""
import os
import sys

import hou

from .qt import QtCore, QtGui, QtWidgets, Qt, Signal
from . import core, scan, actions, style
from .style import GroupDelegate

MAC = sys.platform == "darwin"
ROW_ROLE = Qt.UserRole + 1
SORT_ROLE = Qt.UserRole + 2

# Few columns on purpose: the parameter is drawn grey after the node, frames go
# with the size, notes live in the tooltips.
# Status is a dot only: green fine, yellow absolute path, red missing.
ASSET_COLUMNS = ("", "Node", "Path", "Size")
ASSET_WIDTHS = (30, 400, 0, 150)
ASSET_STRETCH = 2
REF_COLUMNS = ("", "Node", "Path", "Relative")
REF_WIDTHS = (30, 400, 340, 0)
REF_STRETCH = 3

# These group names come with their own little explanation in the tooltip.
GROUP_TIPS = {
    "Geometry": "Models, caches, Alembic, VDB... (collected into geo/)",
    "Materials": "Textures read by shaders in /mat and material networks (tex/)",
    "Lights": "HDRIs, light textures, IES profiles (tex/)",
    "USD": "USD layers read by LOPs and USD imports (geo/)",
    "Images": "Other images: COPs, backplates, references (tex/)",
    "HDA": "Digital asset libraries the scene uses (hda/). Plugins are not collected.",
    "Other": "Scripts, fonts, LUTs, audio and anything else (misc/)",
    "Outputs": "Render and cache outputs of ROPs: shown for reference, not localized",
    "Node paths": "Node reference parameters (Object Merge, cameras, materials) and op: paths",
    "Expressions": "Paths inside HScript / Python expressions and `backticks`",
    "Code": "Paths inside VEX snippets and Python code",
}


SEVERITY = {"red": 3, "yellow": 2, "grey": 1, "green": 0}
WORDS = {"yellow": "absolute", "red": "missing"}


def settings_path():
    return os.path.join(hou.text.expandString("$HOUDINI_USER_PREF_DIR"), "ik_localizer.json")


# ------------------------------------------------------------------ items ---

class Item(QtWidgets.QTreeWidgetItem):
    """Children sort by SORT_ROLE when set (sizes), else by text; groups keep their order."""

    def __lt__(self, other):
        col = self.treeWidget().sortColumn() if self.treeWidget() else 0
        a, b = self.data(col, SORT_ROLE), other.data(col, SORT_ROLE)
        if a is not None and b is not None:
            return a < b
        return (self.text(col) or "").lower() < (other.text(col) or "").lower()


class Tree(QtWidgets.QTreeWidget):
    activated_rows = Signal()

    def __init__(self, columns, widths, stretch, parent=None):
        QtWidgets.QTreeWidget.__init__(self, parent)
        self.setColumnCount(len(columns))
        self.setHeaderLabels(list(columns))
        view = QtWidgets.QAbstractItemView
        self.setSelectionMode(view.ExtendedSelection)
        self.setEditTriggers(view.NoEditTriggers)
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setUniformRowHeights(False)   # group rows are taller
        self.setAllColumnsShowFocus(True)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setIconSize(QtCore.QSize(style.ICON_SIZE, style.ICON_SIZE))
        self.setTextElideMode(Qt.ElideMiddle)
        self.setVerticalScrollMode(view.ScrollPerPixel)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setExpandsOnDoubleClick(False)
        self.setItemDelegate(GroupDelegate(self))
        self.setStyleSheet(style.tree_style())
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(-1, Qt.AscendingOrder)
        header.sectionClicked.connect(self._sort)
        for i, w in enumerate(widths):
            if w:
                self.setColumnWidth(i, w)
        header.setSectionResizeMode(stretch, QtWidgets.QHeaderView.Stretch)
        self._sort_col, self._sort_order = -1, Qt.AscendingOrder
        self.itemClicked.connect(self._clicked)

    def _sort(self, col):
        if col == self._sort_col:
            self._sort_order = Qt.DescendingOrder if self._sort_order == Qt.AscendingOrder \
                else Qt.AscendingOrder
        else:
            self._sort_col, self._sort_order = col, Qt.AscendingOrder
        self.header().setSortIndicator(col, self._sort_order)
        self.apply_sort()

    def sortColumn(self):  # used by Item.__lt__
        return max(self._sort_col, 0)

    def apply_sort(self):
        if self._sort_col < 0:
            return
        for i in range(self.topLevelItemCount()):
            self.topLevelItem(i).sortChildren(self._sort_col, self._sort_order)

    def _clicked(self, item, col):
        if item.data(0, GroupDelegate.GROUP_ROLE):
            item.setExpanded(not item.isExpanded())

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.activated_rows.emit()
            return
        QtWidgets.QTreeWidget.keyPressEvent(self, ev)

    def selected_rows(self):
        out = []
        for it in self.selectedItems():
            if it.data(0, GroupDelegate.GROUP_ROLE):
                for i in range(it.childCount()):
                    child = it.child(i)
                    if not child.isHidden():
                        out.append(child.data(0, ROW_ROLE))
            else:
                out.append(it.data(0, ROW_ROLE))
        seen, uniq = set(), []
        for r in out:
            if r is not None and id(r) not in seen:
                seen.add(id(r))
                uniq.append(r)
        return uniq


# ---------------------------------------------------------------- dialogs ---

ACTION_RGB = {
    "copy": (236, 152, 64),      # files will be written
    "install": (236, 152, 64),
    "reuse": (104, 186, 96),     # already in the project
    "relink": (118, 172, 232),   # only the text of the path changes
    "relative": (118, 172, 232),
    "skip": (128, 128, 128),
    "by hand": (226, 178, 58),
}


def _counts_line(tiles):
    """'copy: 3 (1.9 MB)     reuse: 5     relink: 17' with the numbers bold, in color."""
    parts = []
    for number, caption, sub, rgb in tiles:
        rgb = rgb if (rgb and number) else (130, 130, 130)
        parts.append('%s: <b><span style="color: rgb(%d,%d,%d)">%d</span></b>%s'
                     % (caption, rgb[0], rgb[1], rgb[2], number, " (%s)" % sub if sub else ""))
    return "&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;".join(parts)


PAYLOAD_ROLE = Qt.UserRole + 20     # what a checkable row stands for (PlanItem / RefRow)
COUNT_ROLE = Qt.UserRole + 21       # a file row with parm rows under it: how many


def _state(value):
    return int(getattr(value, "value", value) or 0)


class PlanDialog(QtWidgets.QDialog):
    """What an action is about to do: one line of counts, the list grouped by
    folder, a checkbox on every folder, file and parameter (unchecked = left out),
    the action button.

    groups: [dict(name, rows, open, checkable)]
    row:    dict(texts, tip, colors, parm, payload, children, checkable)
    recount(checked payloads, unchecked payloads) -> tiles for the counts line.
    """

    def __init__(self, title, where, columns, widths, groups, ok_text, recount, parent=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.setWindowTitle(title)
        self.setStyleSheet(style.houdini_style_sheet() + style.panel_style())
        self._recount = recount
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        if where:
            label = QtWidgets.QLabel(where)
            label.setObjectName("muted")
            label.setToolTip(where)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(label)
        self.counts = QtWidgets.QLabel()
        self.counts.setObjectName("counts")
        self.counts.setTextFormat(Qt.RichText)
        layout.addWidget(self.counts)

        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(len(columns))
        self.tree.setHeaderLabels(list(columns))
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setUniformRowHeights(False)   # group rows are taller
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.tree.setFocusPolicy(Qt.NoFocus)
        self.tree.setTextElideMode(Qt.ElideMiddle)
        self.tree.setItemDelegate(GroupDelegate(self.tree))
        self.tree.setStyleSheet(style.tree_style())
        self.tree.setFrameShape(QtWidgets.QFrame.NoFrame)
        header = self.tree.header()
        header.setStretchLastSection(False)
        for i, w in enumerate(widths):
            if w:
                self.tree.setColumnWidth(i, w)
            else:
                header.setSectionResizeMode(i, QtWidgets.QHeaderView.Stretch)
        for group in groups:
            g = QtWidgets.QTreeWidgetItem(self.tree)
            g.setText(0, group["name"])
            g.setData(0, GroupDelegate.GROUP_ROLE, True)
            g.setFirstColumnSpanned(True)
            if group.get("checkable", True):
                g.setFlags(g.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
                g.setCheckState(0, Qt.Checked)
            for row in group["rows"]:
                self._add_row(g, row, 0, group.get("checkable", True))
            g.setExpanded(group.get("open", True))
        self.tree.itemChanged.connect(self._changed)
        self.tree.itemExpanded.connect(self._fold_text)
        self.tree.itemCollapsed.connect(self._fold_text)
        self.tree.viewport().installEventFilter(self)
        layout.addWidget(self.tree, 1)

        bottom = QtWidgets.QHBoxLayout()
        self.remember = QtWidgets.QCheckBox("Ignore unchecked rows from now on")
        self.remember.setToolTip("Unchecked rows go to the scene's Ignore list: hidden from Locate All "
                                 "and Make Relative next time.\nShow them again: \u2630 \u2192 Show Ignored Rows.")
        bottom.addWidget(self.remember)
        bottom.addStretch(1)
        buttons = QtWidgets.QDialogButtonBox()
        self.ok = buttons.addButton(ok_text, QtWidgets.QDialogButtonBox.AcceptRole)
        buttons.addButton("Cancel", QtWidgets.QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)
        self.ok.setDefault(True)
        self._update_counts()
        self.resize(1000, 560)

    def _add_row(self, parent, row, depth, checkable):
        it = QtWidgets.QTreeWidgetItem(parent)
        for col, text in enumerate(row["texts"]):
            it.setText(col, text or "")
            if row.get("tip"):
                it.setToolTip(col, row["tip"])
        for col, rgb in (row.get("colors") or {}).items():
            it.setForeground(col, QtGui.QBrush(QtGui.QColor(*rgb)))
        if row.get("parm") is not None:
            it.setData(1, GroupDelegate.PARM_ROLE, row["parm"])
        if depth:
            it.setData(1, GroupDelegate.INDENT_ROLE, 20 * depth)
        it.setData(0, PAYLOAD_ROLE, row.get("payload"))
        children = row.get("children") or []
        checkable = checkable and row.get("checkable", True)
        if checkable:
            flags = it.flags() | Qt.ItemIsUserCheckable
            if children:
                flags |= Qt.ItemIsAutoTristate
            it.setFlags(flags)
            it.setCheckState(0, Qt.Checked)
        for child in children:
            self._add_row(it, child, depth + 1, checkable)
        if children:
            it.setData(2, COUNT_ROLE, len(children))
            it.setExpanded(False)
            self._fold_text(it)

    def _fold_text(self, item):
        n = item.data(2, COUNT_ROLE)
        if n:
            item.setText(2, "{} {}".format(n, "\u25be" if item.isExpanded() else "\u25b8"))

    def eventFilter(self, obj, ev):
        if obj is self.tree.viewport() and ev.type() == QtCore.QEvent.MouseButtonRelease \
                and ev.button() == Qt.LeftButton:
            pos = ev.position().toPoint() if hasattr(ev, "position") else ev.pos()
            item = self.tree.itemAt(pos)
            if item is None:
                return False
            if item.data(0, GroupDelegate.GROUP_ROLE):
                first = self.tree.indexOfTopLevelItem(item) == 0
                box = GroupDelegate.check_rect(self.tree.visualItemRect(item), first)
                if item.flags() & Qt.ItemIsUserCheckable and box.adjusted(-4, -4, 4, 4).contains(pos):
                    on = _state(item.checkState(0)) != _state(Qt.Checked)
                    item.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
                else:
                    item.setExpanded(not item.isExpanded())
                return True
            if item.childCount() and self.tree.columnAt(pos.x()) != 0:
                item.setExpanded(not item.isExpanded())
                return True
        return False

    def _changed(self, item, col):
        if col == 0:
            self._update_counts()

    def _payloads(self, checked):
        out = []
        it = QtWidgets.QTreeWidgetItemIterator(self.tree)
        while it.value() is not None:
            item = it.value()
            payload = item.data(0, PAYLOAD_ROLE)
            if payload is not None and item.flags() & Qt.ItemIsUserCheckable:
                on = _state(item.checkState(0)) == _state(Qt.Checked)
                if on == checked:
                    out.append(payload)
            it += 1
        return out

    def checked(self):
        return self._payloads(True)

    def unchecked(self):
        return self._payloads(False)

    def _update_counts(self):
        checked = self.checked()
        self.counts.setText(_counts_line(self._recount(checked, self.unchecked())))
        self.ok.setEnabled(bool(checked))


class ListDialog(QtWidgets.QDialog):
    """A short message and a plain list (problems after an action)."""

    def __init__(self, title, message, lines, parent=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.setWindowTitle(title)
        self.setStyleSheet(style.houdini_style_sheet())
        layout = QtWidgets.QVBoxLayout(self)
        label = QtWidgets.QLabel(message)
        label.setWordWrap(True)
        layout.addWidget(label)
        view = QtWidgets.QPlainTextEdit("\n".join(lines))
        view.setReadOnly(True)
        view.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        layout.addWidget(view, 1)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self.resize(720, 360)


def _plural(n, word):
    return "{} {}{}".format(n, word, "" if n == 1 else "s")


def _locate_tiles(plan, excluded):
    jobs = plan.copy_jobs()
    tiles = [(len(jobs), "copy", core.human_size(plan.copy_bytes()) if jobs else "", ACTION_RGB["copy"]),
             (plan.reused(), "reuse", "", ACTION_RGB["reuse"]),
             (len(plan.items), "relink", "", ACTION_RGB["relink"]),
             (len(plan.skipped), "skip", "", ACTION_RGB["skip"])]
    if excluded:
        tiles.append((excluded, "excluded", "", ACTION_RGB["skip"]))
    return tiles


def locate_dialog(plan, ctx, title, parent=None):
    """The Locate / Locate All confirmation, with a checkbox on every row."""
    groups = []
    for top, entries in actions.plan_view(plan, ctx):
        rows, counts, size = [], {}, 0
        for e in entries:
            counts[e["action"]] = counts.get(e["action"], 0) + max(e["files"], 1)
            if e["action"] in ("copy", "install"):
                size += e["size"]
            size_text = core.human_size(e["size"]) if e["size"] else ""
            if e["files"] > 1:
                size_text = "{} files  \u00b7  {}".format(e["files"], size_text) if size_text \
                    else "{} files".format(e["files"])
            tip = "Used by:\n" + "\n".join(e["parms"]) + "\n\nFrom  " + e["source"]
            row = {"texts": [e["action"], e["name"], "1", e["source"], size_text], "tip": tip,
                   "colors": {0: ACTION_RGB[e["action"]]}}
            if len(e["items"]) == 1:
                row["payload"] = e["items"][0]
            else:
                row["children"] = [
                    {"texts": ["", it.row.node_path, "", it.row.edit_raw or it.row.display, ""],
                     "parm": it.row.parm_name, "payload": it,
                     "tip": "{}  {}\n{}\n-> {}".format(it.row.node_path, it.row.parm_name,
                                                      it.row.edit_raw, it.new_raw),
                     "colors": {3: ACTION_RGB["skip"]}}
                    for it in e["items"]]
            rows.append(row)
        summary = [("{} {}".format(counts[a], a), None)
                   for a in ("copy", "install", "reuse", "relink") if counts.get(a)]
        if size:
            summary.append((core.human_size(size), None))
        groups.append({"name": (top + "/") if top else "project folder", "rows": rows,
                       "open": True, "summary": summary})
    if plan.skipped:
        rows = [{"texts": ["skip", "{}  {}".format(r.node_path, r.parm_name), "", why, ""],
                 "tip": why, "colors": {0: ACTION_RGB["skip"], 3: ACTION_RGB["skip"]}}
                for r, why in plan.skipped]
        groups.append({"name": "Left as is", "rows": rows, "open": False, "checkable": False,
                       "summary": [(str(len(rows)), None)]})

    def recount(checked, unchecked):
        return _locate_tiles(plan.subset(checked), len(unchecked))

    dlg = PlanDialog(title, "Into  {}".format(ctx.root), ("Action", "File", "Parms", "From", "Size"),
                     (92, 330, 56, 0, 140), groups, "Locate", recount, parent)
    _set_summaries(dlg, groups)
    return dlg


def _set_summaries(dlg, groups):
    for i, group in enumerate(groups):
        dlg.tree.topLevelItem(i).setData(0, GroupDelegate.SUMMARY_ROLE, group.get("summary") or [])


def relative_dialog(rows, manual, parent=None):
    """The Make Relative confirmation, with a checkbox on every row."""
    groups = []
    for group in scan.REF_GROUPS:
        members = [r for r in rows if r.group == group]
        if not members:
            continue
        groups.append({"name": group, "open": True, "summary": [(str(len(members)), None)],
                       "rows": [{"texts": ["", r.node_path, r.literal, r.suggestion], "tip": r.text or "",
                                 "parm": r.parm_name, "payload": r} for r in members]})
    if manual:
        groups.append({"name": "Fix by hand", "open": False, "checkable": False,
                       "summary": [(str(len(manual)), "yellow")],
                       "rows": [{"texts": ["", r.node_path, r.literal, r.note], "tip": r.text or r.note,
                                 "parm": r.parm_name, "colors": {3: ACTION_RGB["skip"]}}
                                for r in manual]})

    def recount(checked, unchecked):
        tiles = [(len(checked), "make relative", "", ACTION_RGB["relative"]),
                 (len(manual), "fix by hand", "", ACTION_RGB["by hand"])]
        if unchecked:
            tiles.append((len(unchecked), "excluded", "", ACTION_RGB["skip"]))
        return tiles

    dlg = PlanDialog("Make Relative", "", ("", "Node", "Path", "Relative"), (32, 360, 290, 0),
                     groups, "Make Relative", recount, parent)
    _set_summaries(dlg, groups)
    return dlg


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, settings, parent=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.setWindowTitle("IK Localizer Settings")
        self.setStyleSheet(style.houdini_style_sheet())
        self.settings = settings
        form = QtWidgets.QFormLayout()
        self.root = QtWidgets.QComboBox()
        self.root.addItems(["$HIP", "$JOB"])
        self.root.setCurrentIndex(1 if settings.get("root_var") == "JOB" else 0)
        form.addRow("Project folder", self.root)
        self.folders = {}
        for key, label in (("geo", "Geometry, caches, USD"), ("tex", "Images, textures"),
                           ("hda", "HDA libraries"), ("misc", "Other files"),
                           ("render", "Render outputs")):
            edit = QtWidgets.QLineEdit(settings["folders"].get(key, key))
            self.folders[key] = edit
            form.addRow(label, edit)
        self.plugins = QtWidgets.QPlainTextEdit("\n".join(settings.get("plugin_patterns") or []))
        self.plugins.setFixedHeight(70)
        form.addRow("Plugin HDAs\n(not collected)", self.plugins)
        self.search = QtWidgets.QPlainTextEdit("\n".join(settings.get("search_paths") or []))
        self.search.setFixedHeight(70)
        add = QtWidgets.QPushButton("Add Folder...")
        add.clicked.connect(self._add_folder)
        box = QtWidgets.QVBoxLayout()
        box.addWidget(self.search)
        box.addWidget(add, 0, Qt.AlignLeft)
        form.addRow("Search missing\nfiles also in", box)
        self.cross = QtWidgets.QCheckBox("Keep absolute paths into other networks (/obj → /mat, /out → /obj)")
        self.cross.setChecked(bool(settings.get("keep_cross_context", True)))
        self.outputs = QtWidgets.QCheckBox("Locate All also points render outputs (ROPs) into the project")
        self.outputs.setChecked(bool(settings.get("relink_outputs", False)))
        form.addRow("", self.cross)
        form.addRow("", self.outputs)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok |
                                             QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(560, 0)

    def _add_folder(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(self, "Search Folder")
        if path:
            text = self.search.toPlainText().strip()
            self.search.setPlainText((text + "\n" if text else "") + path)

    def result_settings(self):
        s = dict(self.settings)
        s["root_var"] = "JOB" if self.root.currentIndex() == 1 else "HIP"
        s["folders"] = {k: (e.text().strip().strip("/") or k) for k, e in self.folders.items()}
        s["plugin_patterns"] = [l.strip() for l in self.plugins.toPlainText().splitlines() if l.strip()]
        s["search_paths"] = [l.strip() for l in self.search.toPlainText().splitlines() if l.strip()]
        s["keep_cross_context"] = self.cross.isChecked()
        s["relink_outputs"] = self.outputs.isChecked()
        return s


class CopyThread(QtCore.QThread):
    """Copies files off the main thread (no hou calls here)."""
    progressed = Signal(object, str)        # bytes so far, current file

    def __init__(self, jobs, parent=None):
        QtCore.QThread.__init__(self, parent)
        self.jobs = jobs
        self.results = {}
        self.cancel = False
        self._done = 0

    def run(self):
        def progress(n, label):
            self._done += n or 0
            self.progressed.emit(self._done, label or "")
        self.results = core.run_copy_jobs(self.jobs, progress, lambda: self.cancel)


# ------------------------------------------------------------------ panel ---

class LocalizerPanel(QtWidgets.QWidget):
    def __init__(self, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.settings = core.load_settings(settings_path())
        self.ctx = None
        self.assets, self.refs = [], []
        self._collapsed = {"Outputs"}
        self._closed = False
        self._cb_hip = self._on_hip

        self.setStyleSheet(style.panel_style())
        self._build()
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self.refresh)
        try:
            hou.hipFile.addEventCallback(self._cb_hip)
        except Exception:
            pass
        QtCore.QTimer.singleShot(0, self.refresh)

    # ---- layout

    def _build(self):
        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(6, 6, 6, 2)
        top.setSpacing(4)
        self.btn_refresh = QtWidgets.QToolButton()
        icon = style.node_icon("BUTTONS_reload")
        if icon is not None:
            self.btn_refresh.setIcon(icon)
        else:
            self.btn_refresh.setText("↻")
        self.btn_refresh.setToolTip("Refresh (F5)")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_locate = QtWidgets.QPushButton("Locate All")
        self.btn_locate.setToolTip("Copy every outside file into the project folder, reuse files "
                                   "already there, relink the parameters, install HDAs from hda/.\n"
                                   "Shows the full list before it changes anything.")
        self.btn_locate.clicked.connect(self.do_locate_all)
        self.btn_relative = QtWidgets.QPushButton("Make Relative")
        self.btn_relative.setToolTip("Rewrite absolute node paths (Object Merge, ch(), op:, VEX, Python) "
                                     "as relative ones.\nShows the full list before it changes anything.")
        self.btn_relative.clicked.connect(self.do_make_relative_all)
        top.addWidget(self.btn_refresh)
        top.addWidget(self.btn_locate)
        top.addWidget(self.btn_relative)
        top.addStretch(1)
        self.filter = QtWidgets.QLineEdit()
        self.filter.setObjectName("filter")
        self.filter.setPlaceholderText("Filter")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        # a push button: Houdini's style sheet fixes every QToolButton at 19x19 px,
        # which squeezed the label to "..."
        self.btn_problems = QtWidgets.QPushButton("Problems")
        self.btn_problems.setCheckable(True)
        self.btn_problems.setChecked(bool(self.settings.get("problems_only")))
        self.btn_problems.setToolTip("Hide the green rows")
        self.btn_problems.toggled.connect(self._problems_toggled)
        self.btn_menu = QtWidgets.QToolButton()
        self.btn_menu.setText("☰")
        self.btn_menu.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.btn_menu.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0px; }")
        self.menu = QtWidgets.QMenu(self)
        self.menu.setStyleSheet(style.menu_style())
        self.menu.aboutToShow.connect(self._fill_main_menu)
        self.btn_menu.setMenu(self.menu)
        top.addWidget(self.filter)
        top.addWidget(self.btn_problems)
        top.addWidget(self.btn_menu)


        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setDocumentMode(True)
        self.asset_tree = Tree(ASSET_COLUMNS, ASSET_WIDTHS, ASSET_STRETCH)
        self.ref_tree = Tree(REF_COLUMNS, REF_WIDTHS, REF_STRETCH)
        self.tabs.addTab(self.asset_tree, "Assets")
        self.tabs.addTab(self.ref_tree, "Refs")
        self.tabs.currentChanged.connect(lambda _i: self._update_status())
        for tree in (self.asset_tree, self.ref_tree):
            tree.customContextMenuRequested.connect(lambda pos, t=tree: self._row_menu(t, pos))
            tree.itemDoubleClicked.connect(lambda item, col, t=tree: self._double_clicked(t, item))
            tree.activated_rows.connect(lambda t=tree: self.do_go_to(t.selected_rows()))
            tree.itemExpanded.connect(lambda item: self._collapsed.discard(item.text(0)))
            tree.itemCollapsed.connect(lambda item: self._collapsed.add(item.text(0)))

        self.status_label = QtWidgets.QLabel()
        self.status_label.setObjectName("muted")
        self.warn_label = QtWidgets.QLabel()
        self.warn_label.setObjectName("warn")
        self.project_label = QtWidgets.QLabel()
        self.project_label.setObjectName("muted")
        self.project_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        status_row = QtWidgets.QHBoxLayout()
        status_row.setContentsMargins(8, 3, 8, 4)
        status_row.setSpacing(12)
        status_row.addWidget(self.status_label)
        status_row.addWidget(self.warn_label)
        status_row.addStretch(1)
        status_row.addWidget(self.project_label)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(top)
        layout.addWidget(self.tabs, 1)
        layout.addLayout(status_row)

        for seq, slot in (("F5", self.refresh), ("Ctrl+R", self.refresh),
                          ("Ctrl+F", self._focus_filter),
                          ("Ctrl+C", self.do_copy_paths)):
            sc = QtGui.QShortcut(QtGui.QKeySequence(seq), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)

    # ---- data

    def refresh(self):
        if self._closed:
            return
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.ctx = scan.Context(self.settings)
            self.assets = scan.scan_assets(self.ctx)
            self.refs = scan.scan_refs(self.ctx)
            error = ""
        except Exception as exc:
            error = "scan failed: {}".format(exc)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self._fill(self.asset_tree, self.assets, scan.ASSET_GROUPS, self._asset_cells)
        self._fill(self.ref_tree, self.refs, scan.REF_GROUPS, self._ref_cells)
        self._update_header()
        self._update_status(error)

    @staticmethod
    def _status_text(r):
        return ""      # the dot says it; the words are in the tooltip

    def _asset_cells(self, r):
        parts = []
        if r.frames:
            parts.append(r.frames + (" ({} missing)".format(r.gaps) if r.gaps else ""))
        if r.size:
            parts.append(core.human_size(r.size))
        return [self._status_text(r), r.node_path, r.display, "  \u00b7  ".join(parts)], r.size

    def _ref_cells(self, r):
        right = r.suggestion or (r.note if r.status in ("broken", "manual") else "")
        return [self._status_text(r), r.node_path, r.literal, right], None

    def _fill(self, tree, rows, groups, cells):
        selected = {self._row_key(r) for r in tree.selected_rows()}
        scroll = tree.verticalScrollBar().value()
        tree.setUpdatesEnabled(False)
        tree.clear()
        show_ignored = bool(self.settings.get("show_ignored"))
        for group in groups:
            members = [r for r in rows if r.group == group and
                       (show_ignored or not (r.ignored or r.status == "plugin"))]
            if not members:
                continue
            g = Item(tree)
            g.setText(0, group)
            g.setData(0, GroupDelegate.GROUP_ROLE, True)
            g.setFirstColumnSpanned(True)
            g.setToolTip(0, GROUP_TIPS.get(group, ""))
            g.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            for r in members:
                values, size = cells(r)
                it = Item(g)
                for col, text in enumerate(values):
                    it.setText(col, text or "")
                it.setData(0, ROW_ROLE, r)
                it.setData(1, GroupDelegate.PARM_ROLE, r.parm_name)
                it.setIcon(0, style.dot_icon(r.level))
                it.setData(0, SORT_ROLE, SEVERITY.get(r.level, 0))
                tip = "Ignored: left out of Locate All and Make Relative" if r.ignored \
                    else scan.STATUS[r.status][2]
                it.setToolTip(0, tip + ("\n" + r.note if r.note else ""))
                node = hou.node(r.node_path) if r.node_path else None
                if node is not None:
                    icon = style.node_icon(node)
                    if icon is not None:
                        it.setIcon(1, icon)
                kind = getattr(r, "kind", "")
                it.setToolTip(1, "{}  {}{}".format(r.node_path, r.parm_name,
                                                   "  ({})".format(kind) if kind else ""))
                is_asset = hasattr(r, "files")
                it.setToolTip(2, self._path_tip(r) if is_asset else
                              "\n".join(x for x in (r.text, r.target and "-> " + r.target, r.note) if x))
                if size is not None:
                    it.setData(3, SORT_ROLE, size)
                if r.ignored:
                    for col in range(len(values)):
                        it.setForeground(col, QtGui.QBrush(QtGui.QColor(128, 128, 128)))
                else:
                    if r.level in ("yellow", "red"):
                        it.setForeground(0, QtGui.QBrush(style.level_color(r.level)))
                    if not is_asset and not r.suggestion and values[3]:
                        it.setForeground(3, QtGui.QBrush(QtGui.QColor(140, 140, 140)))
                if self._row_key(r) in selected:
                    it.setSelected(True)
            g.setExpanded(group not in self._collapsed)
        tree.apply_sort()
        self._apply_filter_tree(tree)
        tree.setUpdatesEnabled(True)
        tree.verticalScrollBar().setValue(scroll)

    @staticmethod
    def _row_key(r):
        return r.key

    def _path_tip(self, r):
        lines = []
        if r.resolved and r.resolved != r.display:
            lines.append(r.resolved)
        if r.files:
            lines.append("{} file{} on disk".format(len(r.files), "s" if len(r.files) != 1 else ""))
            if len(r.files) > 1:
                lines.append(r.files[0])
                lines.append("…")
                lines.append(r.files[-1])
        if r.note:
            lines.append(r.note)
        return "\n".join(lines)

    def _group_summary(self, rows):
        c = scan.counts([r for r in rows if not r.ignored])
        parts = [(str(len(rows)), None)]
        for level in ("red", "yellow"):
            if c[level]:
                parts.append(("{} {}".format(c[level], WORDS[level]), level))
        return parts

    def _apply_filter(self, _text=None):
        for tree in (self.asset_tree, self.ref_tree):
            self._apply_filter_tree(tree)
        self._update_status()

    def _problems_toggled(self, on):
        self.settings["problems_only"] = bool(on)
        core.save_settings(settings_path(), self.settings)
        self._apply_filter()

    def _apply_filter_tree(self, tree):
        text = self.filter.text().strip().lower()
        problems = self.btn_problems.isChecked()
        for i in range(tree.topLevelItemCount()):
            g = tree.topLevelItem(i)
            visible = []
            for j in range(g.childCount()):
                it = g.child(j)
                r = it.data(0, ROW_ROLE)
                show = True
                if problems and (r.level in ("green", "grey")):
                    show = False
                if show and text:
                    hay = " ".join(it.text(c) for c in range(tree.columnCount())).lower()
                    show = all(word in hay for word in text.split())
                it.setHidden(not show)
                if show:
                    visible.append(r)
            g.setHidden(not visible)
            g.setData(0, GroupDelegate.SUMMARY_ROLE, self._group_summary(visible))

    def _update_header(self):
        ctx = self.ctx
        if ctx is None:
            return
        self.project_label.setText("${}  {}".format(ctx.root_var, ctx.root))
        warn = []
        if ctx.untitled:
            warn.append("Scene is not saved: Locate All needs a saved .hip")
        if ctx.root_warning:
            warn.append(ctx.root_warning)
        self.warn_label.setText("   ".join(warn))
        for index, rows in ((0, self.assets), (1, self.refs)):
            active = [r for r in rows if not r.ignored]
            worst = "green"
            for level in ("yellow", "red"):
                if any(r.level == level for r in active):
                    worst = level
            if not active:
                worst = "grey"
            self.tabs.setTabIcon(index, style.dot_icon(worst, 12))
            bad = sum(1 for r in active if r.level in ("yellow", "red"))
            self.tabs.setTabText(index, ("Assets", "Refs")[index] + ("  {}".format(bad) if bad else ""))
        self.btn_locate.setEnabled(not ctx.untitled)

    def _update_status(self, error=""):
        if error:
            self.status_label.setText(error)
            return
        assets = self.tabs.currentIndex() == 0
        everything = self.assets if assets else self.refs
        rows = [r for r in everything if not r.ignored and r.status != "plugin"]
        c = scan.counts(rows)

        def dot(level, n):
            rgb = style.LEVEL_RGB[level]
            return ('<span style="color: rgb(%d,%d,%d)">\u25cf</span>&nbsp;<b>%d</b>'
                    % (rgb[0], rgb[1], rgb[2], n))

        text = "{} {}&nbsp;&nbsp;&nbsp;{}&nbsp;&nbsp;&nbsp;{}&nbsp;&nbsp;&nbsp;{}".format(
            len(rows), "assets" if assets else "references",
            dot("green", c["green"]), dot("yellow", c["yellow"]), dot("red", c["red"]))
        if assets:
            files = {}
            for r in rows:
                if r.status == "external" and not r.is_output:
                    files[tuple(r.files) or r.key] = r.size
            if files:
                text += "&nbsp;&nbsp;&nbsp;{} to copy".format(core.human_size(sum(files.values())))
        ignored = sum(1 for r in everything if r.ignored)
        if ignored:
            text += "&nbsp;&nbsp;&nbsp;{} ignored".format(ignored)
        self.status_label.setTextFormat(Qt.RichText)
        self.status_label.setText(text)

    def _current_tree(self):
        return self.asset_tree if self.tabs.currentIndex() == 0 else self.ref_tree

    def _focus_filter(self):
        self.filter.setFocus()
        self.filter.selectAll()

    def _on_hip(self, event_type):
        if event_type in (hou.hipFileEventType.AfterLoad, hou.hipFileEventType.AfterClear,
                          hou.hipFileEventType.AfterSave, hou.hipFileEventType.AfterMerge):
            try:
                self._timer.start()
            except RuntimeError:
                pass

    # ---- menus

    def _fill_main_menu(self):
        m = self.menu
        m.clear()
        root = m.addMenu("Project Folder")
        root.setStyleSheet(style.menu_style())
        for var in ("HIP", "JOB"):
            a = root.addAction("$" + var, lambda v=var: self._set_setting("root_var", v))
            a.setCheckable(True)
            a.setChecked(self.settings.get("root_var", "HIP") == var)
        for key, text in (("keep_cross_context", "Keep Absolute Paths into Other Networks"),
                          ("relink_outputs", "Locate All Relinks Outputs"),
                          ("show_ignored", "Show Ignored Rows")):
            a = m.addAction(text, lambda k=key: self._set_setting(k, not self.settings.get(k)))
            a.setCheckable(True)
            a.setChecked(bool(self.settings.get(key)))
        m.addSeparator()
        m.addAction("Settings...", self.do_settings)
        m.addAction("Copy Report", self.do_copy_report)
        m.addAction("Show Project Folder", lambda: actions.reveal(self.ctx.root if self.ctx else ""))
        m.addSeparator()
        m.addAction("Expand All Groups", lambda: self._expand_all(True))
        m.addAction("Collapse All Groups", lambda: self._expand_all(False))
        m.addSeparator()
        from . import __version__
        m.addAction("ik_localizer %s" % __version__).setEnabled(False)

    def _set_setting(self, key, value):
        self.settings[key] = value
        core.save_settings(settings_path(), self.settings)
        self.refresh()

    def _expand_all(self, on):
        tree = self._current_tree()
        for i in range(tree.topLevelItemCount()):
            tree.topLevelItem(i).setExpanded(on)

    def _row_menu(self, tree, pos):
        item = tree.itemAt(pos)
        if item is not None and not item.isSelected():
            tree.clearSelection()
            item.setSelected(True)
        menu = self.build_row_menu(tree, tree.selected_rows())
        menu.exec_(tree.viewport().mapToGlobal(pos))

    def build_row_menu(self, tree, rows):
        """The right-click menu for the selected rows of a tab."""
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(style.menu_style())

        def add(text, slot, key=None, enabled=True):
            if key is not None:
                text += "\t" + QtGui.QKeySequence(key).toString(QtGui.QKeySequence.NativeText)
            a = menu.addAction(text, slot)
            a.setEnabled(enabled)
            return a

        if tree is self.asset_tree:
            todo = [r for r in rows if r.status in actions.ACTIONABLE and not r.ignored]
            single = len(rows) == 1
            add("Locate" + (" ({})".format(len(todo)) if len(todo) > 1 else ""),
                lambda: self.do_locate(todo), enabled=bool(todo))
            add("Replace Path...", lambda: self.do_replace(rows[0]),
                enabled=single and not rows[0].is_hda and bool(rows[0].edit_parm or rows[0].key))
            removable = [r for r in rows if not r.is_hda and not r.cache_tree]
            add("Remove", lambda: self.do_remove(removable),
                Qt.Key_Backspace if MAC else Qt.Key_Delete, enabled=bool(removable))
            menu.addSeparator()
            add("Go to Node", lambda: self.do_go_to(rows), Qt.Key_Return, enabled=bool(rows))
            add("Show in Finder" if MAC else "Show in Explorer",
                lambda: actions.reveal((rows[0].files or [rows[0].resolved])[0]),
                enabled=single and bool(rows[0].resolved or rows[0].files))
            add("Copy Path", self.do_copy_paths, "Ctrl+C", enabled=bool(rows))
        else:
            fix = [r for r in rows if r.fixable and not r.ignored]
            add("Make Relative" + (" ({})".format(len(fix)) if len(fix) > 1 else ""),
                lambda: self.do_make_relative(fix), enabled=bool(fix))
            menu.addSeparator()
            add("Go to Node", lambda: self.do_go_to(rows), Qt.Key_Return, enabled=bool(rows))
            add("Copy Expression", self.do_copy_paths, "Ctrl+C", enabled=bool(rows))
        menu.addSeparator()
        if rows and all(r.ignored for r in rows):
            add("Unignore", lambda: self.do_ignore(rows, False))
        else:
            add("Ignore", lambda: self.do_ignore(rows, True), enabled=bool(rows))
        menu.addSeparator()
        from . import __version__
        menu.addAction("ik_localizer %s" % __version__).setEnabled(False)
        return menu

    def _double_clicked(self, tree, item):
        r = item.data(0, ROW_ROLE)
        if r is not None:
            self.do_go_to([r])

    # ---- actions

    def _guard_saved(self):
        if self.ctx is None or self.ctx.untitled:
            QtWidgets.QMessageBox.information(
                self, "IK Localizer",
                "Save the scene first: files are collected next to the .hip ($HIP).")
            return False
        return True

    def do_locate_all(self):
        self.refresh()
        rows = [r for r in self.assets if r.status in actions.ACTIONABLE and not r.ignored]
        self.do_locate(rows, everything=True)

    def do_locate(self, rows, everything=False):
        if not self._guard_saved():
            return
        if not rows:
            QtWidgets.QMessageBox.information(
                self, "IK Localizer", "Nothing to locate: every file is already in the project.")
            return
        plan = actions.plan_locate(rows, self.ctx, bool(self.settings.get("relink_outputs", False)))
        if not plan.items:
            reasons = ["{} {}: {}".format(r.node_path, r.parm_name, why) for r, why in plan.skipped]
            QtWidgets.QMessageBox.information(
                self, "IK Localizer", "Nothing to locate." +
                ("\n\n" + "\n".join(reasons[:20]) if reasons else ""))
            return
        dlg = locate_dialog(plan, self.ctx, "Locate All" if everything else "Locate", self)
        if dlg.exec_() != QtWidgets.QDialog.Accepted:
            return
        if dlg.remember.isChecked():
            actions.set_ignored([it.row for it in dlg.unchecked()], True)
        plan = plan.subset(dlg.checked())
        if not plan.items:
            return
        results = self._copy_with_progress(plan.copy_jobs())
        if results is None:
            return
        report = actions.apply_plan(plan, results, self.ctx)
        self.refresh()
        self._report("Locate", report.text(), report.errors)

    def _copy_with_progress(self, jobs):
        if not jobs:
            return {}
        total = 0
        for s, _d in jobs:
            try:
                total += os.path.getsize(s) if os.path.isfile(s) else 0
            except OSError:
                pass
        progress = QtWidgets.QProgressDialog("Copying files…", "Cancel", 0, 1000, self)
        progress.setWindowTitle("IK Localizer")
        progress.setWindowModality(Qt.ApplicationModal)
        progress.setMinimumDuration(300)
        progress.setStyleSheet(style.houdini_style_sheet())
        thread = CopyThread(jobs, self)
        loop = QtCore.QEventLoop()

        def on_progress(done, label):
            if label:
                progress.setLabelText("Copying {}".format(os.path.basename(label)))
            progress.setValue(int(1000 * done / total) if total else 0)

        thread.progressed.connect(on_progress)
        progress.canceled.connect(lambda: setattr(thread, "cancel", True))
        thread.finished.connect(loop.quit)
        thread.start()
        loop.exec_()
        progress.reset()
        progress.deleteLater()
        results = thread.results
        if thread.cancel:
            done = sum(1 for v in results.values() if v is None)
            style.status("copy cancelled after {} file(s); nothing relinked for the rest".format(done))
        return results

    def do_make_relative_all(self):
        self.refresh()
        self.do_make_relative([r for r in self.refs if r.fixable and not r.ignored], everything=True)

    def do_make_relative(self, rows, everything=False):
        if not rows:
            QtWidgets.QMessageBox.information(self, "IK Localizer", "No absolute paths to rewrite.")
            return
        manual = [r for r in self.refs if r.status == "manual" and not r.ignored] if everything else []
        dlg = relative_dialog(rows, manual, self)
        if dlg.exec_() != QtWidgets.QDialog.Accepted:
            return
        if dlg.remember.isChecked():
            actions.set_ignored(dlg.unchecked(), True)
        rows = dlg.checked()
        if not rows:
            return
        done, errors = actions.make_relative(rows)
        self.refresh()
        self._report("Make Relative", "{} path{} made relative".format(done, "s" if done != 1 else ""),
                     errors)

    def do_remove(self, rows):
        if not rows:
            return
        names = "\n".join("{}  {}".format(r.node_path, r.parm_name) for r in rows[:15])
        more = "\n… and {} more".format(len(rows) - 15) if len(rows) > 15 else ""
        answer = QtWidgets.QMessageBox.question(
            self, "Remove", "Clear the path of {} parameter{}? Files on disk stay.\n\n{}{}".format(
                len(rows), "s" if len(rows) != 1 else "", names, more))
        if answer != QtWidgets.QMessageBox.Yes:
            return
        done, errors = actions.remove(rows)
        self.refresh()
        self._report("Remove", "{} path{} cleared".format(done, "s" if done != 1 else ""), errors)

    def do_replace(self, row):
        start = os.path.dirname(row.resolved) if row.resolved else (self.ctx.root if self.ctx else "")
        while start and not os.path.isdir(start):
            start = os.path.dirname(start)
        try:
            picked = hou.ui.selectFile(
                start_directory=(start + "/") if start else None, title="Replace Path",
                collapse_sequences=True,
                file_type=hou.fileType.Directory if row.cache_tree else hou.fileType.Any,
                chooser_mode=hou.fileChooserMode.Read)
        except Exception:
            picked = QtWidgets.QFileDialog.getOpenFileName(self, "Replace Path", start)[0]
        if not picked:
            return
        try:
            actions.replace_path(row, picked, self.ctx)
        except Exception as exc:
            self._report("Replace Path", "", [(row.node_path, str(exc))])
            return
        self.refresh()
        style.status("path replaced on {}".format(row.node_path))

    def do_ignore(self, rows, on):
        actions.set_ignored(rows, on)
        self.refresh()

    def do_go_to(self, rows):
        if rows:
            actions.go_to_node(rows[0].node_path)

    def do_copy_paths(self):
        tree = self._current_tree()
        rows = tree.selected_rows()
        if not rows:
            return
        if tree is self.asset_tree:
            text = "\n".join(r.resolved or r.display for r in rows)
        else:
            text = "\n".join(r.text or r.literal for r in rows)
        QtWidgets.QApplication.clipboard().setText(text)

    def do_settings(self):
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec_() == QtWidgets.QDialog.Accepted:
            self.settings = dlg.result_settings()
            core.save_settings(settings_path(), self.settings)
            self.refresh()

    def do_copy_report(self):
        lines = ["IK Localizer report: {}".format(hou.hipFile.path()), ""]
        for title, rows, groups in (("ASSETS", self.assets, scan.ASSET_GROUPS),
                                    ("REFS", self.refs, scan.REF_GROUPS)):
            lines.append("== " + title)
            for g in groups:
                members = [r for r in rows if r.group == g]
                if not members:
                    continue
                lines.append("-- {} ({})".format(g, len(members)))
                for r in members:
                    path = getattr(r, "display", None) or getattr(r, "literal", "")
                    lines.append("  [{}] {} {}  {}  {}".format(r.label, r.node_path, r.parm_name,
                                                             path, r.note or ""))
            lines.append("")
        QtWidgets.QApplication.clipboard().setText("\n".join(lines))
        style.status("report copied to the clipboard")

    def _report(self, title, text, errors):
        style.status("{}: {}".format(title, text), error=bool(errors))
        self.status_label.setText("{}: {}".format(title, text))
        if errors:
            dlg = ListDialog(title, "{}.\n{}:".format(text, _plural(len(errors), "problem")),
                             ["{}: {}".format(w, e) for w, e in errors], self)
            dlg.exec_()

    # ---- life cycle

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._timer.stop()
        except RuntimeError:
            pass
        try:
            hou.hipFile.removeEventCallback(self._cb_hip)
        except Exception:
            pass

    def closeEvent(self, ev):
        self.shutdown()
        QtWidgets.QWidget.closeEvent(self, ev)


# ----------------------------------------------------------------- window ---

_window = None


class LocalizerWindow(QtWidgets.QWidget):
    """The floating window the shelf tool opens (the same panel as the pane tab)."""

    def __init__(self, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.setWindowFlags(Qt.Tool if parent is not None else Qt.Window)
        self.setWindowTitle("IK Localizer")
        self.setStyleSheet(style.houdini_style_sheet())
        self.panel = LocalizerPanel(self)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.panel)
        geo = self.panel.settings.get("window")
        if isinstance(geo, list) and len(geo) == 4:
            self.setGeometry(*geo)
        else:
            self.resize(1400, 680)

    def closeEvent(self, ev):
        g = self.geometry()
        self.panel.settings["window"] = [g.x(), g.y(), g.width(), g.height()]
        core.save_settings(settings_path(), self.panel.settings)
        self.panel.shutdown()
        global _window
        _window = None
        QtWidgets.QWidget.closeEvent(self, ev)


def show():
    """Open the window (or bring the open one forward and refresh it)."""
    global _window
    if _window is not None:
        try:
            _window.show()
            _window.raise_()
            _window.activateWindow()
            _window.panel.refresh()
            return _window
        except RuntimeError:
            _window = None
    try:
        parent = hou.qt.mainWindow()
    except Exception:
        parent = None
    _window = LocalizerWindow(parent)
    _window.setAttribute(Qt.WA_DeleteOnClose, True)
    _window.show()
    return _window
