"""Look of the IK Signal window, the same as IK Localizer / IK Materials: Houdini theme colors,
flat Houdini-style menus with the orange highlight, dot statuses, one font size."""
import hou

from .qt import QtCore, QtGui, QtWidgets, Qt

LEVEL_RGB = {
    "green": (104, 186, 96),
    "yellow": (226, 178, 58),
    "red": (226, 84, 72),
    "grey": (128, 128, 128),
}
STATUS_LEVEL = {"active": "green", "off": "grey", "baked": "yellow", "broken": "red"}
COMPONENT_RGB = ((226, 96, 84), (110, 190, 100), (96, 150, 235), (190, 190, 190))
SINGLE_RGB = (232, 160, 60)

_icons = {}


def theme_color(name, fallback, over=None, amount=0.0):
    """A color of Houdini's UI theme as #rrggbb (optionally mixed towards theme color `over`)."""
    try:
        rgb = hou.ui.colorFromName(name).rgb()
        if over is not None:
            other = hou.ui.colorFromName(over).rgb()
            rgb = [a + (b - a) * amount for a, b in zip(rgb, other)]
        return "#%02x%02x%02x" % tuple(int(round(max(0.0, min(1.0, v)) * 255)) for v in rgb)
    except Exception:
        return fallback


def menu_style():
    """Menus painted like Houdini's own right-click menus (from ik_materials)."""
    return """
QMenu { background-color: %(bg)s; border: 1px solid %(shadow)s; padding: 4px 0px; }
QMenu::item { background-color: transparent; border: none; color: %(text)s; padding: 4px 30px 5px 14px; }
QMenu::item:selected:!disabled { background-color: %(selected)s; color: %(selected_text)s; }
QMenu::item:disabled { color: %(disabled)s; }
QMenu::separator { background-color: %(line)s; height: 1px; margin: 5px 0px; }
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


def font_css():
    """One font size everywhere, relative to the application font (follows Houdini's UI scale)."""
    f = QtWidgets.QApplication.font()
    if f.pointSizeF() > 0:
        return "font-size: %.1fpt;" % f.pointSizeF()
    return "font-size: %dpx;" % max(9, f.pixelSize())


def panel_style():
    line = theme_color("PaneBorderColor", "#2a2a2a")
    muted = theme_color("TextColorDisabled", "#8a8a8a")
    return """
QLabel#muted { color: %(muted)s; %(font)s }
QLabel#counts { %(font)s }
QTreeWidget { border: none; outline: none; %(font)s }
QTreeWidget::item { padding: 3px 4px; border: none; border-bottom: 1px solid %(line)s; }
QPushButton { padding: 3px 10px; }
""" % {"line": line, "muted": muted, "font": font_css()}


def accent():
    return QtGui.QColor(theme_color("MenuSelectedBG", "#b36600"))


def dot_icon(level, size=10):
    """A filled circle in the status color, drawn at 2x for Retina screens."""
    key = (level, size)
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
