"""Procedural line icons (own drawings in the spirit of the C4D Timeline toolbar)."""

from ..qt import QtCore, QtGui, Qt
from . import theme

_CACHE = {}


def _pen(p, w=1.4, color=None):
    pen = QtGui.QPen(theme.c(color or theme.ICON))
    pen.setWidthF(w)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)


def _dot(p, x, y, r=1.7, color=None):
    p.setPen(Qt.NoPen)
    p.setBrush(theme.c(color or theme.ICON))
    p.drawEllipse(QtCore.QPointF(x, y), r, r)
    p.setBrush(Qt.NoBrush)


def _path(*pts):
    path = QtGui.QPainterPath(QtCore.QPointF(*pts[0]))
    for pt in pts[1:]:
        if len(pt) == 2:
            path.lineTo(*pt)
        else:
            path.cubicTo(*pt)
    return path


def _draw(name, p):
    s = 20.0  # drawing box 20x20
    if name == "dope":
        _pen(p)
        p.drawRoundedRect(QtCore.QRectF(2.5, 2.5, 15, 15), 2, 2)
        diamond = QtGui.QPolygonF([QtCore.QPointF(10, 6), QtCore.QPointF(14, 10), QtCore.QPointF(10, 14),
                                   QtCore.QPointF(6, 10)])
        p.drawPolygon(diamond)
    elif name == "fcurve":
        _pen(p)
        p.drawRoundedRect(QtCore.QRectF(2.5, 2.5, 15, 15), 2, 2)
        p.drawPath(_path((5, 13), (6.5, 13, 7, 6, 9, 7), (11, 8, 11, 13, 12.5, 12), (13.5, 11, 14, 7, 15, 7)))
    elif name == "auto":
        f = theme.font(17, True)
        p.setFont(f)
        p.setPen(theme.c(theme.ICON))
        p.drawText(QtCore.QRectF(0, 0, s, s), Qt.AlignCenter, "A")
    elif name == "snap":
        _pen(p, 1.6)
        # U-shaped magnet, poles at the bottom
        p.drawPath(_path((5.5, 13), (5.5, 7.5), (5.5, 4.5, 8, 3.5, 10, 3.5), (12, 3.5, 14.5, 4.5, 14.5, 7.5),
                         (14.5, 13)))
        p.drawPath(_path((8.5, 13), (8.5, 8), (8.5, 6.5, 11.5, 6.5, 11.5, 8), (11.5, 13)))
        _pen(p, 2.6)
        p.drawLine(QtCore.QPointF(7, 16), QtCore.QPointF(7, 16.2))
        p.drawLine(QtCore.QPointF(13, 16), QtCore.QPointF(13, 16.2))
    elif name == "frame_all":
        _pen(p)
        for x, y, dx, dy in ((3, 3, 1, 1), (17, 3, -1, 1), (3, 17, 1, -1), (17, 17, -1, -1)):
            p.drawLine(QtCore.QPointF(x, y), QtCore.QPointF(x + 4 * dx, y))
            p.drawLine(QtCore.QPointF(x, y), QtCore.QPointF(x, y + 4 * dy))
        p.drawRect(QtCore.QRectF(6.5, 6.5, 7, 7))
    elif name == "frame_sel":
        _pen(p)
        for x, y, dx, dy in ((3, 3, 1, 1), (17, 3, -1, 1), (3, 17, 1, -1), (17, 17, -1, -1)):
            p.drawLine(QtCore.QPointF(x, y), QtCore.QPointF(x + 4 * dx, y))
            p.drawLine(QtCore.QPointF(x, y), QtCore.QPointF(x, y + 4 * dy))
        _dot(p, 8, 11, 1.8, theme.KEY_SEL)
        _dot(p, 12, 9, 1.8, theme.KEY_SEL)
    elif name == "linear":
        _pen(p, 1.6)
        p.drawLine(QtCore.QPointF(4, 16), QtCore.QPointF(16, 4))
    elif name == "step":
        _pen(p, 1.6)
        p.drawPath(_path((3, 15), (15, 15), (15, 4)))
    elif name == "spline":
        _pen(p, 1.6)
        p.drawPath(_path((3, 16), (11, 16, 16, 11, 16, 3)))
    elif name == "soft":
        _pen(p, 1.5)
        p.drawPath(_path((3, 8), (6, 8, 7, 13, 10, 13), (13, 13, 14, 8, 17, 8)))
        _dot(p, 3, 8)
        _dot(p, 17, 8)
    elif name == "ease_in":
        _pen(p, 1.5)
        p.drawPath(_path((3, 15), (10, 15, 14, 11, 16, 4)))
        _dot(p, 3, 15)
    elif name == "ease_ease":
        _pen(p, 1.5)
        p.drawPath(_path((3, 15), (10, 15, 10, 5, 17, 5)))
        _dot(p, 3, 15)
        _dot(p, 17, 5)
    elif name == "ease_out":
        _pen(p, 1.5)
        p.drawPath(_path((4, 16), (6, 9, 10, 5, 17, 5)))
        _dot(p, 17, 5)
    elif name == "zero_angle":
        _pen(p, 1.3)
        p.drawLine(QtCore.QPointF(3, 10), QtCore.QPointF(17, 10))
        _dot(p, 3, 10)
        _dot(p, 17, 10)
        _dot(p, 10, 10, 2.4, theme.KEY_SEL)
    elif name == "zero_length":
        _dot(p, 10, 10, 2.4, theme.KEY_SEL)
        _pen(p, 1.2)
        p.drawEllipse(QtCore.QPointF(10, 10), 5.5, 5.5)
    elif name == "break":
        _pen(p, 1.3)
        p.drawLine(QtCore.QPointF(10, 11), QtCore.QPointF(3, 5))
        p.drawLine(QtCore.QPointF(10, 11), QtCore.QPointF(17, 7))
        _dot(p, 3, 5)
        _dot(p, 17, 7)
        _dot(p, 10, 11, 2.4, theme.KEY_SEL)
    elif name == "unify":
        _pen(p, 1.3)
        p.drawLine(QtCore.QPointF(3, 14), QtCore.QPointF(17, 6))
        _dot(p, 3, 14)
        _dot(p, 17, 6)
        _dot(p, 10, 10, 2.4, theme.KEY_SEL)
    elif name in ("copy_ease", "paste_ease"):
        _pen(p, 1.4)
        p.drawPath(_path((2, 13), (7, 13, 7, 4, 12, 4)))
        _pen(p, 1.2)
        p.drawRoundedRect(QtCore.QRectF(11, 10, 7, 8), 1, 1)
        if name == "paste_ease":
            p.drawLine(QtCore.QPointF(14.5, 12), QtCore.QPointF(14.5, 16))
            p.drawLine(QtCore.QPointF(12.8, 14.3), QtCore.QPointF(14.5, 16))
            p.drawLine(QtCore.QPointF(16.2, 14.3), QtCore.QPointF(14.5, 16))
        else:
            p.drawLine(QtCore.QPointF(13, 13), QtCore.QPointF(16, 13))
            p.drawLine(QtCore.QPointF(13, 15.5), QtCore.QPointF(16, 15.5))
    elif name in ("stagger_down", "stagger_up", "stagger_random"):
        # staggered bars: top-down, bottom-up, random
        bars = {"stagger_down": ((2, 6, 12), (8, 14, 18)),
                "stagger_up": ((8, 6, 18), (2, 14, 12)),
                "stagger_random": ((2, 4, 10), (8, 10, 18), (4, 16, 12))}[name]
        _pen(p, 2.3)
        for x0, y, x1 in bars:
            p.drawLine(QtCore.QPointF(x0, y), QtCore.QPointF(x1, y))
    elif name == "normalize":
        # two curves of different sizes squeezed between the same two limits (0 and 1)
        _pen(p, 1.0)
        p.drawLine(QtCore.QPointF(2, 3.5), QtCore.QPointF(18, 3.5))
        p.drawLine(QtCore.QPointF(2, 16.5), QtCore.QPointF(18, 16.5))
        _pen(p, 1.5)
        p.drawPath(_path((3, 16.5), (7, 16.5, 7, 3.5, 10, 3.5), (13, 3.5, 13, 16.5, 17, 16.5)))
        _pen(p, 1.5, theme.KEY_SEL)
        p.drawPath(_path((3, 3.5), (9, 3.5, 11, 16.5, 17, 16.5)))
    elif name == "link_handles":
        # an ease-ease segment with both of its handles (the two that move together)
        _pen(p, 1.5)
        p.drawPath(_path((3, 15.5), (10, 15.5, 10, 4.5, 17, 4.5)))
        _pen(p, 1.2, theme.KEY_SEL)
        p.drawLine(QtCore.QPointF(3, 15.5), QtCore.QPointF(9.5, 15.5))
        p.drawLine(QtCore.QPointF(17, 4.5), QtCore.QPointF(10.5, 4.5))
        _dot(p, 9.5, 15.5, 1.9, theme.KEY_SEL)
        _dot(p, 10.5, 4.5, 1.9, theme.KEY_SEL)
    elif name == "menu":
        _pen(p, 1.8)
        for y in (5, 10, 15):
            p.drawLine(QtCore.QPointF(3, y), QtCore.QPointF(17, y))
    elif name == "link":
        _pen(p, 1.4)
        p.drawRoundedRect(QtCore.QRectF(2.5, 7, 8, 6), 3, 3)
        p.drawRoundedRect(QtCore.QRectF(9.5, 7, 8, 6), 3, 3)
    elif name == "animated":
        _pen(p, 1.3)
        p.drawEllipse(QtCore.QPointF(10, 10), 6.5, 6.5)
        _dot(p, 10, 10, 2.2, theme.KEY_SEL)


def icon(name, size=20):
    key = (name, size)
    if key not in _CACHE:
        pm = QtGui.QPixmap(size * 2, size * 2)
        pm.setDevicePixelRatio(2.0)
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.scale(size / 20.0, size / 20.0)
        _draw(name, p)
        p.end()
        _CACHE[key] = QtGui.QIcon(pm)
    return _CACHE[key]
