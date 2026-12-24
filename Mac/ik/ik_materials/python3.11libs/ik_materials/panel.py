"""The panel: a compact list of the scene's Redshift materials (names only, no header).

  click / Shift+click / Cmd+click   select, select a range, toggle
  double-click                      open the material in the editor window (Shift: a new window)
  drag inside the list              reorder (stored in the hip file)
  Alt+drag onto another material    the dragged one replaces it everywhere; the other is deleted
  Alt+drag onto empty space         duplicate the dragged materials
                                    (Alt, Cmd or Ctrl: whichever is held when the mouse is released)
  drag out of the list              onto a material path parameter, into a Network Editor or a viewport
  right-click                       menu
  Backspace / Delete, F2 / Return   delete, rename
  Cmd+C / Cmd+V                     copy / paste materials (Houdini's node clipboard: works across hip files)

A gray icon marks a material that nothing uses; the strip at the left edge of a row is its color label.
"""
import os
import sys
import time

import hou

from .qt import QtCore, QtGui, QtWidgets, Qt, Signal
from . import scene, editor

ROW_HEIGHT = 20
ICON_SIZE = 16
ID_ROLE = Qt.UserRole               # a material row: the node's session id (None on a folder row)
COLOR_ROLE = Qt.UserRole + 1        # the row's color label (QColor) or None
FOLDER_ROLE = Qt.UserRole + 2       # a folder row: its id; a material row: its folder's (None: top level)
IS_FOLDER_ROLE = Qt.UserRole + 3    # True on a folder row
OPEN_ROLE = Qt.UserRole + 4         # a folder row: open (its materials shown) or folded
COUNT_ROLE = Qt.UserRole + 5        # a folder row: how many materials it holds
LABEL_WIDTH = 3                     # the label is a strip this wide at the left edge of the row
INDENT = 16                         # a material in a folder is drawn this far right
ARROW_WIDTH = 14                    # the room for a folder's open / folded arrow
GRAY_ALPHA = 0.55                   # how much of an unused material's icon is left
MAC = sys.platform == "darwin"

CMD = Qt.ControlModifier            # Cmd on macOS, Ctrl elsewhere
SHIFT = Qt.ShiftModifier
NONE = Qt.NoModifier
_MODS = Qt.ControlModifier | Qt.ShiftModifier | Qt.AltModifier | Qt.MetaModifier
# The keys that turn a drag inside the list into "replace / duplicate": Alt, Cmd (Qt calls it
# Control on macOS) and Ctrl (Meta). All three, because the key that carries "Alt" on the keyboard
# is not always Option to the system: on a remapped or PC keyboard it arrives as Cmd.
DRAG_MODIFIERS = Qt.AltModifier | Qt.ControlModifier | Qt.MetaModifier
# The keys are matched as Qt names them, on the English layout. (Up to 0.8.0 letters were also
# matched by their physical key, for the Russian layout; not needed.)
#          action        key                 modifiers
HOTKEYS = [("delete",     Qt.Key_Backspace,   NONE),
           ("delete",     Qt.Key_Delete,      NONE),
           ("rename",     Qt.Key_F2,          NONE),
           ("rename",     Qt.Key_Return,      NONE),
           ("rename",     Qt.Key_Enter,       NONE),
           ("undo",       Qt.Key_Z,           CMD),
           ("redo",       Qt.Key_Z,           CMD | SHIFT),
           ("redo",       Qt.Key_Y,           CMD),
           ("select_all", Qt.Key_A,           CMD),
           ("copy",       Qt.Key_C,           CMD),
           ("paste",      Qt.Key_V,           CMD),
           ("group",      Qt.Key_G,           CMD),
           ("duplicate",  Qt.Key_D,           CMD),
           ("deselect",   Qt.Key_Escape,      NONE)]

DROP_LINE = QtGui.QColor(255, 165, 60)       # where a dragged row will land

STYLE = """
QListWidget { border: none; outline: none; }
QListWidget::item { height: %dpx; padding: 0px 4px; border: none; }
""" % ROW_HEIGHT

_icons = {}


def _gray(icon):
    """A black-and-white, faded copy of an icon."""
    pixmap = icon.pixmap(QtCore.QSize(ICON_SIZE, ICON_SIZE))
    image = pixmap.toImage().convertToFormat(QtGui.QImage.Format_ARGB32)
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            value = QtGui.qGray(color.rgb())
            image.setPixelColor(x, y, QtGui.QColor(value, value, value, int(color.alpha() * GRAY_ALPHA)))
    faded = QtGui.QPixmap.fromImage(image)
    faded.setDevicePixelRatio(pixmap.devicePixelRatio())
    result = QtGui.QIcon()
    for mode in (QtGui.QIcon.Normal, QtGui.QIcon.Selected, QtGui.QIcon.Active):
        result.addPixmap(faded, mode)
    return result


def node_icon(node, gray=False):
    """The node type's own icon (the RS Material Builder one), or None if Houdini has none.
    gray: the black-and-white version, for a material nothing uses."""
    try:
        name = node.type().icon()
    except hou.Error:
        return None
    if name not in _icons:
        try:
            # made at twice the size: Qt takes that one for a Retina screen, and scales it down for others
            _icons[name] = hou.qt.Icon(name, ICON_SIZE * 2, ICON_SIZE * 2)
        except Exception:
            _icons[name] = None
    if not gray or _icons[name] is None:
        return _icons[name]
    key = (name, "gray")
    if key not in _icons:
        try:
            _icons[key] = _gray(_icons[name])
        except Exception:
            _icons[key] = _icons[name]
    return _icons[key]


def swatch(rgb):
    """A small square of the color, as a menu icon."""
    pixmap = QtGui.QPixmap(12, 12)
    pixmap.fill(QtGui.QColor.fromRgbF(*rgb))
    return QtGui.QIcon(pixmap)


def theme_color(name, fallback, over=None, amount=0.0):
    """A color of Houdini's UI theme as #rrggbb (mixed `amount` of the way towards theme color
    `over`, if given)."""
    try:
        rgb = hou.ui.colorFromName(name).rgb()
        if over is not None:
            other = hou.ui.colorFromName(over).rgb()
            rgb = [a + (b - a) * amount for a, b in zip(rgb, other)]
        return "#%02x%02x%02x" % tuple(int(round(max(0.0, min(1.0, v)) * 255)) for v in rgb)
    except Exception:
        return fallback


def menu_style():
    """Our menus painted like Houdini's own right-click menus: flat rows on the menu color, the
    orange highlight, thin separators, colors from the UI theme (UIDark.hcs: MenuBG,
    MenuSelectedBG...). Inside a panel's style sheet a QMenu row has a padding and no background
    of its own, and Qt paints it as a beveled button."""
    return """
QMenu { background-color: %(bg)s; border: 1px solid %(shadow)s; padding: 4px 0px; }
QMenu::item { background-color: transparent; border: none; color: %(text)s; padding: 4px 30px 5px 14px; }
QMenu::item:selected:!disabled { background-color: %(selected)s; color: %(selected_text)s; }
QMenu::item:disabled { color: %(disabled)s; }
QMenu::separator { background-color: %(line)s; height: 1px; margin: 5px 0px; }
""" % {"bg": theme_color("MenuBG", "#3a3a3a"), "shadow": theme_color("MenuShadow", "#262626"),
       "text": theme_color("MenuText", "#cccccc"), "selected": theme_color("MenuSelectedBG", "#b36600"),
       "selected_text": theme_color("MenuTextSelected", "#ffffff"), "disabled": theme_color("MenuTextDisabled", "#a1a1a1"),
       "line": theme_color("MenuBG", "#5a5a5a", "MenuHighlight", 0.35)}


def _flag(value):
    return value.value if hasattr(value, "value") else int(value)


def match_hotkey(ev):
    """Action name for a QKeyEvent, or None."""
    mods, key = _flag(ev.modifiers() & _MODS), ev.key()
    for action, qkey, want in HOTKEYS:
        if key == qkey and mods == _flag(want):
            return action
    return None


_button_state = []      # macOS CGEventSourceButtonState, looked up once


