"""Time ruler: frame numbers, ticks + key selection range, preview (playback) range bar, playhead."""

import math

from ..qt import QtCore, QtGui, QtWidgets, Qt, event_pos
from .. import hou_io
from ..core import ops
from . import theme

NUM_Y0 = 0
TICK_Y0 = theme.RULER_NUM_H + 1
BAR_Y0 = TICK_Y0 + theme.RULER_TICK_H + 1


def label_step(ppf, min_px=46):
    for s in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000, 10000):
        if s * ppf >= min_px:
            return s
    return 20000


class RulerView(QtWidgets.QWidget):
    def __init__(self, ctl, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.ctl = ctl
        self.setFixedHeight(theme.RULER_H)
        self.setMouseTracking(True)
        self._drag = None
        self._bg = self._bg_key = None   # everything but the playhead, rendered once per state
        self._ph_rect = None             # where the playhead (and its frame number) was painted
        self._ph_fm = QtGui.QFontMetrics(theme.font(13, True))
        ctl.changed.connect(self.update)
        ctl.view_changed.connect(self.update)
        ctl.frame_changed.connect(self._frame_moved)

    # --------------------------------------------------------------------- painting
    def _static_key(self):
        """What the ruler without its playhead depends on."""
        ctl = self.ctl
        try:
            g0, g1 = hou_io.global_range()
            p0, p1 = hou_io.playback_range()
        except Exception:
            g0, g1, p0, p1 = 1, 240, 1, 240
        return (self.width(), self.devicePixelRatioF(), ctl.f0, ctl.ppf, g0, g1, p0, p1, tuple(ctl.bookmarks),
                ctl.selection_range())

    def _playhead_rect(self, frame):
        """The pixels the playhead of `frame` covers: marker, line and frame number."""
        x = self.ctl.x_of(frame)
        tw = self._ph_fm.horizontalAdvance("%g" % round(frame, 2)) + 6
        x0 = int(math.floor(x)) - 4
        return QtCore.QRect(x0, 0, int(math.ceil(x + 4 + tw)) + 2 - x0, theme.RULER_H)

    def _frame_moved(self, frame):
        """Playback / scrubbing: repaint only where the playhead was and where it is now, while the
        rest of the ruler is still what the cached layer shows (else all of it, as before)."""
        if self._ph_rect is None or self._bg is None or self._static_key() != self._bg_key:
            self.update()
            return
        self.update(self._ph_rect)
        self.update(self._playhead_rect(frame))

    def paintEvent(self, ev):
        ctl = self.ctl
        key = self._static_key()
        if key != self._bg_key or self._bg is None:
            dpr = self.devicePixelRatioF()
            pm = QtGui.QPixmap(max(1, int(self.width() * dpr)), max(1, int(theme.RULER_H * dpr)))
            pm.setDevicePixelRatio(dpr)
            bp = QtGui.QPainter(pm)
            try:
                self._paint_static(bp, key[4:8])
            finally:
                bp.end()
            self._bg, self._bg_key = pm, key
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, self._bg)
        # playhead
        x = ctl.x_of(ctl.frame)
        p.fillRect(QtCore.QRectF(x - 3, NUM_Y0 + 1, 6, theme.RULER_NUM_H - 1), theme.c(theme.PLAYHEAD))
        p.setPen(theme.c(theme.PLAYHEAD))
        p.drawLine(QtCore.QPointF(x, NUM_Y0), QtCore.QPointF(x, theme.RULER_H))
        p.setFont(theme.font(13, True))
        txt = ("%g" % round(ctl.frame, 2))
        tw = self._ph_fm.horizontalAdvance(txt) + 6
        p.fillRect(QtCore.QRectF(x + 4, NUM_Y0 + 1, tw, theme.RULER_NUM_H - 1), theme.c(theme.RULER_BG))
        p.setPen(theme.c(theme.PLAYHEAD_TEXT))
        p.drawText(QtCore.QRectF(x + 6, NUM_Y0, tw, theme.RULER_NUM_H), Qt.AlignLeft | Qt.AlignVCenter, txt)
        p.end()
        self._ph_rect = self._playhead_rect(ctl.frame)

    def _paint_static(self, p, ranges):
        """The ruler without its playhead: scene range, ticks, numbers, markers, the key selection
        range and the preview range bar."""
        ctl = self.ctl
        w = self.width()
        g0, g1, p0, p1 = ranges
        p.fillRect(0, 0, w, theme.RULER_H, theme.c(theme.RULER_BG_OUT))
        xa, xb = ctl.x_of(g0), ctl.x_of(g1)
        for y0, hh in ((NUM_Y0, theme.RULER_NUM_H), (TICK_Y0, theme.RULER_TICK_H)):
            p.fillRect(QtCore.QRectF(xa, y0, xb - xa, hh), theme.c(theme.RULER_BG))
        p.setPen(theme.c(theme.RULER_TOP))
        p.drawLine(0, 0, w, 0)
        p.setPen(theme.c(theme.RULER_SEP))
        for y in (TICK_Y0 - 1, BAR_Y0 - 1, theme.RULER_H - 1):
            p.drawLine(0, y, w, y)
        # ticks + labels
        step = label_step(ctl.ppf)
        f_first = math.floor(ctl.frame_at(0))
        f_last = math.ceil(ctl.frame_at(w))
        tick_every = 1 if ctl.ppf >= 4 else (step // 5 or 1)
        p.setPen(theme.c(theme.RULER_SEP))
        f = f_first - (f_first % tick_every)
        n = 0
        while f <= f_last and n < 5000:
            x = int(ctl.x_of(f)) + 0.5
            if f % step == 0:
                p.drawLine(QtCore.QPointF(x, TICK_Y0), QtCore.QPointF(x, TICK_Y0 + theme.RULER_TICK_H))
            else:
                p.drawLine(QtCore.QPointF(x, TICK_Y0 + theme.RULER_TICK_H * 0.35),
                           QtCore.QPointF(x, TICK_Y0 + theme.RULER_TICK_H))
            f += tick_every
            n += 1
        p.setFont(theme.font(13))
        p.setPen(theme.c(theme.RULER_TEXT))
        f = f_first - (f_first % step)
        while f <= f_last:
            x = ctl.x_of(f)
            p.drawText(QtCore.QRectF(x - 1, NUM_Y0, 60, theme.RULER_NUM_H), Qt.AlignLeft | Qt.AlignVCenter,
                       "%d" % f)
            f += step
        # bookmarks (markers)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        for name, b0, b1, col in ctl.bookmarks:
            x0, x1 = ctl.x_of(b0), ctl.x_of(b1)
            if x1 > x0:
                p.fillRect(QtCore.QRectF(x0, TICK_Y0 + 1, x1 - x0, 3), theme.c(col, 160))
            flag = QtGui.QPolygonF([QtCore.QPointF(x0, TICK_Y0 + 1), QtCore.QPointF(x0 + 7, TICK_Y0 + 4.5),
                                    QtCore.QPointF(x0, TICK_Y0 + 8)])
            p.setPen(Qt.NoPen)
            p.setBrush(theme.c(col))
            p.drawPolygon(flag)
            p.setPen(theme.c(col))
            p.drawLine(QtCore.QPointF(x0, TICK_Y0 + 1), QtCore.QPointF(x0, TICK_Y0 + theme.RULER_TICK_H))
        p.setRenderHint(QtGui.QPainter.Antialiasing, False)
        # key selection range (scale / move handles)
        r = ctl.selection_range()
        if r and r[1] > r[0]:
            sx0, sx1 = ctl.x_of(r[0]), ctl.x_of(r[1])
            yb = TICK_Y0 + theme.RULER_TICK_H - 5
            p.fillRect(QtCore.QRectF(sx0, yb, sx1 - sx0, 4), theme.c(theme.SELRANGE_FILL, 200))
            for hx in (sx0, sx1):
                p.fillRect(QtCore.QRectF(hx - 2, TICK_Y0 + 3, 4, theme.RULER_TICK_H - 4), theme.c(theme.SELRANGE_EDGE))
        # preview range bar
        px0, px1 = ctl.x_of(p0), ctl.x_of(p1)
        bar = QtCore.QRectF(px0, BAR_Y0, px1 - px0, theme.RULER_BAR_H)
        p.fillRect(bar, theme.c(theme.PREVIEW_FILL))
        p.setPen(theme.c(theme.PREVIEW_EDGE))
        p.drawLine(QtCore.QPointF(px0, BAR_Y0 + 0.5), QtCore.QPointF(px1, BAR_Y0 + 0.5))
        p.drawLine(QtCore.QPointF(px0, BAR_Y0 + theme.RULER_BAR_H - 0.5), QtCore.QPointF(px1, BAR_Y0 + theme.RULER_BAR_H - 0.5))
        if ctl.ppf >= 3:
            p.setPen(theme.c(theme.PREVIEW_EDGE, 110))
            f = math.ceil(max(p0, ctl.frame_at(0)))
            while f < min(p1, ctl.frame_at(w)):
                x = int(ctl.x_of(f)) + 0.5
                p.drawLine(QtCore.QPointF(x, BAR_Y0 + 2), QtCore.QPointF(x, BAR_Y0 + theme.RULER_BAR_H - 2))
                f += 1
        for hx in (px0, px1 - 6):
            p.fillRect(QtCore.QRectF(hx, BAR_Y0 + 1, 6, theme.RULER_BAR_H - 2), theme.c(theme.PREVIEW_HANDLE))
            p.setPen(theme.c(theme.PREVIEW_EDGE))
            for dx in (1.5, 3, 4.5):
                p.drawLine(QtCore.QPointF(hx + dx, BAR_Y0 + 3), QtCore.QPointF(hx + dx, BAR_Y0 + theme.RULER_BAR_H - 3))

    # --------------------------------------------------------------------- input
    def _zone(self, pos):
        ctl = self.ctl
        x, y = pos.x(), pos.y()
        if y >= BAR_Y0:
            p0, p1 = hou_io.playback_range()
            x0, x1 = ctl.x_of(p0), ctl.x_of(p1)
            if abs(x - x0) <= 7:
                return "pstart"
            if abs(x - x1) <= 7:
                return "pend"
            if x0 < x < x1:
                return "pmove"
            return None
        if TICK_Y0 <= y < BAR_Y0:
            r = ctl.selection_range()
            if r and r[1] > r[0]:
                x0, x1 = ctl.x_of(r[0]), ctl.x_of(r[1])
                if abs(x - x0) <= 5:
                    return "sstart"
                if abs(x - x1) <= 5:
                    return "send"
                if x0 < x < x1:
                    return "smove"
        return "scrub"

    def mouseMoveEvent(self, ev):
        pos = event_pos(ev)
        ctl = self.ctl
        d = self._drag
        if d is None:
            z = self._zone(pos)
            self.setCursor(Qt.SizeHorCursor if z in ("pstart", "pend", "sstart", "send") else Qt.ArrowCursor)
            return
        if not (ev.buttons() & (Qt.MiddleButton if d["kind"] == "pan" else Qt.LeftButton)):
            self.mouseReleaseEvent(ev)     # the release never arrived
            return
        if d["kind"] == "pan":
            ctl.pan(pos.x() - d["last"])
            d["last"] = pos.x()
            return
        f = ctl.frame_at(pos.x())
        z = d["zone"]
        if z == "scrub":
            ctl.scrub_to(round(f))
        elif z in ("pstart", "pend", "pmove"):
            a, b = d["range"]
            df = round(f - d["f"])
            if z == "pstart":
                a = min(a + df, b - 1)
            elif z == "pend":
                b = max(b + df, a + 1)
            else:
                a, b = a + df, b + df
            # an end of the preview range that sits on the scene's end moves the scene's end with it
            # (both ways: the scene grows and shrinks); an end inside the scene only extends the scene
            # when dragged past it, and dragged back the scene returns to its range
            g0, g1 = d["scene"]
            s0 = a if d["linked"][0] else min(a, g0)
            s1 = b if d["linked"][1] else max(b, g1)
            hou_io.set_ranges((s0, s1), (a, b))
            self.update()
        elif z in ("sstart", "send", "smove"):
            a, b = d["range"]
            if z == "smove":
                df = float(round(f - d["f"]))
                ctl.drag_move(lambda ch, fr: ops.move_keys(ch, fr, df))
            else:
                pivot = b if z == "sstart" else a
                end = float(round(f))
                span = (b - a)
                new_span = (pivot - end) if z == "sstart" else (end - pivot)
                factor = max(0.001, new_span / span) if span else 1.0
                ctl.drag_move(lambda ch, fr: ops.scale_keys(ch, fr, pivot, factor))

    def cancel_press(self):
        d, self._drag = self._drag, None
        if d and d.get("zone") in ("sstart", "send", "smove") and self.ctl.dragging:
            self.ctl.cancel_drag()
        elif d and d.get("zone") == "scrub":
            self.ctl.end_scrub()
        elif d and d.get("zone") in ("pstart", "pend", "pmove"):
            # preview range and scene range as they were when the drag began
            hou_io.set_ranges(d["scene"], d["range"])
            self.ctl.changed.emit()

    def mousePressEvent(self, ev):
        pos = event_pos(ev)
        ctl = self.ctl
        if self._drag is not None:
            held = Qt.MiddleButton if self._drag["kind"] == "pan" else Qt.LeftButton
            if ev.button() == held or not (ev.buttons() & held):
                # the drag's own button again, or no longer held: its release got lost - finish it
                self.mouseReleaseEvent(ev)
            else:
                # another button during a drag: right-click cancels a key scale / move, the rest is ignored
                if ev.button() == Qt.RightButton:
                    self.cancel_press()
                return
        if ev.button() == Qt.MiddleButton:
            self._drag = {"kind": "pan", "last": pos.x()}
            return
        if ev.button() != Qt.LeftButton:
            return
        z = self._zone(pos)
        if z is None:
            return
        f = ctl.frame_at(pos.x())
        d = {"kind": "zone", "zone": z, "f": f}
        if z in ("pstart", "pend", "pmove"):
            d["range"] = hou_io.playback_range()
            d["scene"] = hou_io.global_range()
            (a, b), (g0, g1) = d["range"], d["scene"]
            d["linked"] = (abs(a - g0) < 0.5, abs(b - g1) < 0.5)
        elif z in ("sstart", "send", "smove"):      # (not "scrub": it starts with "s" too)
            d["range"] = ctl.selection_range()
            if not ctl.begin_drag():
                return
        self._drag = d
        if z == "scrub":
            ctl.scrub_to(round(f))

    def mouseReleaseEvent(self, ev):
        d = self._drag
        if d is not None and ev.type() == QtCore.QEvent.MouseButtonRelease and \
                ev.button() != (Qt.MiddleButton if d["kind"] == "pan" else Qt.LeftButton):
            return                           # another button let go: the drag goes on
        # (a press / move standing in for a lost release finishes the drag)
        self._drag = None
        if d and d.get("zone") == "scrub":
            self.ctl.end_scrub()
        elif d and d.get("zone") in ("sstart", "send"):
            self.ctl.end_drag("Scale Keys")
        elif d and d.get("zone") == "smove":
            self.ctl.end_drag("Move Keys")
        elif d and d.get("zone") in ("pstart", "pend", "pmove"):
            self.ctl.changed.emit()              # status bar "Preview a-b", range shading

    def wheelEvent(self, ev):
        self.ctl.zoom_time(event_pos(ev).x(), 1.0015 ** ev.angleDelta().y())
