"""The node menu: right-click on a SOP in a Network Editor -> IK Materials (wired up in OPmenu.xml).

  Show in Panel              a Material SOP's materials selected in the IK Materials panel
  Materials from Groups...   a material per primitive group, assigned by one Material SOP
  Separate Material SOPs     a Material SOP with several materials becomes one node per material
"""
import hou

from .qt import QtWidgets, Qt
from . import scene
from .panel import status, theme_color

TITLE = "Materials from Groups"


# ------------------------------------------------------------------ when the menu items show

def _node(kwargs):
    node = kwargs.get("node") if kwargs else None
    return node if node is not None and scene.alive(node) else None


def show_from_groups(kwargs):
    """On any SOP."""
    try:
        node = _node(kwargs)
        return node is not None and node.type().category() == hou.sopNodeTypeCategory()
    except Exception:
        return False


def _sop_materials(node):
    """The materials a Material SOP's slots point at, each once, in slot order."""
    if not scene._is_material_sop(node):
        return []
    out = []
    for material in scene._slot_materials(node):
        if material is not None and scene.is_material(material) and material not in out:
            out.append(material)
    return out


def show_in_panel_item(kwargs):
    """On a Material SOP that holds a material."""
    try:
        node = _node(kwargs)
        return node is not None and bool(_sop_materials(node))
    except Exception:
        return False


def show_separate(kwargs):
    """On a Material SOP that holds more than one material."""
    try:
        node = _node(kwargs)
        return node is not None and scene.can_separate(node)
    except Exception:
        return False


# ------------------------------------------------------------------ the window

def _styled(dialog):
    try:
        dialog.setStyleSheet(hou.qt.styleSheet())
    except Exception:
        pass


def _dialog_style():
    """The rows on the darker ground of Houdini's menu titles, the hints in the theme's grey."""
    return """
QScrollArea#ikm_scroll { border: 1px solid %(shadow)s; background-color: %(ground)s; }
QFrame#ikm_rows { background-color: %(ground)s; }
QLabel#ikm_head { color: %(text)s; font-weight: bold; }
QLabel#ikm_note, QLabel#ikm_arrow { color: %(hint)s; }
""" % {"shadow": theme_color("MenuShadow", "#262626"), "ground": theme_color("MenuTitleBG", "#2b2b2b"),
       "text": theme_color("MenuText", "#cccccc"), "hint": theme_color("MenuTextDisabled", "#a1a1a1")}