def left_button_down():
    """Is the left mouse button physically down right now? (Qt's own state is stale after a native
    drag, and Esc ends a drag with the button still held.)"""
    if MAC:
        try:
            if not _button_state:
                import ctypes
                cg = ctypes.cdll.LoadLibrary(
                    "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
                cg.CGEventSourceButtonState.restype = ctypes.c_bool
                cg.CGEventSourceButtonState.argtypes = [ctypes.c_int32, ctypes.c_uint32]
                _button_state.append(cg.CGEventSourceButtonState)
            return bool(_button_state[0](0, 0))
        except Exception:
            pass
    return bool(QtWidgets.QApplication.mouseButtons() & Qt.LeftButton)


def scene_busy():
    """Is Houdini in the middle of loading or closing a scene? The scene is not to be read then:
    a timer of ours can fire while the file is still being put together."""
    try:
        return bool(hou.hipFile.isLoadingHipFile() or hou.hipFile.isShuttingDown())
    except (AttributeError, hou.Error):
        return False


def status(text, error=False):
    try:
        hou.ui.setStatusMessage("ik_materials: " + text,
                                hou.severityType.Error if error else hou.severityType.Message)
    except hou.Error:
        pass


def open_panels():
    """The IK Materials panels that are open in this Houdini (shown or behind another tab)."""
    return [w for w in QtWidgets.QApplication.allWidgets()
            if type(w).__name__ == "MaterialsPanel" and not getattr(w, "_closed", True)]


def show_materials(mats, bring_front=True):
    """Select the materials in every open IK Materials panel, scrolled to them (a folded group of
    theirs opens). bring_front: a panel's tab hidden behind another tab of its pane comes to the
    front. Returns how many panels there were."""
    if bring_front:
        for tab in hou.ui.paneTabs():
            try:
                if tab.type() == hou.paneTabType.PythonPanel and not tab.isCurrentTab():
                    interface = tab.activeInterface()
                    if interface is not None and interface.name() == "ik_materials":
                        tab.setIsCurrentTab()
            except (hou.Error, AttributeError):
                pass
    panels = open_panels()
    for widget in panels:
        widget.rebuild()
        widget.select_nodes(mats)
    return len(panels)


def drop_viewers():
    """Names of the Scene Viewers that take a drop from the list: the ones at SOP level (looking
    inside a geometry object). At object level the drop is left to Houdini."""
    names = set()
    try:
        for tab in hou.ui.paneTabs():
            if tab.type() == hou.paneTabType.SceneViewer and scene.viewer_takes_drop(tab):
                names.add(tab.name())
    except hou.Error:
        pass
    return names


def drop_pane_under_cursor(viewers):
    """The pane a drag out of the list can land on, if the cursor is over one: a Network Editor,
    or one of `viewers` (names of the Scene Viewers at SOP level)."""
    try:
        tab = hou.ui.paneTabUnderCursor()
    except hou.Error:
        return None
    if tab is None:
        return None
    if tab.type() == hou.paneTabType.NetworkEditor:
        return tab
    if tab.type() == hou.paneTabType.SceneViewer and tab.name() in viewers:
        return tab
    return None


class PaneDropFilter(QtCore.QObject):
    """Lives on the application for the length of one drag out of the list.

    Houdini's Network Editor does not take a node dragged from a Python panel, and its viewport
    at SOP level has no use for a material. A refused drop also makes macOS play its "the item
    flies back" animation and only then gives control back, so the Material SOP would show up
    half a second after the mouse is released. This filter answers for those panes instead:
    while the drag hovers a Network Editor, or a Scene Viewer at SOP level, the move is accepted
    (the cursor gets its + badge) and the drop is taken at once. Everywhere else (the parameter
    fields above all, and a viewport at object level) Houdini keeps handling the drag itself."""

    def __init__(self, on_drop, viewers, parent=None):
        QtCore.QObject.__init__(self, parent)
        self.on_drop = on_drop          # called with the pane tab the drop landed on
        self.handled = False
        # Scene Viewers that take the drop. Asked once, before the drag starts: what they show
        # cannot change while it is in flight, and a viewer is not queried from inside a drag event.
        self.viewers = viewers

    def eventFilter(self, obj, ev):
        kind = ev.type()
        if kind != QtCore.QEvent.DragMove and kind != QtCore.QEvent.Drop:
            return False
        # obj is only asked this one thing: PySide's wrapper for a Houdini widget does not survive
        # much (it reads "already deleted" a few calls later)
        if not obj.isWidgetType():
            return False            # the same event on its way through the QWindow
        tab = drop_pane_under_cursor(self.viewers)
        if tab is None:
            return False            # also our own list: the pane under the cursor is the panel
        ev.setDropAction(Qt.CopyAction)
        ev.accept()
        if kind == QtCore.QEvent.Drop:
            self.handled = True
            self.on_drop(tab)
        return True


def _key(entry):
    return (entry[0], entry[1])


def _first_staying(seq, key, moving):
    """In seq (keys in list order), key itself or the first one after it that is not moving
    (None: the end)."""
    if key is None or key not in seq:
        return None
    for item in seq[seq.index(key):]:
        if item not in moving:
            return item
    return None


def rearrange(structure, sids, fids, target):
    """The list structure after a drop: structure is [["folder", id, [material ids]] and
    ["material", id]] top first; sids are the materials dragged (in list order), fids the folders
    (a folder drag moves folders only). target:
        ("into", folder id)                     onto a folder row: on top of its materials
        ("insert", folder id or None, before)   before = ("material", id), ("folder", id) or None
                                                (the end): in that folder, or on the top level"""
    top_keys = [_key(e) for e in structure]
    if fids:
        moving = set(("folder", f) for f in fids)
        rest = [e for e in structure if _key(e) not in moving]
        moved = [e for e in structure if _key(e) in moving]
        if target[0] == "into" or target[1] is not None:
            before = ("folder", target[1])          # a folder lands on the top level
        else:
            before = target[2]
        before = _first_staying(top_keys, before, moving)
        at = [_key(e) for e in rest].index(before) if before is not None else len(rest)
        return rest[:at] + moved + rest[at:]
    moving = set(sids)
    rest = []
    for e in structure:
        if e[0] == "folder":
            rest.append(["folder", e[1], [m for m in e[2] if m not in moving]])
        elif e[1] not in moving:
            rest.append(["material", e[1]])
    if target[0] == "into" or target[1] is not None:
        folder = next((e for e in rest if e[0] == "folder" and e[1] == target[1]), None)
        if folder is None:
            return [list(e) for e in structure]
        if target[0] == "into":
            folder[2][0:0] = list(sids)
        else:
            old = next(e for e in structure if e[0] == "folder" and e[1] == target[1])[2]
            before = target[2][1] if target[2] is not None and target[2][0] == "material" else None
            before = _first_staying(old, before, moving)
            at = folder[2].index(before) if before is not None else len(folder[2])
            folder[2][at:at] = list(sids)
        return rest
    moving_keys = set(("material", m) for m in sids)
    before = _first_staying(top_keys, target[2], moving_keys)
    at = [_key(e) for e in rest].index(before) if before is not None else len(rest)
    rest[at:at] = [["material", m] for m in sids]
    return rest


class RowDelegate(QtWidgets.QStyledItemDelegate):
    """Draws a material group's row (open / folded arrow, name, how many materials it holds) and
    shifts the materials of a group to the right. Other rows are drawn as Qt draws them. (A group
    is a "folder" in this code: "group" is taken by primitive groups.)"""

    @staticmethod
    def shift(index):
        if index.data(IS_FOLDER_ROLE):
            return ARROW_WIDTH
        return INDENT if index.data(FOLDER_ROLE) else 0

    def paint(self, painter, option, index):
        shift = self.shift(index)
        if not shift:
            QtWidgets.QStyledItemDelegate.paint(self, painter, option, index)
            return
        opt = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget is not None else QtWidgets.QApplication.style()
        back = QtWidgets.QStyleOptionViewItem(opt)       # selection and hover across the whole row
        back.text = ""
        back.icon = QtGui.QIcon()
        style.drawControl(QtWidgets.QStyle.CE_ItemViewItem, back, painter, widget)
        folder = bool(index.data(IS_FOLDER_ROLE))
        count = str(index.data(COUNT_ROLE) or 0) if folder else ""
        room = opt.fontMetrics.horizontalAdvance(count) + 10 if folder else 0
        opt.rect = opt.rect.adjusted(shift, 0, -room, 0)
        style.drawControl(QtWidgets.QStyle.CE_ItemViewItem, opt, painter, widget)
        if not folder:
            return
        selected = bool(option.state & QtWidgets.QStyle.State_Selected)
        color = option.palette.color(QtGui.QPalette.HighlightedText if selected else QtGui.QPalette.Text)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        arrow = color
        arrow.setAlpha(190)
        painter.setPen(Qt.NoPen)
        painter.setBrush(arrow)
        cx, cy = option.rect.left() + 1 + ARROW_WIDTH / 2.0, option.rect.center().y() + 0.5
        if index.data(OPEN_ROLE):
            points = [(cx - 4, cy - 2), (cx + 4, cy - 2), (cx, cy + 3)]
        else:
            points = [(cx - 2, cy - 4), (cx + 3, cy), (cx - 2, cy + 4)]
        painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in points]))
        muted = option.palette.color(QtGui.QPalette.HighlightedText if selected else QtGui.QPalette.Text)
        muted.setAlpha(120)
        painter.setPen(muted)
        painter.drawText(option.rect.adjusted(0, 0, -6, 0), Qt.AlignVCenter | Qt.AlignRight, count)
        painter.restore()

    def updateEditorGeometry(self, editor, option, index):
        opt = QtWidgets.QStyleOptionViewItem(option)
        opt.rect = opt.rect.adjusted(self.shift(index), 0, 0, 0)
        QtWidgets.QStyledItemDelegate.updateEditorGeometry(self, editor, opt, index)


