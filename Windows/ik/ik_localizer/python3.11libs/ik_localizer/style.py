"""Look of IK Localizer, taken from ik_materials: Houdini theme colors, flat
Houdini-style menus with the orange highlight, node type icons, compact rows."""
import hou

from .qt import QtCore, QtGui, QtWidgets, Qt

ROW_PAD = 4              # a file row: font height + this (22 px at the default font)
GROUP_PAD = 6            # a group band: font height + this
GROUP_GAP = 6            # air above a group band
ICON_SIZE = 14
COMPACT = 1.0            # tables, counts and status line: one size everywhere (Houdini's UI font)

LEVEL_RGB = {
    "green": (104, 186, 96),
    "yellow": (226, 178, 58),
    "red": (226, 84, 72),
    "grey": (128, 128, 128),
}

_icons = {}


def theme_color(name, fallback, over=None, amount=0.0):
    """A color of Houdini's UI theme as #rrggbb (mixed `amount` of the way towards theme color
    `over`, if given). Same as ik_materials."""
    try:
        rgb = hou.ui.colorFromName(name).rgb()
        if over is not None:
            other = hou.ui.colorFromName(over).rgb()
            rgb = [a + (b - a) * amount for a, b in zip(rgb, other)]
        return "#%02x%02x%02x" % tuple(int(round(max(0.0, min(1.0, v)) * 255)) for v in rgb)
    except Exception:
        return fallback


def menu_style():
    """Menus painted like Houdini's own right-click menus (copied from ik_materials)."""
    return """
QMenu { background-color: %(bg)s; border: 1px solid %(shadow)s; padding: 4px 0px; }
QMenu::item { background-color: transparent; border: none; color: %(text)s; padding: 4px 30px 5px 14px; }
QMenu::item:selected:!disabled { background-color: %(selected)s; color: %(selected_text)s; }
QMenu::item:disabled { color: %(disabled)s; }
QMenu::separator { background-color: %(line)s; height: 1px; margin: 5px 0px; }
QMenu::indicator { width: 12px; height: 12px; left: 2px; }
""" % {"bg": theme_color("MenuBG", "#3a3a3a"), "shadow": theme_color("MenuShadow", "#262626"),
       "text": theme_color("MenuText", "#cccccc"), "selected": theme_color("MenuSelectedBG", "#b36600"),
       "selected_text": theme_color("MenuTextSelected", "#ffffff"),
       "disabled": theme_color("MenuTextDisabled", "#a1a1a1"),
       "line": theme_color("MenuBG", "#5a5a5a", "MenuHighlight", 0.35)}


def houdini_style_sheet():
    try:
        return hou.qt.styleSheet()
    except Exception:
        return ""


def compact_font_css():
    """One font size for every table and count line, main window and dialogs alike
    (set explicitly: Houdini's style sheet may size dialogs differently). Relative
    to the application font, so it follows Houdini's UI scale."""
    f = QtWidgets.QApplication.font()
    if f.pointSizeF() > 0:
        return "font-size: %.1fpt;" % (f.pointSizeF() * COMPACT)
    return "font-size: %dpx;" % max(9, int(round(f.pixelSize() * COMPACT)))


def tree_style():
    return """
QTreeView { border: none; outline: none; %(font)s }
QTreeView::item { padding: 0px 4px; border: none; }
QHeaderView::section { padding: 2px 6px; %(font)s }
""" % {"font": compact_font_css()}


def panel_style():
    """The window's own bits on top of Houdini's style sheet: a flat top bar,
    muted secondary text, the selected tab underlined in the menu orange."""
    muted = theme_color("TextColorDisabled", "#8a8a8a")
    accent = theme_color("MenuSelectedBG", "#b36600")
    return """
QLabel#muted { color: %(muted)s; %(font)s }
QLabel#warn { color: rgb(226, 178, 58); %(font)s }
QLabel#counts { %(font)s }
QTabBar::tab:selected { border-bottom: 2px solid %(accent)s; }
QLineEdit#filter { padding: 1px 6px; min-width: 160px; }
""" % {"muted": muted, "accent": accent, "font": compact_font_css()}


def dot_icon(level, size=10):
    """A filled circle in the status color, made at 2x for Retina screens."""
    key = ("dot", level, size)
    if key in _icons:
        return _icons[key]
    scale = 2
    pixmap = QtGui.QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QtGui.QColor(*LEVEL_RGB.get(level, LEVEL_RGB["grey"])))
    m = 1.5 * scale
    painter.drawEllipse(QtCore.QRectF(m, m, size * scale - 2 * m, size * scale - 2 * m))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    icon = QtGui.QIcon(pixmap)
    _icons[key] = icon
    return icon