class GroupsDialog(QtWidgets.QDialog):
    """Materials from Groups: a row per primitive group. The box says whether the group gets a
    material, the list next to it which one:

        New <name>          a new material named after the group (the default)
        <name>  (existing)  the material of that name in /mat, if there is one (then the default)
        any other material of /mat
        Preset: <name>      a new material made from the preset

    One window: up to 0.7.2 a second one asked "re-use or create new" for names that were taken.
    Up to 0.7.1 and again since 0.7.3 a window of our own; in 0.7.2 Houdini's list chooser
    (hou.ui.selectFromList), which could not pick the material and looked bare."""

    ROWS_VISIBLE = 10           # more groups than this: the rows scroll

    def __init__(self, sop, groups, parent=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.setWindowTitle(TITLE)
        _styled(self)
        self.setStyleSheet(self.styleSheet() + _dialog_style())
        self._groups = list(groups)
        reuse = scene.group_materials(sop, groups)
        fresh = scene.group_materials(sop, groups, dict((g, "new") for g in groups))
        mats = scene.listed()             # in the order of the panel, groups and all
        presets = scene.user_templates()

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)
        head = QtWidgets.QLabel(sop.path())
        head.setObjectName("ikm_head")
        layout.addWidget(head)
        note = QtWidgets.QLabel("Each checked group gets the material picked next to it. "
                                "One Material SOP below the node assigns them all.")
        note.setObjectName("ikm_note")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addSpacing(4)

        rows = QtWidgets.QFrame()
        rows.setObjectName("ikm_rows")
        grid = QtWidgets.QGridLayout(rows)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(2, 1)
        self.boxes, self.combos = [], []
        for row, (group, plan, new_plan) in enumerate(zip(groups, reuse, fresh)):
            existing = plan[2]
            box = QtWidgets.QCheckBox(group)
            box.setChecked(True)
            arrow = QtWidgets.QLabel("\u2192")
            arrow.setObjectName("ikm_arrow")
            combo = QtWidgets.QComboBox()
            combo.addItem("New  %s" % new_plan[1], "new")
            if existing is not None:
                combo.addItem("%s  (existing)" % existing.name(), "reuse")
                combo.setCurrentIndex(1)
            others = [m for m in mats if m != existing]
            if others:
                combo.insertSeparator(combo.count())
                for material in others:
                    combo.addItem(material.name(), "node:" + material.path())
            if presets:
                combo.insertSeparator(combo.count())
                for name in presets:
                    combo.addItem("Preset: %s" % name, "preset:" + name)
            box.toggled.connect(combo.setEnabled)
            box.toggled.connect(lambda *args: self._update())
            combo.currentIndexChanged.connect(lambda *args: self._update())
            grid.addWidget(box, row, 0)
            grid.addWidget(arrow, row, 1)
            grid.addWidget(combo, row, 2)
            self.boxes.append(box)
            self.combos.append(combo)
        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("ikm_scroll")
        scroll.setWidget(rows)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(scroll, 1)

        bottom = QtWidgets.QHBoxLayout()
        for text, state in (("All", True), ("None", False)):
            button = QtWidgets.QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, s=state: self.set_all(s))
            bottom.addWidget(button)
        bottom.addStretch(1)
        self.ok_button = QtWidgets.QPushButton("Create")
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self.accept)
        cancel = QtWidgets.QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        bottom.addWidget(self.ok_button)
        bottom.addWidget(cancel)
        layout.addSpacing(4)
        layout.addLayout(bottom)

        row_height = max(self.combos[0].sizeHint().height(), self.boxes[0].sizeHint().height()) if groups else 24
        shown = min(len(groups), self.ROWS_VISIBLE)
        scroll.setMinimumHeight(shown * (row_height + 8) + 20)
        self.resize(max(520, self.sizeHint().width()), self.sizeHint().height())
        self._update()

    def set_all(self, checked):
        for box in self.boxes:
            box.setChecked(checked)

    def _update(self):
        chosen = [combo.currentData() for box, combo in zip(self.boxes, self.combos) if box.isChecked()]
        self.ok_button.setEnabled(bool(chosen))
        making = any(data == "new" or str(data).startswith("preset:") for data in chosen)
        self.ok_button.setText("Create" if making or not chosen else "Assign")

    def groups(self):
        """The checked groups, in the order of the geometry."""
        return [group for group, box in zip(self._groups, self.boxes) if box.isChecked()]

    def choices(self):
        """{group: what to give it} for the checked groups, as scene.group_materials takes it."""
        out = {}
        for group, box, combo in zip(self._groups, self.boxes, self.combos):
            if not box.isChecked():
                continue
            data = combo.currentData()
            if data.startswith("node:"):
                out[group] = hou.node(data[len("node:"):])
            elif data.startswith("preset:"):
                out[group] = ("preset", data[len("preset:"):])
            else:
                out[group] = data
        return out


# ------------------------------------------------------------------ the menu items

def _fail(error):
    message = error.instanceMessage() if hasattr(error, "instanceMessage") else str(error)
    status(message or str(error), error=True)


def materials_from_groups(kwargs):
    node = _node(kwargs)
    if node is None:
        return
    try:
        groups = scene.prim_groups(node)
        if not groups:
            hou.ui.displayMessage("%s has no primitive groups." % node.name(), title=TITLE)
            return
        dialog = GroupsDialog(node, groups, hou.qt.mainWindow())
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        chosen = dialog.groups()
        if not chosen:
            return
        sop, mats = scene.materials_from_groups(node, chosen, dialog.choices())
        status("%s: %d material%s from groups" % (sop.path(), len(mats), "" if len(mats) == 1 else "s"))
    except hou.Error as e:
        _fail(e)


def show_in_panel(kwargs, bring_front=True):
    """Select the Material SOP's materials in the IK Materials panel."""
    node = _node(kwargs)
    if node is None:
        return
    mats = _sop_materials(node)
    if not mats:
        status("%s holds no material" % node.name(), error=True)
        return
    from . import panel
    if panel.show_materials(mats, bring_front) == 0:
        status("no IK Materials panel is open", error=True)
    else:
        status("shown in IK Materials: %s" % ", ".join(m.name() for m in mats))


def separate(kwargs):
    node = _node(kwargs)
    if node is None:
        return
    try:
        nodes = scene.separate_material_sop(node)
        status("separated into %d Material SOPs: %s" % (len(nodes), ", ".join(n.name() for n in nodes)))
    except hou.Error as e:
        _fail(e)