class MaterialList(QtWidgets.QListWidget):
    layoutChanged = Signal(list)        # the list structure after a drag inside it (see rearrange)
    droppedOnPane = Signal(list, object)        # row ids, the Houdini pane tab they landed on
    replaceRequested = Signal(object, object)   # Alt+drag: dragged row id, id of the row to replace
    duplicateRequested = Signal(list)           # Alt+drag onto empty space: the dragged row ids
    folderToggled = Signal(object)              # a click on a folder's arrow: the folder id

    def __init__(self, parent=None):
        QtWidgets.QListWidget.__init__(self, parent)
        view = QtWidgets.QAbstractItemView
        self.setSelectionMode(view.ExtendedSelection)
        self.setEditTriggers(view.NoEditTriggers)
        self.setUniformItemSizes(True)
        self.setIconSize(QtCore.QSize(ICON_SIZE, ICON_SIZE))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(view.ScrollPerPixel)
        self.setTextElideMode(Qt.ElideRight)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)        # we draw our own line (see paintEvent)
        self.setDragDropMode(view.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setStyleSheet(STYLE)
        self.setItemDelegate(RowDelegate(self))
        self.itemSelectionChanged.connect(self._unselect_hidden)
        self.paths_for = lambda ids: []          # set by the panel
        self._dropped_inside = False
        self._drop = None                        # where a drag inside the list would land, while it hovers
        self._replace_row = None                 # the row an Alt+drag would replace, while it hovers
        self._drag_ids = []                      # the materials being dragged
        self._drag_folders = []                  # the folders being dragged

    # ---- rows

    @staticmethod
    def is_folder(item):
        return item is not None and bool(item.data(IS_FOLDER_ROLE))

    def ids(self):
        """The materials, in list order (folded ones too)."""
        return [i for i in (self.item(r).data(ID_ROLE) for r in range(self.count())) if i is not None]

    def selected_ids(self):
        rows = sorted(self.row(item) for item in self.selectedItems() if not self.is_folder(item))
        return [self.item(r).data(ID_ROLE) for r in rows]

    def selected_folders(self):
        rows = sorted(self.row(item) for item in self.selectedItems() if self.is_folder(item))
        return [self.item(r).data(FOLDER_ROLE) for r in rows]

    def folder_item(self, fid):
        for r in range(self.count()):
            item = self.item(r)
            if self.is_folder(item) and item.data(FOLDER_ROLE) == fid:
                return item
        return None

    def structure(self):
        """The list as rearrange() takes it."""
        out = []
        for r in range(self.count()):
            item = self.item(r)
            if self.is_folder(item):
                out.append(["folder", item.data(FOLDER_ROLE), []])
            elif item.data(FOLDER_ROLE) is not None and out and out[-1][0] == "folder":
                out[-1][2].append(item.data(ID_ROLE))
            else:
                out.append(["material", item.data(ID_ROLE)])
        return out

    def editing(self):
        return self.state() == QtWidgets.QAbstractItemView.EditingState

    def _unselect_hidden(self):
        """The materials of a folded group are never selected, however the selection came about
        (a range picked across the group): what is not seen is not deleted or moved."""
        for item in self.selectedItems():
            if self.isRowHidden(self.row(item)):
                item.setSelected(False)

    # ---- mouse

    def mousePressEvent(self, ev):
        pos = ev.position().toPoint()
        item = self.itemAt(pos)
        if ev.button() == Qt.LeftButton and item is None:
            self.clearSelection()
            self.setCurrentItem(None)
        elif ev.button() == Qt.LeftButton and self.is_folder(item) and \
                pos.x() < self.visualItemRect(item).left() + ARROW_WIDTH + 2 and \
                not (ev.modifiers() & (Qt.ShiftModifier | CMD)):
            self.folderToggled.emit(item.data(FOLDER_ROLE))     # the arrow: open / fold, nothing selected
            ev.accept()
            return
        QtWidgets.QListWidget.mousePressEvent(self, ev)

    def _paint_labels(self):
        """The color labels: a strip at the left edge of each row that has one."""
        painter = None
        if not self.count():
            return
        # only the rows on screen: the list may be long, and this runs on every repaint
        first = self.indexAt(QtCore.QPoint(1, 0))
        last = self.indexAt(QtCore.QPoint(1, self.viewport().height() - 1))
        rows = range(first.row() if first.isValid() else 0, (last.row() if last.isValid() else self.count() - 1) + 1)
        for row in rows:
            color = self.item(row).data(COLOR_ROLE)
            if color is None or self.isRowHidden(row):
                continue
            rect = self.visualRect(self.model().index(row, 0))
            if painter is None:
                painter = QtGui.QPainter(self.viewport())
            painter.fillRect(0, rect.top() + 1, LABEL_WIDTH, rect.height() - 2, color)
        if painter is not None:
            painter.end()

    def paintEvent(self, ev):
        QtWidgets.QListWidget.paintEvent(self, ev)
        self._paint_labels()
        if self.count() == 0:
            painter = QtGui.QPainter(self.viewport())
            color = self.palette().color(QtGui.QPalette.Text)
            color.setAlpha(90)
            painter.setPen(color)
            painter.drawText(self.viewport().rect().adjusted(8, 6, -8, -6),
                             Qt.AlignTop | Qt.AlignLeft | Qt.TextWordWrap,
                             "No materials in /mat\nRight-click: New Material")
            painter.end()
            return
        frame = None
        if self._drop is not None and self._drop[0] == "insert":
            painter = QtGui.QPainter(self.viewport())
            x, y = self._drop[4], self._drop[3]
            painter.fillRect(x, max(0, y - 1), self.viewport().width() - x, 2, DROP_LINE)
            painter.end()
        elif self._drop is not None:
            frame = self._drop[2]                    # onto a folder
        elif self._replace_row is not None and self._replace_row < self.count():
            frame = self.visualRect(self.model().index(self._replace_row, 0))
        if frame is not None:
            painter = QtGui.QPainter(self.viewport())
            painter.setPen(QtGui.QPen(DROP_LINE, 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(frame.adjusted(1, 1, -1, -1))
            painter.end()

    # ---- drag and drop

    def _next_visible(self, row):
        row += 1
        while row < self.count() and self.isRowHidden(row):
            row += 1
        return row if row < self.count() else None

    def _last_visible(self):
        row = self.count() - 1
        while row >= 0 and self.isRowHidden(row):
            row -= 1
        return row if row >= 0 else None

    def _row_key(self, row):
        item = self.item(row)
        return ("folder", item.data(FOLDER_ROLE)) if self.is_folder(item) else ("material", item.data(ID_ROLE))

    def _drop_target(self, pos):
        """Where a drop at pos lands, with what shows it:
            ("into", folder id, the folder row's rect)
            ("insert", folder id or None, before (a row key or None: the end), line y, line x)"""
        index = self.indexAt(pos)
        if not index.isValid():
            last = self._last_visible()
            y = self.visualRect(self.model().index(last, 0)).bottom() + 1 if last is not None else 0
            return ("insert", None, None, y, 0)
        row = index.row()
        rect = self.visualRect(index)
        item = self.item(row)
        if self.is_folder(item) and not self._drag_folders:
            band = rect.height() // 4
            if rect.top() + band <= pos.y() <= rect.bottom() - band:
                return ("into", item.data(FOLDER_ROLE), rect)
        before = row if pos.y() < rect.center().y() else self._next_visible(row)
        if before is None:
            return ("insert", None, None, rect.bottom() + 1, 0)
        below = self.item(before)
        fid = None if self.is_folder(below) else below.data(FOLDER_ROLE)
        if fid is not None and self._drag_folders:
            # folders stay on the top level: before the folder this row is in
            before = self.row(self.folder_item(fid))
            fid = None
        y = self.visualRect(self.model().index(before, 0)).top()
        return ("insert", fid, self._row_key(before), y, INDENT if fid is not None else 0)

    def _set_drop(self, drop, replace_row=None):
        """Show where the drag would land: a line between rows, a frame around a folder (into it)
        or around the row to be replaced (Alt+drag)."""
        if drop != self._drop or replace_row != self._replace_row:
            self._drop, self._replace_row = drop, replace_row
            self.viewport().repaint()       # at once: update() is not served during a drag

    def _set_drop_row(self, row, replace_row=None):
        self._set_drop(None, replace_row)

    @staticmethod
    def modifier_down():
        """Is Alt, Cmd or Ctrl held right now? Asked from the system: the state Qt keeps is not refreshed
        during a native drag."""
        return bool(QtWidgets.QApplication.queryKeyboardModifiers() & DRAG_MODIFIERS)

    def _replace_target(self, pos):
        """The row an Alt+drop at pos would replace: a material row other than the dragged one,
        and only when a single material is dragged."""
        if len(self._drag_ids) != 1 or self._drag_folders:
            return None
        index = self.indexAt(pos)
        if not index.isValid():
            return None
        item = self.item(index.row())
        if self.is_folder(item) or item.data(ID_ROLE) == self._drag_ids[0]:
            return None
        return index.row()

    def _drag_pixmap(self, names):
        text = names[0] if len(names) == 1 else "%s  +%d" % (names[0], len(names) - 1)
        metrics = self.fontMetrics()
        width, height = metrics.horizontalAdvance(text) + 14, ROW_HEIGHT
        ratio = self.devicePixelRatioF()
        pixmap = QtGui.QPixmap(int(width * ratio), int(height * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QtGui.QColor(40, 40, 40, 215))
        painter.drawRoundedRect(QtCore.QRectF(0, 0, width, height), 3, 3)
        painter.setPen(QtGui.QColor(230, 230, 230))
        painter.setFont(self.font())
        painter.drawText(QtCore.QRectF(7, 0, width - 14, height), Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.end()
        return pixmap

    def startDrag(self, supported):
        folders = self.selected_folders()
        if folders:
            # folders move within the list only: nothing to give to Houdini's panes
            names = [self.folder_item(f).text() for f in folders]
            mime = self.model().mimeData(self.selectedIndexes())
            drag = QtGui.QDrag(self)
            drag.setMimeData(mime)
            drag.setPixmap(self._drag_pixmap(names))
            drag.setHotSpot(QtCore.QPoint(-10, ROW_HEIGHT // 2))
            self._drag_ids, self._drag_folders = [], folders
            try:
                drag.exec(Qt.MoveAction, Qt.MoveAction)
            finally:
                self._drag_folders = []
                self._set_drop(None)
            return
        ids = self.selected_ids()
        paths = self.paths_for(ids)
        if not paths:
            return
        mime = self.model().mimeData(self.selectedIndexes())      # lets the view draw its indicator
        mime.setData(hou.qt.mimeType.nodePath, "\t".join(paths).encode("utf-8"))
        mime.setText(paths[0])
        drag = QtGui.QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self._drag_pixmap([p.rsplit("/", 1)[-1] for p in paths]))
        drag.setHotSpot(QtCore.QPoint(-10, ROW_HEIGHT // 2))
        self._dropped_inside = False
        self._drag_ids, self._drag_folders = ids, []
        app = QtWidgets.QApplication.instance()
        viewers = drop_viewers()
        selection = scene.selected_object_materials()    # for a drop on one of several selected objects
        net_filter = PaneDropFilter(lambda tab: self.droppedOnPane.emit(ids, tab), viewers)
        app.installEventFilter(net_filter)
        try:
            drag.exec(Qt.CopyAction | Qt.MoveAction | Qt.LinkAction, Qt.MoveAction)
        finally:
            app.removeEventFilter(net_filter)
        self._set_drop(None)
        inside = self.rect().contains(self.mapFromGlobal(QtGui.QCursor.pos()))
        if not inside:
            # no mouse moves reached the list during the drag: drop its stale hover highlight
            QtWidgets.QApplication.sendEvent(self.viewport(), QtCore.QEvent(QtCore.QEvent.Leave))
            # Fallback for a pane the filter did not get to answer for.
            # The button still down = the drag was cancelled with Esc, not dropped.
            if not net_filter.handled and not self._dropped_inside and not left_button_down():
                tab = drop_pane_under_cursor(viewers)
                if tab is not None:
                    self.droppedOnPane.emit(ids, tab)
                elif selection:
                    self._spread(paths, selection)
        self._drag_ids = []
        finished = getattr(self, "drag_finished", None)      # set by the panel
        if finished is not None:
            finished()

    def _spread(self, paths, selection, tries=3):
        """Houdini has just handled the drop itself. If it gave the material to one of several
        selected objects, the rest of them get it too. Houdini may assign a moment after the
        drag returns, hence the retries."""
        try:
            message = scene.spread_to_selection(paths, selection)
        except hou.Error:
            return
        if message:
            status(message)
            finished = getattr(self, "drag_finished", None)
            if finished is not None:
                finished()
        elif tries > 1:
            QtCore.QTimer.singleShot(120, lambda: self._spread(paths, selection, tries - 1))

    def dragEnterEvent(self, ev):
        if ev.source() is self:
            QtWidgets.QListWidget.dragEnterEvent(self, ev)
        else:
            ev.ignore()

    def dragMoveEvent(self, ev):
        if ev.source() is self:
            QtWidgets.QListWidget.dragMoveEvent(self, ev)     # auto-scroll near the edges
            pos = ev.position().toPoint()
            if self.modifier_down() and not self._drag_folders:
                self._set_drop(None, self._replace_target(pos))
            else:
                self._set_drop(self._drop_target(pos))
            # the proposed action, not Move: a held modifier narrows what macOS allows (Alt: Copy only)
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragLeaveEvent(self, ev):
        self._set_drop(None)
        QtWidgets.QListWidget.dragLeaveEvent(self, ev)

    def dropEvent(self, ev):
        if ev.source() is not self:
            ev.ignore()
            return
        self._dropped_inside = True
        made_here = not self._drag_ids and not self._drag_folders
        if made_here:
            # a drop that did not start in our startDrag (a test): what is dragged is the selection
            self._drag_folders = self.selected_folders()
            self._drag_ids = [] if self._drag_folders else self.selected_ids()
        try:
            self._drop_here(ev)
        finally:
            if made_here:
                self._drag_ids, self._drag_folders = [], []

    def _drop_here(self, ev):
        pos = ev.position().toPoint()
        alt = self.modifier_down() and not self._drag_folders
        target = None if alt else self._drop_target(pos)
        replace_row = self._replace_target(pos) if alt else None
        self._set_drop(None)
        ev.setDropAction(Qt.IgnoreAction)       # nothing for Qt to move: the panel rebuilds the rows
        ev.accept()
        self.setState(QtWidgets.QAbstractItemView.NoState)
        self.viewport().update()
        if alt:
            # Alt+drop: on a material it replaces, on empty space it duplicates; it never reorders
            if replace_row is not None:
                self.replaceRequested.emit(self._drag_ids[0], self.item(replace_row).data(ID_ROLE))
            elif not self.indexAt(pos).isValid() and self._drag_ids:
                self.duplicateRequested.emit(list(self._drag_ids))
            return
        old = self.structure()
        new = rearrange(old, self._drag_ids, self._drag_folders, target[:3])
        if new != old:
            self.layoutChanged.emit(new)


class HotkeyFilter(QtCore.QObject):
    """Keys for the list. Houdini-style: the keys go where the mouse is, so the list takes the
    keyboard while the mouse is over it and gives it back to Houdini when the mouse leaves."""

    def __init__(self, view, run):
        QtCore.QObject.__init__(self, view)
        self.view = view
        self.run = run
        view.installEventFilter(self)

    def _mouse_over(self):
        try:
            return self.view.rect().contains(self.view.mapFromGlobal(QtGui.QCursor.pos()))
        except RuntimeError:
            return True

    def _release(self):
        focus = QtWidgets.QApplication.focusWidget()
        if focus is self.view:
            focus.clearFocus()

    def eventFilter(self, obj, ev):
        kind = ev.type()
        if kind in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
            if self.view.editing():
                return False
            if not self._mouse_over():
                self._release()             # focus stayed here, the mouse did not: Houdini's key
                return False
            action = match_hotkey(ev)
            if action is None:
                return False
            if kind == QtCore.QEvent.ShortcutOverride:
                ev.accept()                 # "this key is ours": Qt delivers it as a KeyPress
                return True
            if not ev.isAutoRepeat() or action in ("undo", "redo"):
                self.run(action)
            return True
        if kind == QtCore.QEvent.Enter:
            focus = QtWidgets.QApplication.focusWidget()
            active = QtWidgets.QApplication.activeWindow()
            if not isinstance(focus, QtWidgets.QLineEdit) and active is not None \
                    and not QtWidgets.QApplication.activePopupWidget() \
                    and not QtWidgets.QApplication.activeModalWidget():
                if active is not self.view.window():
                    # another Houdini window (the material editor) holds the keyboard: take it,
                    # or Backspace over the list would land there
                    self.view.window().activateWindow()
                self.view.setFocus(Qt.MouseFocusReason)
        elif kind == QtCore.QEvent.Leave:
            if not QtWidgets.QApplication.mouseButtons() and not self._mouse_over() \
                    and not self.view.editing():
                self._release()
        return False


class UnusedDialog(QtWidgets.QDialog):
    """Lists the unused materials with checkboxes; nothing is deleted without a click on Delete."""

    def __init__(self, names, parent=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.setWindowTitle("Delete Unused Materials")
        try:
            self.setStyleSheet(hou.qt.styleSheet())
        except Exception:
            pass
        layout = QtWidgets.QVBoxLayout(self)
        label = QtWidgets.QLabel(
            "%d material%s not assigned anywhere. Uncheck the ones to keep.\n"
            "Assignments written in a wrangle count only as a full /mat/... path."
            % (len(names), "" if len(names) == 1 else "s"))
        label.setWordWrap(True)
        layout.addWidget(label)
        self.list = QtWidgets.QListWidget()
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        for name in names:
            item = QtWidgets.QListWidgetItem(name)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self.list.addItem(item)
        layout.addWidget(self.list)
        buttons = QtWidgets.QDialogButtonBox()
        self.delete_button = buttons.addButton("Delete", QtWidgets.QDialogButtonBox.AcceptRole)
        buttons.addButton("Cancel", QtWidgets.QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(360, min(520, 150 + ROW_HEIGHT * len(names)))

    def checked_rows(self):
        return [i for i in range(self.list.count()) if self.list.item(i).checkState() == Qt.Checked]


class MaterialsPanel(QtWidgets.QWidget):
    # What the panel listens to on every material node. A rename, and AppearanceChanged: nothing
    # is sent when the order key (user data) is written, but its undo and redo send this one, and
    # that is how the list follows a Cmd+Z of "Sort by Name" made anywhere in Houdini.
    NODE_EVENTS = (hou.nodeEventType.NameChanged, hou.nodeEventType.AppearanceChanged)
    # How often "is this material used anywhere" is asked again, in ms: at least, at most. Between
    # the two the pause is 50 times what the last scan of the scene took.
    USAGE_INTERVAL = (2000, 60000)
    # The check runs by itself only while this is on. Set IK_MATERIALS_NO_POLL=1 in the
    # environment (or in the package file) to turn it off: the icons are then brought up to date
    # only by the panel's own actions.
    USAGE_POLL = os.environ.get("IK_MATERIALS_NO_POLL", "0") in ("", "0")

    def __init__(self, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self._nodes = {}            # row id (node session id) -> hou.Node
        self._watched = {}          # session id -> node carrying our NODE_EVENTS callback
        self._root = None           # the /mat node carrying our child callbacks
        self._busy = False          # we are filling the list: item changes are not user edits
        self._closed = False
        # the same callable objects must be handed to add... and remove...EventCallback
        self._cb_root, self._cb_node, self._cb_hip = self._on_root, self._on_node, self._on_hip

        self.list = MaterialList(self)
        self.list.paths_for = self._paths_for
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.list)
        self.setMinimumSize(60, ROW_HEIGHT * 2)

        self.hotkeys = HotkeyFilter(self.list, self.run_action)

        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(30)
        self.connect_signals()

        hou.hipFile.addEventCallback(self._cb_hip)
        self.rebuild()

    SIGNALS = (("itemDoubleClicked", "_double_clicked"), ("itemChanged", "_item_changed"),
               ("customContextMenuRequested", "_menu"), ("layoutChanged", "_layout_changed"),
               ("droppedOnPane", "_dropped_on_pane"), ("replaceRequested", "_replace"),
               ("duplicateRequested", "_duplicate"), ("folderToggled", "_folder_toggled"))

    def connect_signals(self):
        """Wire the list and the timers to the panel. Every slot looks its method up when it is
        called, and calling this again rewires everything: that is what lets a code update reach
        a panel that is already open (tests/dev_hot_reload.py)."""
        def late(name):
            return lambda *args: getattr(self, name)(*args)
        wires = [(getattr(self.list, signal), method) for signal, method in self.SIGNALS]
        wires.append((self._timer.timeout, "rebuild"))
        usage_timer = getattr(self, "_usage_timer", None)
        if usage_timer is not None:
            wires.append((usage_timer.timeout, "_refresh_usage"))
        for signal, method in wires:
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                pass                # nothing was connected
            signal.connect(late(method))

    def _late_init(self):
        """State that came after 0.4. Set up on first use rather than in __init__, so that a
        panel which was open when the code was updated gets it as well."""
        if getattr(self, "_usage_timer", None) is not None:
            return
        self._usage = {}            # row id -> is the material used anywhere (False: gray icon)
        self._usage_cost = 0.0      # how long the last scan of the scene took, ms
        self._usage_asked = False   # the panel itself asked for a check (see _usage_soon)
        self._usage_timer = QtCore.QTimer(self)
        self._usage_timer.setSingleShot(True)
        self._usage_timer.timeout.connect(lambda: self._refresh_usage())
        self.list.drag_finished = lambda: self._usage_soon()

    # ------------------------------------------------------------ scene -> list

    def _schedule(self):
        if self._closed:
            return
        try:
            self._timer.start()
        except RuntimeError:            # the widget is gone but Houdini still calls us
            self.shutdown()

    def _on_root(self, event_type, **kwargs):
        self._schedule()

    def _on_node(self, event_type, **kwargs):
        self._schedule()

    def _on_hip(self, event_type):
        if event_type in (hou.hipFileEventType.AfterLoad, hou.hipFileEventType.AfterClear,
                          hou.hipFileEventType.AfterMerge):
            self._schedule()

    # On /mat: materials made and deleted; AppearanceChanged comes with an undo or redo of the
    # folders (user data on /mat), as it does on a material for its order key.
    ROOT_EVENTS = (hou.nodeEventType.ChildCreated, hou.nodeEventType.ChildDeleted,
                   hou.nodeEventType.AppearanceChanged)

    def _watch_root(self):
        root = scene.root()
        if self._root is not None and scene.alive(self._root):
            if root is not None and self._root == root:
                return
            for events in (self.ROOT_EVENTS, self.ROOT_EVENTS[:2]):
                try:
                    self._root.removeEventCallback(events, self._cb_root)
                    break
                except hou.Error:
                    pass
        self._root = root
        if root is not None:
            root.addEventCallback(self.ROOT_EVENTS, self._cb_root)

    def _watch_nodes(self, nodes):
        for sid in [s for s, n in self._watched.items() if not scene.alive(n)]:
            del self._watched[sid]
        for node in nodes:
            sid = node.sessionId()
            if sid not in self._watched:
                node.addEventCallback(self.NODE_EVENTS, self._cb_node)
                self._watched[sid] = node

    def rewatch(self):
        """Take our callbacks off the material nodes and put them back on (after a code update
        that changed which events are listened to)."""
        for node in self._watched.values():
            if not scene.alive(node):
                continue
            for events in (self.NODE_EVENTS, (hou.nodeEventType.NameChanged,)):
                try:
                    node.removeEventCallback(events, self._cb_node)
                    break
                except hou.Error:
                    pass
        self._watched = {}
        self._watch_nodes(scene.materials())

    def rebuild(self):
        """Fill the list from the scene, keeping selection and scroll position."""
        if self._closed:
            return
        if self.list.editing() or scene_busy():
            self._timer.start(250)          # not now: a name is being typed, or a scene is loading
            return
        self._timer.stop()                  # this is the rebuild a change asked for
        self._late_init()
        self._watch_root()
        scene.add_listener(self._schedule)  # order and folders written anywhere (again after a code reload)
        entries = scene.layout()
        nodes = scene.listed(entries)
        selected = set(("m", i) for i in self.list.selected_ids()) | \
            set(("f", f) for f in self.list.selected_folders())
        current = self.list.currentItem()
        current = self._row_key(current) if current is not None else None
        scroll = self.list.verticalScrollBar().value()
        self._busy = True
        try:
            self.list.clear()
            self._nodes = {}
            for entry in entries:
                if entry[0] == "folder":
                    self._add_folder_row(entry[1], len(entry[2]), selected, current)
                    for node in entry[2]:
                        self._add_material_row(node, entry[1]["id"], selected, current,
                                               hidden=not entry[1]["open"])
                else:
                    self._add_material_row(entry[1], None, selected, current)
        finally:
            self._busy = False
        self.list.verticalScrollBar().setValue(scroll)
        self._watch_nodes(nodes)
        for sid in [s for s in self._usage if s not in self._nodes]:
            del self._usage[sid]
        self._usage_soon()

    ROW_FLAGS = Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsEditable | Qt.ItemIsDragEnabled

    @staticmethod
    def _row_key(item):
        return ("f", item.data(FOLDER_ROLE)) if MaterialList.is_folder(item) else ("m", item.data(ID_ROLE))

    def _keep(self, item, selected, current):
        key = self._row_key(item)
        if key == current:
            self.list.setCurrentItem(item, QtCore.QItemSelectionModel.NoUpdate)
        if key in selected and not self.list.isRowHidden(self.list.row(item)):
            item.setSelected(True)

    def _add_material_row(self, node, fid, selected, current, hidden=False):
        sid = node.sessionId()
        item = QtWidgets.QListWidgetItem(node.name())
        if sid not in self._usage:
            # a row we have not seen: the quick answer now, the full one with the next scan
            self._usage[sid] = bool(scene.parm_users(node))
        icon = node_icon(node, gray=not self._usage[sid])
        if icon is not None:
            item.setIcon(icon)
        item.setData(ID_ROLE, sid)
        item.setData(FOLDER_ROLE, fid)
        label = scene.label_color(node)
        if label is not None:
            item.setData(COLOR_ROLE, QtGui.QColor.fromRgbF(*label))
        item.setFlags(self.ROW_FLAGS)
        self.list.addItem(item)
        self._nodes[sid] = node
        if hidden:
            self.list.setRowHidden(self.list.count() - 1, True)
        self._keep(item, selected, current)

    def _add_folder_row(self, folder, count, selected, current):
        item = QtWidgets.QListWidgetItem(folder["name"])
        font = item.font()
        font.setBold(True)                  # a group's name reads as the heading of its materials
        item.setFont(font)
        item.setData(IS_FOLDER_ROLE, True)
        item.setData(FOLDER_ROLE, folder["id"])
        item.setData(COUNT_ROLE, count)
        self._set_folder_look(item, folder["open"])
        item.setFlags(self.ROW_FLAGS)
        self.list.addItem(item)
        self._keep(item, selected, current)

    @staticmethod
    def _set_folder_look(item, is_open):
        item.setData(OPEN_ROLE, bool(is_open))

    def _show_folders(self, fids, is_open):
        """Open or fold folders in the list (no rebuild) and remember it in the scene. A folded
        folder's materials are deselected: what is not seen is not acted on."""
        fids = set(fids)
        if not fids:
            return
        self._try(scene.set_folders_open, fids, is_open)
        self._timer.stop()                  # done right here, no rebuild needed
        was_busy, self._busy = self._busy, True
        try:
            for row in range(self.list.count()):
                item = self.list.item(row)
                if MaterialList.is_folder(item):
                    if item.data(FOLDER_ROLE) in fids:
                        self._set_folder_look(item, is_open)
                elif item.data(FOLDER_ROLE) in fids:
                    self.list.setRowHidden(row, not is_open)
                    if not is_open:
                        item.setSelected(False)
        finally:
            self._busy = was_busy
        self.list.viewport().update()

    # ------------------------------------------------------------ which materials are in use

    def _usage_can_run(self):
        """Is this a good moment to walk the scene? Not while the panel is hidden, a name is
        being typed, the left mouse button is down, the timeline plays or a scene is loading.

        Qt is not asked about the application or the mouse here. Inside Houdini
        QApplication.applicationState() does not become ApplicationActive when Houdini is in
        front, and a check that waited for it never ran (0.5.0 - 0.6.1: a material that was
        assigned after it was created kept its gray icon). Qt's mouse buttons go stale after a
        native drag, which is how most assignments are made; the system is asked instead."""
        if scene_busy():
            return False
        if not self.isVisible() or self.list.editing():
            return False
        if left_button_down():
            return False
        try:
            return not hou.playbar.isPlaying()
        except hou.Error:
            return True

    def _refresh_usage(self):
        """Ask the scene which materials nothing uses and gray their icons. Nothing tells us when
        an assignment is made somewhere in Houdini, so this is asked again every few seconds."""
        if self._closed:
            return
        try:
            # by itself only while USAGE_POLL is on; always when the panel has just asked for it
            if (self.USAGE_POLL or getattr(self, "_usage_asked", False)) and self._usage_can_run():
                self._usage_asked = False
                started = time.time()
                try:
                    # evaluate=False: this runs by itself, and must not make anything cook
                    unused = set(m.sessionId() for m in scene.unused(evaluate=False))
                except hou.Error:
                    unused = None
                self._usage_cost = (time.time() - started) * 1000.0
                if unused is not None:
                    self._show_usage(unused)
            if self.USAGE_POLL or getattr(self, "_usage_asked", False):
                low, high = self.USAGE_INTERVAL
                self._usage_timer.start(int(min(high, max(low, self._usage_cost * 50))))
        except RuntimeError:            # the widget is gone but the timer still fired
            self.shutdown()

    def _usage_soon(self):
        """Something has just changed: ask about usage shortly instead of at the next turn."""
        self._late_init()
        self._usage_asked = True
        delay = int(max(150, self._usage_cost * 10))
        if not self._usage_timer.isActive() or self._usage_timer.remainingTime() > delay:
            self._usage_timer.start(delay)

    def _show_usage(self, unused):
        """Bring the row icons in line with the set of unused row ids."""
        was_busy, self._busy = self._busy, True
        try:
            for row in range(self.list.count()):
                item = self.list.item(row)
                sid = item.data(ID_ROLE)
                if sid is None:
                    continue                # a folder row
                used = sid not in unused
                if self._usage.get(sid) != used:
                    self._usage[sid] = used
                    node = self._node(sid)
                    icon = node_icon(node, gray=not used) if node is not None else None
                    if icon is not None:
                        item.setIcon(icon)
        finally:
            self._busy = was_busy

    # ------------------------------------------------------------ helpers

    def _node(self, sid):
        node = self._nodes.get(sid)
        return node if node is not None and scene.alive(node) else None

    def _paths_for(self, ids):
        return [n.path() for n in (self._node(i) for i in ids) if n is not None]

    def selected_nodes(self):
        return [n for n in (self._node(i) for i in self.list.selected_ids()) if n is not None]

    def select_nodes(self, nodes):
        wanted = set(n.sessionId() for n in nodes)
        folded = set(self.list.item(i).data(FOLDER_ROLE) for i in range(self.list.count())
                     if self.list.item(i).data(ID_ROLE) in wanted and self.list.isRowHidden(i))
        self._show_folders(folded, True)            # a material picked out is shown
        self.list.clearSelection()
        first = None
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(ID_ROLE) in wanted:
                item.setSelected(True)
                first = first or item
        if first is not None:
            self.list.setCurrentItem(first, QtCore.QItemSelectionModel.NoUpdate)
            self.list.scrollToItem(first)

    def _try(self, fn, *args):
        """Run a scene operation; a Houdini error goes to the status bar instead of a traceback."""
        try:
            return fn(*args)
        except hou.Error as e:
            message = e.instanceMessage() or e.description() or str(e)
            status(message, error=True)
            return None

    # ------------------------------------------------------------ actions

    def run_action(self, action):
        getattr(self, "do_" + action)()

    def do_new(self, shader_type=None, name=None, folder=None):
        template = scene.TEMPLATES[0]
        node = self._try(scene.create, shader_type or template[1], name or template[2])
        self._made(node, folder)

    def do_new_from_template(self, name, folder=None):
        self._made(self._try(scene.create_from_template, name), folder)

    def _made(self, node, folder):
        """A new material: into the folder it was made from (else it is on top of the list)."""
        if node is None:
            return
        if folder is not None:
            self._try(scene.move_to_folder, [node], folder)
        self.rebuild()
        self.select_nodes([node])

    def do_save_template(self):
        nodes = self.selected_nodes()
        if len(nodes) != 1:
            return
        choice, text = hou.ui.readInput("Preset name", buttons=("Save", "Cancel"), default_choice=0,
                                        close_choice=1, title="Save as Material Preset",
                                        initial_contents=nodes[0].name())
        name = scene.template_name(text)
        if choice != 0 or not name:
            return
        if name in scene.user_templates() and hou.ui.displayMessage(
                'Preset "%s" exists. Replace it?' % name, buttons=("Replace", "Cancel"),
                default_choice=0, close_choice=1, title="Save as Material Preset") != 0:
            return
        try:
            scene.save_template(nodes[0], name)
        except (hou.Error, OSError) as e:
            status("preset not saved: %s" % e, error=True)
            return
        status('preset "%s" saved (New Material menu)' % name)

    def do_delete_template(self, name):
        if hou.ui.displayMessage('Delete preset "%s"?' % name, buttons=("Delete", "Cancel"),
                                 default_choice=1, close_choice=1, title="Delete Material Preset") != 0:
            return
        try:
            scene.delete_template(name)
        except OSError as e:
            status("preset not deleted: %s" % e, error=True)
            return
        status('preset "%s" deleted' % name)

    def do_apply(self):
        mats = self.selected_nodes()
        if len(mats) != 1:
            return
        message = self._try(scene.apply_to_selection, mats)
        if message:
            status(message)
        self._usage_soon()

    def do_set_color(self, rgb):
        nodes = self.selected_nodes()
        if nodes:
            self._try(scene.set_label_color, nodes, rgb)
            self.rebuild()

    def do_copy(self):
        count = self._try(scene.copy, self.selected_nodes())
        if count:
            status("%d material%s copied" % (count, "" if count == 1 else "s"))

    def do_paste(self):
        nodes = self._try(scene.paste)
        if nodes is None:
            return
        if not nodes:
            status("no Redshift materials on the clipboard")
            return
        self.rebuild()
        self.select_nodes(nodes)
        status("%d material%s pasted" % (len(nodes), "" if len(nodes) == 1 else "s"))

    def _take_keyboard(self):
        """Make our window the one that gets the keys (it may be the material editor's turn)."""
        if not self.window().isActiveWindow():
            self.window().activateWindow()
        self.list.setFocus(Qt.OtherFocusReason)

    def do_rename(self):
        items = self.list.selectedItems()
        if len(items) == 1:
            self._take_keyboard()
            self.list.editItem(items[0])

    def do_duplicate(self):
        self._duplicate(self.list.selected_ids())

    def _duplicate(self, ids):
        nodes = [n for n in (self._node(i) for i in ids) if n is not None]
        if nodes:
            copies = self._try(scene.duplicate, nodes)
            self.rebuild()
            if copies:
                self.select_nodes(copies)

    def do_delete(self):
        """The selected materials are deleted; a selected folder goes, its materials stay (on the
        top level where it was). One undo step."""
        nodes = self.selected_nodes()
        fids = self.list.selected_folders()
        if not nodes and not fids:
            return
        try:
            with hou.undos.group("ik_materials: Delete"):
                if fids:
                    scene.delete_folders(fids)
                if nodes:
                    scene.delete(nodes)
        except hou.Error as e:
            status(e.instanceMessage() or str(e), error=True)
        self.rebuild()

    def do_group(self):
        """Add to Group (Cmd+G): a new material group holding the selected materials, where the
        first of them was; nothing selected, an empty one. Named Material Group 01, 02...;
        Rename gives it a name of its own."""
        self._new_group(self.selected_nodes())

    def do_new_group(self):
        """New Group (on empty space): an empty group on top of the list, whatever is selected."""
        self._new_group([])

    def _new_group(self, nodes):
        fid = self._try(scene.new_folder, nodes)
        if fid is None:
            return
        self.rebuild()
        item = self.list.folder_item(fid)
        if item is not None:
            self.list.clearSelection()
            item.setSelected(True)
            self.list.setCurrentItem(item, QtCore.QItemSelectionModel.NoUpdate)
            self.list.scrollToItem(item)

    def do_move_to_folder(self, fid):
        """Into the folder (None: out of their folders)."""
        nodes = self.selected_nodes()
        if nodes:
            self._try(scene.move_to_folder, nodes, fid)
            self.rebuild()
            self.select_nodes(nodes)

    def do_open_folders(self, is_open):
        fids = [self.list.item(r).data(FOLDER_ROLE) for r in range(self.list.count())
                if MaterialList.is_folder(self.list.item(r))]
        self._show_folders(fids, is_open)

    def do_select_objects(self):
        mats = self.selected_nodes()
        if not mats:
            return
        nodes = self._try(scene.select_users, mats)
        if nodes is None:
            return
        if nodes:
            names = ", ".join(n.path() for n in nodes[:4]) + (" ..." if len(nodes) > 4 else "")
            status("selected %d node%s: %s" % (len(nodes), "" if len(nodes) == 1 else "s", names))
        else:
            status("not assigned anywhere")

    def do_go_to_node(self):
        nodes = self.selected_nodes()
        if nodes:
            self._try(editor.go_to, nodes)

    def do_sort_by_name(self):
        selected = self.selected_nodes()
        if self._try(scene.sort_by_name) is not None:
            self.rebuild()
            self.select_nodes(selected)

    def do_arrange(self):
        count = self._try(scene.arrange_grid)
        if count:
            status("%d material node%s arranged in a grid" % (count, "" if count == 1 else "s"))

    def do_delete_unused(self):
        mats = self._try(scene.unused)
        if mats is None:
            return
        if not mats:
            status("no unused materials")
            return
        dialog = UnusedDialog([m.name() for m in mats], hou.qt.mainWindow())
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        chosen = [mats[i] for i in dialog.checked_rows()]
        if chosen:
            self._try(scene.delete, chosen)
            self.rebuild()
            status("deleted %d unused material%s" % (len(chosen), "" if len(chosen) == 1 else "s"))

    def do_undo(self):
        hou.undos.performUndo()
        self._schedule()

    def do_redo(self):
        hou.undos.performRedo()
        self._schedule()

    def do_select_all(self):
        """Every row that shows: the materials of a folded folder stay out."""
        for row in range(self.list.count()):
            if not self.list.isRowHidden(row):
                self.list.item(row).setSelected(True)

    def do_deselect(self):
        self.list.clearSelection()

    # ------------------------------------------------------------ list events

    def _double_clicked(self, item):
        if MaterialList.is_folder(item):
            self._folder_toggled(item.data(FOLDER_ROLE))
            return
        node = self._node(item.data(ID_ROLE))
        if node is not None:
            shift = bool(QtWidgets.QApplication.keyboardModifiers() & Qt.ShiftModifier)
            if shift:
                # Shift+click extended the selection on the way here; this is about one material
                self.list.clearSelection()
                item.setSelected(True)
            self._try(editor.open_material, node, shift)

    def _item_changed(self, item):
        if self._busy:
            return
        if MaterialList.is_folder(item):
            name = self._try(scene.rename_folder, item.data(FOLDER_ROLE), item.text())
            self._busy = True
            try:
                item.setText(name if name is not None else item.text())
            finally:
                self._busy = False
            return
        node = self._node(item.data(ID_ROLE))
        if node is None:
            return
        name = self._try(scene.rename, node, item.text())
        self._busy = True
        try:
            item.setText(name if name is not None else node.name())
        finally:
            self._busy = False

    def _layout_changed(self, structure):
        """A drag inside the list: store the new structure (see rearrange)."""
        entries = []
        for entry in structure:
            if entry[0] == "folder":
                entries.append(["folder", entry[1], [n for n in (self._node(i) for i in entry[2]) if n is not None]])
            else:
                node = self._node(entry[1])
                if node is not None:
                    entries.append(["material", node])
        self._try(scene.set_layout, entries)
        self.rebuild()

    def _folder_toggled(self, fid):
        item = self.list.folder_item(fid)
        if item is not None:
            self._show_folders([fid], not item.data(OPEN_ROLE))

    def _replace(self, new_id, old_id):
        """Alt+drag of one material onto another: the dragged one takes over."""
        new, old = self._node(new_id), self._node(old_id)
        if new is None or old is None:
            return
        old_name = old.name()
        result = self._try(scene.replace, old, new)
        self.rebuild()
        self.select_nodes([new])
        if result is None:
            return
        changed = result["parms"] + result["snippets"]
        text = "%s replaced by %s in %d place%s" % (old_name, new.name(), changed, "" if changed == 1 else "s")
        if result["deleted"]:
            status(text + "; %s deleted" % old_name)
        else:
            status(text + "; %d parameter%s driven by an expression left alone, %s kept"
                   % (result["skipped"], "" if result["skipped"] == 1 else "s", old_name), error=True)

    def _dropped_on_pane(self, ids, tab):
        mats = [n for n in (self._node(i) for i in ids) if n is not None]
        if mats:
            if tab.type() == hou.paneTabType.SceneViewer:
                message = self._try(scene.drop_on_viewer, tab, mats)
            else:
                message = self._try(scene.drop_on_network, tab, mats)
            if message:
                status(message)
            self._usage_soon()

    def _menu(self, pos):
        item = self.list.itemAt(pos)
        self._take_keyboard()
        if item is not None and not item.isSelected():
            self.list.clearSelection()
            item.setSelected(True)
            self.list.setCurrentItem(item, QtCore.QItemSelectionModel.NoUpdate)
        self.build_menu(item).exec(self.list.viewport().mapToGlobal(pos))

    def build_menu(self, item):
        """The right-click menu: for the row `item`, or for empty space (None).

        On a material, top down: what the material is for (assign it, find where it is used, its
        node); editing it (and its folder); making new ones and keeping the list in order; Delete
        apart at the bottom, out of the way of a hurried click. On a group (a "folder" in this
        code): rename it, make a material in it, open and fold, delete it (its materials stay). On
        empty space making a new material or group comes first: it is the only way to make one.
        Keys are shown next to the items they also work as (shown only: the panel's own key
        handling stays as it is)."""
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(menu_style())        # the submenus are its children: they get it too

        def submenu(parent, title):
            # with a parent of its own: a menu made by addMenu(title) dies with its Python name
            child = QtWidgets.QMenu(title, parent)
            parent.addMenu(child)
            return child

        def add(parent, text, slot, key=None, enabled=True):
            if key is not None:
                text += "\t" + QtGui.QKeySequence(key).toString(QtGui.QKeySequence.NativeText)
            action = parent.addAction(text, slot)
            action.setEnabled(enabled)
            return action

        templates = scene.user_templates()          # the user's material presets
        boxes = [(self.list.item(r).data(FOLDER_ROLE), self.list.item(r).text())
                 for r in range(self.list.count()) if MaterialList.is_folder(self.list.item(r))]
        delete_key = Qt.Key_Backspace if MAC else Qt.Key_Delete

        def new_materials(parent, folder=None, flat=False):
            for label, shader_type, name in scene.TEMPLATES:
                add(parent, ("New " + label) if flat else label,
                    lambda t=shader_type, n=name: self.do_new(t, n, folder))
            if flat:
                parent = submenu(parent, "New from Preset")
                if not templates:
                    parent.setEnabled(False)        # shown all the same: says that presets exist
                    return
            elif templates:
                parent.addSeparator()
            for name in templates:
                parent.addAction(name, lambda n=name: self.do_new_from_template(n, folder))
            if templates:
                parent.addSeparator()
                remove = submenu(parent, "Delete Preset")
                for name in templates:
                    remove.addAction(name, lambda n=name: self.do_delete_template(n))

        def open_fold(parent):
            if boxes:
                add(parent, "Expand All Groups", lambda: self.do_open_folders(True))
                add(parent, "Collapse All Groups", lambda: self.do_open_folders(False))

        if MaterialList.is_folder(item):
            fid = item.data(FOLDER_ROLE)
            single = len(self.list.selectedItems()) == 1
            add(menu, "Rename", self.do_rename, Qt.Key_F2, enabled=single)
            new_materials(submenu(menu, "New Material"), fid)          # made in this folder
            menu.addSeparator()
            open_fold(menu)
            menu.addSeparator()
            add(menu, "Delete Group" if not self.list.selected_ids() else "Delete", self.do_delete, delete_key)
        elif item is not None:
            selected = self.list.selectedItems()
            single = len(selected) == 1
            add(menu, "Apply to Selection", self.do_apply, enabled=single)
            add(menu, "Select Objects", self.do_select_objects)
            add(menu, "Go to Material Node", self.do_go_to_node)
            menu.addSeparator()
            add(menu, "Rename", self.do_rename, Qt.Key_F2, enabled=single)
            add(menu, "Duplicate", self.do_duplicate, "Ctrl+D")
            add(menu, "Copy", self.do_copy, QtGui.QKeySequence.Copy)
            colors = submenu(menu, "Color")
            for label, rgb in scene.LABEL_COLORS:
                colors.addAction(swatch(rgb), label, lambda c=rgb: self.do_set_color(c))
            colors.addSeparator()
            colors.addAction("None", lambda: self.do_set_color(None))
            add(menu, "Add to Group", self.do_group, "Ctrl+G")      # in and out of groups: by dragging
            add(menu, "Save as Material Preset...", self.do_save_template, enabled=single)
            menu.addSeparator()
            new_materials(submenu(menu, "New Material"))
            add(menu, "Paste", self.do_paste, QtGui.QKeySequence.Paste)
            organize = submenu(menu, "Organize")
            add(organize, "Sort by Name", self.do_sort_by_name)
            add(organize, "Arrange Nodes in Grid", self.do_arrange)
            if boxes:
                organize.addSeparator()
                open_fold(organize)
            organize.addSeparator()
            add(organize, "Delete Unused...", self.do_delete_unused)
            menu.addSeparator()
            add(menu, "Delete", self.do_delete, delete_key)
        else:
            new_materials(menu, flat=True)
            add(menu, "New Group", self.do_new_group)
            menu.addSeparator()
            add(menu, "Paste", self.do_paste, QtGui.QKeySequence.Paste)
            menu.addSeparator()
            add(menu, "Sort by Name", self.do_sort_by_name)
            add(menu, "Arrange Nodes in Grid", self.do_arrange)
            add(menu, "Delete Unused...", self.do_delete_unused)
            if boxes:
                menu.addSeparator()
                open_fold(menu)
        menu.addSeparator()
        from . import __version__               # which code this very panel is running
        menu.addAction("ik_materials %s" % __version__).setEnabled(False)
        return menu

    # ------------------------------------------------------------ life cycle

    def shutdown(self):
        """Take our callbacks off the scene (the panel is being closed)."""
        if self._closed:
            return
        self._closed = True
        scene.remove_listener(self._schedule)
        try:
            self._timer.stop()
            if getattr(self, "_usage_timer", None) is not None:
                self._usage_timer.stop()
        except RuntimeError:
            pass
        try:
            hou.hipFile.removeEventCallback(self._cb_hip)
        except hou.Error:
            pass
        if self._root is not None and scene.alive(self._root):
            try:
                self._root.removeEventCallback(
                    (hou.nodeEventType.ChildCreated, hou.nodeEventType.ChildDeleted), self._cb_root)
            except hou.Error:
                pass
        for node in self._watched.values():
            if scene.alive(node):
                try:
                    node.removeEventCallback(self.NODE_EVENTS, self._cb_node)
                except hou.Error:
                    pass
        self._watched = {}
        self._root = None