def draw_check(painter, rect, state, palette):
    """A checkbox that reads on any theme: a light frame, a tick when checked,
    a small square when part of a group is checked (state: 0 / 1 / 2)."""
    text = QtGui.QColor(palette.color(QtGui.QPalette.Text))
    size = min(rect.width(), rect.height(), 13)
    box = QtCore.QRectF(rect.center().x() - size / 2.0 + 0.5, rect.center().y() - size / 2.0 + 0.5,
                        size - 1, size - 1)
    painter.save()
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    frame = QtGui.QColor(text)
    frame.setAlpha(190)
    painter.setPen(QtGui.QPen(frame, 1.2))
    painter.setBrush(QtGui.QColor(255, 255, 255, 22))     # a shade above the list: the box reads
    painter.drawRoundedRect(box, 2.5, 2.5)
    if state == 2:
        pen = QtGui.QPen(text, 1.8)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        x, y, w, h = box.x(), box.y(), box.width(), box.height()
        path = QtGui.QPainterPath(QtCore.QPointF(x + w * 0.22, y + h * 0.52))
        path.lineTo(QtCore.QPointF(x + w * 0.42, y + h * 0.72))
        path.lineTo(QtCore.QPointF(x + w * 0.78, y + h * 0.28))
        painter.drawPath(path)
    elif state == 1:
        painter.setPen(Qt.NoPen)
        painter.setBrush(text)
        painter.drawRoundedRect(box.adjusted(3.5, 3.5, -3.5, -3.5), 1, 1)
    painter.restore()


def level_color(level):
    return QtGui.QColor(*LEVEL_RGB.get(level, LEVEL_RGB["grey"]))


def node_icon(node_or_type_icon):
    """The node type's own icon (as in ik_materials), cached by icon name."""
    try:
        name = node_or_type_icon if isinstance(node_or_type_icon, str) else \
            node_or_type_icon.type().icon()
    except Exception:
        return None
    if name not in _icons:
        try:
            _icons[name] = hou.qt.Icon(name, ICON_SIZE * 2, ICON_SIZE * 2)
        except Exception:
            _icons[name] = None
    return _icons[name]


def status(text, error=False):
    try:
        hou.ui.setStatusMessage("ik_localizer: " + text,
                                hou.severityType.Error if error else hou.severityType.Message)
    except Exception:
        pass


