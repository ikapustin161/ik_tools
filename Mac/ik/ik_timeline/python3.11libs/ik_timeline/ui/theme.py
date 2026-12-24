"""Colours and metrics measured from Cinema 4D 2026 Timeline screenshots (Retina 2x -> logical px)."""

from ..qt import QtGui

# --- metrics (logical px) -----------------------------------------------------------------
ROW_H = 18
RULER_NUM_H = 16          # frame numbers row
RULER_TICK_H = 16         # frame ticks row (+ key selection range)
RULER_BAR_H = 16          # preview range bar
RULER_H = RULER_NUM_H + 1 + RULER_TICK_H + 1 + RULER_BAR_H + 1
TREE_W = 190
TOOLBAR_H = 32
STATUS_H = 22
KEY_W = 3                 # dope sheet key width
KEY_SQ = 6                # f-curve key square
HANDLE_END = 7            # f-curve handle marker size
HIT = 5                   # hit tolerance

# --- colours ------------------------------------------------------------------------------
BG = "#2b2b2b"
BG_ALT = "#262626"
BG_OUT = "#262626"         # outside the scene frame range
ROW_BG = "#262626"
ROW_SEP = "#202020"
TEXT = "#cccccc"
TEXT_DIM = "#8a8a8a"
TEXT_SEL = "#f2a955"      # selected track labels
TEXT_SEL_DIM = "#aa7336"  # selected node / folder labels
TREE_LINE = "#5c5c5c"
SUMMARY_LINE = "#a6a6a6"

RULER_BG = "#3d3d3d"
RULER_BG_OUT = "#262626"
RULER_SEP = "#242424"
RULER_TOP = "#1e1e1e"
RULER_TEXT = "#d2d2d2"
PREVIEW_FILL = "#846846"
PREVIEW_EDGE = "#79552a"
PREVIEW_HANDLE = "#c18844"
SELRANGE_FILL = "#6a6a6a"
SELRANGE_EDGE = "#b8b8b8"

SUMMARY_BAR = "#4f4f4f"
KEY_SEL = "#f2a954"
KEY_UNSEL = "#d6d6d6"
KEY_BORDER = "#1e1e1e"
PLAYHEAD = "#6c71ae"
PLAYHEAD_LABEL_BG = "#4f5169"
PLAYHEAD_TEXT = "#aab0ff"

GRID = "#242424"
GRID_FINE = "#282828"
ZERO_LINE = "#141414"
VALUE_LABEL = "#a2a2a3"
HANDLE = "#ffffff"
SNAP = "#f2a954"           # snap line while dragging keys
GHOST = "#121212"          # loops / extrapolation beyond the keys (C4D draws them as dark "ghost" curves)
BOX_FILL = (255, 255, 255, 22)
BOX_EDGE = (255, 255, 255, 140)

TOOL_GROUP_BG = "#353535"
TOOL_CHECKED = "#555995"
TOOL_HOVER = "#474747"
ICON = "#d8d8d8"


def c(hexstr, alpha=None):
    col = QtGui.QColor(hexstr) if isinstance(hexstr, str) else QtGui.QColor(*hexstr)
    if alpha is not None:
        col.setAlpha(alpha)
    return col


def mix(a, b, t):
    """a*(1-t) + b*t as QColor."""
    ca, cb = c(a), c(b)
    return QtGui.QColor(int(ca.red() + (cb.red() - ca.red()) * t), int(ca.green() + (cb.green() - ca.green()) * t),
                        int(ca.blue() + (cb.blue() - ca.blue()) * t))


def bar_color(curve_color):
    """Dope sheet bar tint of a channel colour (C4D: red bar #4c3332 for curve #d4524b)."""
    return mix(BG, curve_color, 0.17)


def font(px=13, bold=False):
    f = QtGui.QFont()
    f.setPixelSize(px)
    f.setBold(bold)
    return f


STYLE = """
QWidget#IKTimeline { background: %(bg)s; color: %(text)s; }
QMenuBar { background: %(bg)s; color: %(text)s; border: none; padding: 1px 2px; }
QMenuBar::item { background: transparent; padding: 3px 9px; }
QMenuBar::item:selected { background: #3f3f3f; }
QMenu { background: #2f2f2f; color: %(text)s; border: 1px solid #1c1c1c; padding: 3px 0; }
QMenu::item { padding: 4px 22px 4px 22px; }
QMenu::item:selected { background: %(checked)s; }
QMenu::item:disabled { color: #666; }
QMenu::separator { height: 1px; background: #444; margin: 3px 8px; }
QToolTip { background: #202020; color: #ddd; border: 1px solid #111; }
QLineEdit { background: #1f1f1f; color: #ddd; border: 1px solid #151515; border-radius: 2px; padding: 0 4px;
            selection-background-color: %(checked)s; }
QLineEdit:disabled { color: #555; background: #262626; }
QScrollBar:vertical { background: %(bg)s; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #4a4a4a; min-height: 20px; border-radius: 4px; margin: 1px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QSplitter::handle { background: #1c1c1c; }
""" % {"bg": BG, "text": TEXT, "checked": TOOL_CHECKED}