class GroupDelegate(QtWidgets.QStyledItemDelegate):
    """Draws the tables: file rows with thin separators between rows and
    columns, and group rows as a band of their own (arrow, bold name, counts)
    with some air above it, as ik_materials draws its material groups."""

    GROUP_ROLE = Qt.UserRole + 10      # True on a group row
    SUMMARY_ROLE = Qt.UserRole + 11    # [(text, level)] drawn after the name
    PARM_ROLE = Qt.UserRole + 12       # Node column: parm name drawn grey after the node
    INDENT_ROLE = Qt.UserRole + 13     # Node column: shift right (a parm row under a file row)
    ARROW = 14
    CHECK = 13

    @classmethod
    def check_rect(cls, rect, first):
        """Where a group row draws its checkbox (the dialogs hit-test the same rect)."""
        band = rect.adjusted(0, 0 if first else GROUP_GAP, 0, 0)
        x = band.left() + 6 + cls.ARROW + 6
        return QtCore.QRect(x, band.center().y() - cls.CHECK // 2, cls.CHECK, cls.CHECK)

    # ---- sizes

    def sizeHint(self, option, index):
        size = QtWidgets.QStyledItemDelegate.sizeHint(self, option, index)
        h = option.fontMetrics.height()
        if index.data(self.GROUP_ROLE):
            first = index.row() == 0 and not index.parent().isValid()
            return QtCore.QSize(size.width(), h + GROUP_PAD + (0 if first else GROUP_GAP))
        return QtCore.QSize(size.width(), h + ROW_PAD)

    # ---- colors

    @staticmethod
    def _ink(option, alpha):
        c = QtGui.QColor(option.palette.color(QtGui.QPalette.Text))
        c.setAlpha(alpha)
        return c

    # ---- painting

    def paint(self, painter, option, index):
        if index.data(self.GROUP_ROLE):
            self._paint_group(painter, option, index)
            return
        if index.column() == 1 and index.data(self.PARM_ROLE):
            self._paint_node(painter, option, index)
        else:
            QtWidgets.QStyledItemDelegate.paint(self, painter, option, index)
        if index.column() == 0 and index.flags() & Qt.ItemIsUserCheckable:
            self._paint_check(painter, option, index)
        self._paint_grid(painter, option, index)

    def _paint_check(self, painter, option, index):
        """Our own box over the one the style drew (it vanishes on some themes)."""
        opt = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        wstyle = widget.style() if widget is not None else QtWidgets.QApplication.style()
        box = wstyle.subElementRect(QtWidgets.QStyle.SE_ItemViewItemCheckIndicator, opt, widget)
        painter.fillRect(box.adjusted(-1, -1, 1, 1), opt.palette.color(QtGui.QPalette.Base))
        value = index.data(Qt.CheckStateRole)
        neutral = widget.palette() if widget is not None else opt.palette
        draw_check(painter, box, int(getattr(value, "value", value) or 0), neutral)

    def _paint_grid(self, painter, option, index):
        r = option.rect
        painter.save()
        painter.setPen(QtGui.QPen(self._ink(option, 22), 1))
        painter.drawLine(r.left(), r.bottom(), r.right(), r.bottom())
        last = index.model().columnCount(index.parent()) - 1
        if index.column() < last:
            painter.setPen(QtGui.QPen(self._ink(option, 14), 1))
            painter.drawLine(r.right(), r.top() + 3, r.right(), r.bottom() - 3)
        painter.restore()

    def _paint_group(self, painter, option, index):
        opt = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        first = index.row() == 0 and not index.parent().isValid()
        band = option.rect.adjusted(0, 0 if first else GROUP_GAP, 0, 0)
        selected = bool(option.state & QtWidgets.QStyle.State_Selected)

        painter.save()
        # the band: a shade lighter than the list, a light line on top, a dark one under it
        painter.fillRect(band, opt.palette.color(QtGui.QPalette.Highlight) if selected
                         else self._ink(option, 16))
        painter.setPen(QtGui.QPen(self._ink(option, 40), 1))
        painter.drawLine(band.left(), band.top(), band.right(), band.top())
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 90), 1))
        painter.drawLine(band.left(), band.bottom(), band.right(), band.bottom())

        text_color = opt.palette.color(QtGui.QPalette.HighlightedText if selected
                                       else QtGui.QPalette.Text)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        arrow = QtGui.QColor(text_color)
        arrow.setAlpha(190)
        painter.setPen(Qt.NoPen)
        painter.setBrush(arrow)
        cx, cy = band.left() + 6 + self.ARROW / 2.0, band.center().y() + 0.5
        expanded = widget.isExpanded(index) if hasattr(widget, "isExpanded") else True
        if expanded:
            points = [(cx - 4, cy - 2), (cx + 4, cy - 2), (cx, cy + 3)]
        else:
            points = [(cx - 2, cy - 4), (cx + 3, cy), (cx - 2, cy + 4)]
        painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in points]))

        left = self.ARROW + 12
        check = index.data(Qt.CheckStateRole)
        if check is not None and index.flags() & Qt.ItemIsUserCheckable:
            box = self.check_rect(option.rect, first)
            draw_check(painter, box, int(getattr(check, "value", check) or 0),
                       widget.palette() if widget is not None else opt.palette)
            left = box.right() + 8 - band.left()

        name = index.data(Qt.DisplayRole) or ""
        font = QtGui.QFont(opt.font)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(text_color)
        name_rect = band.adjusted(left, 0, 0, 0)
        painter.drawText(name_rect, Qt.AlignVCenter | Qt.AlignLeft, name)
        x = name_rect.left() + QtGui.QFontMetrics(font).horizontalAdvance(name) + 12

        painter.setFont(opt.font)
        fm = QtGui.QFontMetrics(opt.font)
        for text, level in index.data(self.SUMMARY_ROLE) or []:
            if level and not selected:
                c = level_color(level)
            else:
                c = QtGui.QColor(text_color)
                c.setAlpha(140)
            painter.setPen(c)
            w = fm.horizontalAdvance(text)
            painter.drawText(QtCore.QRect(x, band.top(), w + 2, band.height()),
                             Qt.AlignVCenter | Qt.AlignLeft, text)
            x += w + 14
        painter.restore()

    def _paint_node(self, painter, option, index):
        """'/obj/geo1/file1' and then the parm name, grey."""
        opt = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget is not None else QtWidgets.QApplication.style()
        text_rect = style.subElementRect(QtWidgets.QStyle.SE_ItemViewItemText, opt, widget)
        text_rect.adjust(int(index.data(self.INDENT_ROLE) or 0), 0, 0, 0)
        node_text, parm = opt.text, index.data(self.PARM_ROLE)
        opt.text = ""
        style.drawControl(QtWidgets.QStyle.CE_ItemViewItem, opt, painter, widget)
        fm = opt.fontMetrics
        parm_w = fm.horizontalAdvance(parm)
        avail = max(text_rect.width() - parm_w - 10, 30)
        shown = fm.elidedText(node_text, Qt.ElideMiddle, avail)
        selected = bool(option.state & QtWidgets.QStyle.State_Selected)
        color = QtGui.QColor(opt.palette.color(QtGui.QPalette.HighlightedText if selected
                                               else QtGui.QPalette.Text))
        fg = index.data(Qt.ForegroundRole)
        if fg is not None and not selected:
            color = fg.color()
        painter.save()
        painter.setPen(color)
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, shown)
        muted = QtGui.QColor(color)
        muted.setAlpha(110)
        painter.setPen(muted)
        x = text_rect.left() + fm.horizontalAdvance(shown) + 8
        painter.drawText(QtCore.QRect(x, text_rect.top(), text_rect.right() - x, text_rect.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, parm)
        painter.restore()
