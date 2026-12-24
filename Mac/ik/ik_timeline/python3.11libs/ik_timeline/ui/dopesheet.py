"""Dope Sheet: coloured track bars, key ticks, box select, move / copy-drag, Ctrl+click to add keys."""

import bisect
import math
import time

from ..qt import QtCore, QtGui, QtWidgets, Qt, event_pos
from .. import hou_io
from ..core import ops
from ..core.model import frame_key
from . import theme
from .ruler import label_step

DRAG_START = 3
SNAP_PX = 8        # snapping distance (logical px)
SNAP_MAX_FRAMES = 0.45    # snap reach never swallows the neighbouring frames


class ViewBase(QtWidgets.QWidget):
    """Shared navigation: MMB pan, wheel zoom, trackpad pinch, context menu."""

    def __init__(self, ctl, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.ctl = ctl
        self.menu_cb = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self._pan = None
        self._zoomdrag = None
        self._snap_at = None       # frame the dragged keys snapped to (drawn as a line)
        self._playhead_x = None    # pixel column of the playhead as last painted
        ctl.changed.connect(self.update)
        ctl.view_changed.connect(self.update)
        ctl.frame_changed.connect(self._frame_moved)

    def event(self, ev):
        if ev.type() == QtCore.QEvent.NativeGesture:
            try:
                if ev.gestureType() == Qt.ZoomNativeGesture:
                    pos = self.mapFromGlobal(ev.globalPosition().toPoint()) if hasattr(ev, "globalPosition") \
                        else self.mapFromGlobal(ev.globalPos())
                    self.zoom_at(pos, 1.0 + ev.value())
                    return True
            except Exception:
                pass
        return QtWidgets.QWidget.event(self, ev)

    def zoom_at(self, pos, factor):
        self.ctl.zoom_time(pos.x(), factor)

    def resizeEvent(self, ev):
        QtWidgets.QWidget.resizeEvent(self, ev)
        if self.isVisible() and self.width() > 0:
            self.ctl.view_w = self.width()

    def showEvent(self, ev):
        QtWidgets.QWidget.showEvent(self, ev)
        self.ctl.view_w = self.width()

    def background_key(self):
        """What the cached background depends on (see cached_background); None: no cache."""
        return None

    def _full_key(self, key):
        return (self.width(), self.height(), self.devicePixelRatioF()) + tuple(key)

    def _frame_moved(self, frame):
        """Playback / scrubbing: only the playhead moved. While the cached background is still what
        a paint would draw, repaint just two thin strips - where the playhead was and where it is now
        - instead of the whole view (a full-view blit on every frame costs ~1 ms on Retina). Anything
        else changed meanwhile (the scene range, a key...): the whole view, as before."""
        old = self._playhead_x
        key = self.background_key()
        if old is None or key is None or getattr(self, "_bg", None) is None or \
                self._full_key(key) != getattr(self, "_bg_key", None):
            self.update()
            return
        h = self.height()
        for x in (old, int(math.floor(self.ctl.x_of(frame)))):
            self.update(x - 2, 0, 5, h)

    def cached_background(self, key, render):
        """Everything but the playhead/overlays is rendered once into a pixmap and reused while
        `key` (data/selection/view version, size...) stays the same - playback and scrubbing then
        only blit it and draw one line, instead of repainting every key each frame."""
        dpr = self.devicePixelRatioF()
        key = self._full_key(key)
        if getattr(self, "_bg_key", None) != key or getattr(self, "_bg", None) is None:
            pm = QtGui.QPixmap(max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)))
            pm.setDevicePixelRatio(dpr)
            p = QtGui.QPainter(pm)
            try:
                render(p, self.width(), self.height())
            finally:
                p.end()
            self._bg, self._bg_key = pm, key
        return self._bg

    def wheelEvent(self, ev):
        pos = event_pos(ev)
        d = ev.angleDelta()
        if ev.modifiers() & Qt.ShiftModifier:
            # macOS turns Shift + mouse wheel into a horizontal scroll: take whichever axis moved
            self.shift_wheel(d.y() if d.y() else d.x())
            return
        if abs(d.x()) > abs(d.y()):
            self.ctl.pan(d.x() / 2.0)
            return
        self.zoom_at(pos, 1.0015 ** d.y())

    def shift_wheel(self, dy):
        pass

    def start_nav(self, ev):
        pos = event_pos(ev)
        if (self._pan is not None and not ev.buttons() & Qt.MiddleButton) or (
                self._zoomdrag is not None and not ev.buttons() & Qt.RightButton):
            self._pan = self._zoomdrag = None          # its release got lost
            self.setCursor(Qt.ArrowCursor)
        if self._pan is not None or self._zoomdrag is not None:
            return True                      # other buttons while panning / zooming: ignored
        pr = getattr(self, "_press", None)
        # the button that runs the current interaction (left, or right for the Mac Control+click
        # handle drag in the F-Curve)
        btn = pr.get("button", Qt.LeftButton) if pr is not None else None
        if pr is not None and not ev.buttons() & btn:
            # its release got lost (popup, focus change): finish it first
            self.mouseReleaseEvent(QtGui.QMouseEvent(QtCore.QEvent.MouseButtonRelease, QtCore.QPointF(pos),
                                                     self.mapToGlobal(QtCore.QPointF(pos)), btn,
                                                     Qt.NoButton, ev.modifiers()))
            pr = None
        if pr is not None and ev.button() != btn:
            # another button during a drag: right-click cancels a left drag (C4D / Blender habit),
            # anything else is ignored - never a menu or a pan in the middle of an edit
            if btn in (Qt.LeftButton, Qt.MiddleButton) and ev.button() == Qt.RightButton and \
                    not ev.modifiers() & Qt.MetaModifier:
                self.cancel_press()
            return True
        if ev.button() == Qt.MiddleButton:
            # Houdini's Animation Editor: a middle-drag anywhere moves the selected keys in time;
            # Option + middle-drag (or nothing selected) pans
            if not ev.modifiers() & Qt.AltModifier and self.start_mmb_move(pos):
                return True
            self._pan = (pos.x(), pos.y())
            self.setCursor(Qt.ClosedHandCursor)
            return True
        if ev.button() == Qt.RightButton and ev.modifiers() & Qt.AltModifier:
            self._zoomdrag = (pos, pos.x(), pos.y())
            return True
        if ev.button() == Qt.RightButton:
            if self.menu_cb:
                self.menu_cb(self, ev)
            return True
        return False

    def start_mmb_move(self, pos):
        """Middle-drag: the selected keys (those on screen) move in time together, snapping like a
        key drag. False when there is nothing to move."""
        ctl = self.ctl
        cids = [c for c in ctl.selected_cids() if ctl.is_editable(c)]
        if not cids:
            return False                  # nothing that can move (none selected, or all locked): pan
        at = ctl.frame_at(pos.x())
        anchor = min((f for cid in cids for f in ctl.sel_frames(cid)), key=lambda f: abs(f - at), default=None)
        if anchor is None:
            return False
        self._press = {"pos": pos, "mods": Qt.NoModifier, "row": None, "hit": None, "dragging": False,
                       "button": Qt.MiddleButton, "mmb": anchor}
        self.setCursor(Qt.SizeHorCursor)
        return True

    def mmb_move(self, pr, pos):
        ctl = self.ctl
        if not pr["dragging"]:
            if (pos - pr["pos"]).manhattanLength() < DRAG_START:
                return
            if not ctl.begin_drag():
                self._press = None
                self.setCursor(Qt.ArrowCursor)
                return
            pr["dragging"] = True
            self.snap_setup(pr, pr["mmb"])
        raw = ctl.frame_at(pos.x()) - ctl.frame_at(pr["pos"].x())
        df, self._snap_at = self.snapped(pr, raw)
        ctl.drag_move(lambda ch, fr: ops.move_keys(ch, fr, df))
        self._label = (pos, "%+g f%s" % (round(df, 3), "   snap" if self._snap_at is not None else ""))
        self.update()

    def mmb_release(self, pr):
        self.setCursor(Qt.ArrowCursor)
        if pr["dragging"]:
            self.ctl.end_drag("Move Keys")
        self.update()

    def cancel_press(self):
        """Drop the current left-button interaction (drag put back, box selection dropped)."""
        if self.ctl.dragging:
            self.ctl.cancel_drag()
        self._press = None
        self._box = None
        self._label = None
        self._snap_at = None
        self.setCursor(Qt.ArrowCursor)
        self.update()

    def lost_release(self, ev, button=Qt.LeftButton):
        """A move without the pressed button: the release never arrived (popup, focus change...)."""
        return not (ev.buttons() & button)

    def nav_move(self, ev):
        pos = event_pos(ev)
        if (self._pan is not None and self.lost_release(ev, Qt.MiddleButton)) or (
                self._zoomdrag is not None and self.lost_release(ev, Qt.RightButton)):
            self.nav_release(ev)
            return True
        if self._pan is not None:
            dx, dy = pos.x() - self._pan[0], pos.y() - self._pan[1]
            self._pan = (pos.x(), pos.y())
            self.pan_by(dx, dy)
            return True
        if self._zoomdrag is not None:
            origin, lx, ly = self._zoomdrag
            self._zoomdrag = (origin, pos.x(), pos.y())
            self.zoomdrag_by(origin, pos.x() - lx, pos.y() - ly)
            return True
        return False

    def nav_release(self, ev):
        if (self._pan is not None and ev.button() == Qt.MiddleButton) or (
                self._zoomdrag is not None and ev.button() == Qt.RightButton) or (
                (self._pan is not None or self._zoomdrag is not None) and ev.type() != QtCore.QEvent.MouseButtonRelease):
            # (only the button that started the pan / zoom ends it; a lost release arrives as a move)
            self._pan = self._zoomdrag = None
            self.setCursor(Qt.ArrowCursor)
            return True
        return False

    def pan_by(self, dx, dy):
        self.ctl.pan(dx)

    def zoomdrag_by(self, origin, dx, dy):
        self.ctl.zoom_time(origin.x(), 1.01 ** dx)

    def paint_frame_grid(self, p, h):
        ctl = self.ctl
        w = self.width()
        step = label_step(ctl.ppf)
        f = math.floor(ctl.frame_at(0))
        f1 = math.ceil(ctl.frame_at(w))
        fine = ctl.ppf >= 6
        if fine:
            p.setPen(theme.c("#000000", 26))
            ff = f
            while ff <= f1:
                x = int(ctl.x_of(ff)) + 0.5
                p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))
                ff += 1
        p.setPen(theme.c("#000000", 60))
        ff = f - (f % step)
        while ff <= f1:
            x = int(ctl.x_of(ff)) + 0.5
            p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))
            ff += step

    def snap_setup(self, pr, grab):
        """C4D Enable Snap (Dope Sheet and F-Curve): what the dragged keys can snap to - the other
        (not dragged) keys, the current frame, markers, preview and scene range ends. Anchors (points
        of the dragged selection that snap): the grabbed key `grab` and the selection's first and
        last key."""
        ctl = self.ctl
        sel = {cid: ctl.sel_frames(cid) for cid in ctl.selected_cids()}
        targets = {ctl.frame}
        for cid, ch in ctl.channels.items():
            fr = sel.get(cid) or ()
            targets.update(k.frame for k in ch.keys if frame_key(k.frame) not in fr)
        for name, b0, b1, col in ctl.bookmarks:
            targets.update((b0, b1))
        for rng in (hou_io.playback_range, hou_io.global_range):
            try:
                targets.update(float(x) for x in rng())
            except Exception:
                pass
        pr["snap_t"] = sorted(targets)
        anchors = {grab}
        r = ctl.selection_range()
        if r:
            anchors.update(r)
        pr["snap_a"] = sorted(anchors)

    def snapped(self, pr, raw):
        """(frame offset, snapped-to frame or None) for a raw mouse offset in frames. Without a snap
        target in reach the offset is whole frames (keys keep their sub-frame phase)."""
        ctl = self.ctl
        df = float(round(raw))
        targets = pr.get("snap_t")
        if not (ctl.snap and targets):
            return df, None
        # never more than half a frame: zoomed out, 8 px would swallow the frames right next to
        # every key / marker / the playhead (whole-frame targets are reached by rounding anyway)
        tol = min(SNAP_PX / max(ctl.ppf, 1e-9), SNAP_MAX_FRAMES)
        best = None
        for a in pr["snap_a"]:
            x = a + raw
            j = bisect.bisect_left(targets, x)
            for t in targets[max(0, j - 1):j + 1]:
                d = abs(t - x)
                if d <= tol and (best is None or d < best[0] - 1e-9):
                    best = (d, t - a, t)
        if best is None:
            return df, None
        return best[1], best[2]

    def paint_label(self, p):
        """The drag read-out next to the cursor, kept inside the view (on a dark plate)."""
        if not self._label:
            return
        pos, txt = self._label
        p.setFont(theme.font(12, True))
        fm = QtGui.QFontMetrics(p.font())
        w, h = fm.horizontalAdvance(txt) + 8, fm.height() + 2
        x = min(pos.x() + 14, self.width() - w - 2)
        if x < pos.x() and pos.x() - 14 - w >= 2:
            x = pos.x() - 14 - w                  # no room on the right: left of the cursor
        y = pos.y() - 10 - h
        if y < 2:
            y = pos.y() + 14                      # top edge / Summary row: below the cursor
        r = QtCore.QRectF(max(2.0, x), y, w, h)
        p.fillRect(r, theme.c("#000000", 150))
        p.setPen(theme.c("#ffffff"))
        p.drawText(r, Qt.AlignCenter, txt)

    def paint_snap_line(self, p, h):
        if self._snap_at is not None:
            x = round(self.ctl.x_of(self._snap_at)) + 0.5
            p.setPen(QtGui.QPen(theme.c(theme.SNAP), 1.0))
            p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))

    def paint_overlays(self, p, h):
        ctl = self.ctl
        for name, b0, b1, col in ctl.bookmarks:
            pen = QtGui.QPen(theme.c(col, 170))
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            x = ctl.x_of(b0)
            p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))
        x = ctl.x_of(ctl.frame)
        p.setPen(theme.c(theme.PLAYHEAD))
        p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))
        self._playhead_x = int(math.floor(x))

    def paint_outside_range(self, p, h, rng=None):
        ctl = self.ctl
        try:
            g0, g1 = rng if rng else hou_io.global_range()
        except Exception:
            return
        w = self.width()
        xa, xb = ctl.x_of(g0), ctl.x_of(g1)
        dark = theme.c("#000000", 28)
        if xa > 0:
            p.fillRect(QtCore.QRectF(0, 0, xa, h), dark)
        if xb < w:
            p.fillRect(QtCore.QRectF(xb, 0, w - xb, h), dark)
        p.setPen(theme.c(theme.PREVIEW_EDGE, 200))
        p.drawLine(QtCore.QPointF(xb, 0), QtCore.QPointF(xb, h))


class DopeSheetView(ViewBase):
    def __init__(self, ctl, vscroll, parent=None):
        ViewBase.__init__(self, ctl, parent)
        self.vscroll = vscroll
        vscroll.valueChanged.connect(self.update)
        self._press = None
        self._box = None
        self._label = None
        self._rows_cache, self._rows_ver = {}, None      # rid -> (sorted frames, {frame: pairs})
        self._rsel_cache, self._rsel_ver = {}, None      # rid -> selected frames of the row

    # --------------------------------------------------------------------- data helpers
    def row_keys(self, row):
        """{frame: [(cid, frame)...]} for a row (aggregate rows merge their channels)."""
        return self.row_data(row)[1]

    def row_data(self, row):
        """(sorted frame keys, {frame: [(cid, frame)...]}) of a row, cached per data version
        (the Summary row alone holds every key of every channel)."""
        ctl = self.ctl
        sig = tuple(ctl.chan_ver.get(cid) for cid in row.cids)    # rebuild only if its channels changed
        c = self._rows_cache.get(row.rid)
        if c is None or c[2] != sig:
            out = {}
            for cid in row.cids:
                ch = ctl.channels.get(cid)
                if ch is None:
                    continue
                for k in ch.keys:
                    out.setdefault(frame_key(k.frame), []).append((cid, k.frame))
            c = self._rows_cache[row.rid] = (sorted(out), out, sig)
            if len(self._rows_cache) > 5000:
                self._rows_cache.clear()
        return c[0], c[1]

    def row_selection(self, row):
        """Frame keys of the row that have a selected key, cached per selection + data version."""
        ctl = self.ctl
        ver = (ctl.sel_version, ctl.version)
        if self._rsel_ver != ver:
            self._rsel_cache, self._rsel_ver = {}, ver
        c = self._rsel_cache.get(row.rid)
        if c is None:
            frames = self.row_data(row)[1]
            c = set()
            for cid in row.cids:
                c.update(ctl.sel_frames(cid))
            c = self._rsel_cache[row.rid] = c.intersection(frames)
        return c

    def row_at(self, y):
        i = int((y + self.vscroll.value()) // theme.ROW_H)
        return i if 0 <= i < len(self.ctl.rows) else None

    def row_y(self, i):
        return i * theme.ROW_H - self.vscroll.value()

    def hit_key(self, pos):
        i = self.row_at(pos.y())
        if i is None:
            return None, None
        ctl = self.ctl
        frames, keys = self.row_data(ctl.rows[i])
        lo = bisect.bisect_left(frames, ctl.frame_at(pos.x() - theme.HIT - 1))
        hi = bisect.bisect_right(frames, ctl.frame_at(pos.x() + theme.HIT + 1))
        best, bd = None, theme.HIT + 1
        for f in frames[lo:hi]:
            d = abs(ctl.x_of(f) - pos.x())
            if d < bd:
                best, bd = (f, keys[f]), d
        return i, best

    # --------------------------------------------------------------------- painting
    def background_key(self):
        ctl = self.ctl
        try:
            rng = hou_io.global_range()
        except Exception:
            rng = None
        return (ctl.version, ctl.f0, ctl.ppf, self.vscroll.value(), len(ctl.rows), rng)

    def paintEvent(self, ev):
        ctl = self.ctl
        t0 = time.perf_counter()
        p = QtGui.QPainter(self)
        h = self.height()
        key = self.background_key()
        rng = key[-1]
        bg = self.cached_background(key, lambda bp, bw, bh: self._paint_background(bp, bw, bh, rng))
        p.drawPixmap(0, 0, bg)
        self.paint_overlays(p, h)
        if self._box:
            r = QtCore.QRectF(self._box[0], self._box[1]).normalized()
            p.fillRect(r, theme.c(theme.BOX_FILL))
            p.setPen(theme.c(theme.BOX_EDGE))
            p.drawRect(r)
        if self._press is not None:
            self.paint_snap_line(p, h)
        self.paint_label(p)
        p.end()
        if ctl.dragging:
            ctl.note_paint(time.perf_counter() - t0)

    def _paint_background(self, p, w, h, rng):
        ctl = self.ctl
        p.fillRect(0, 0, w, h, theme.c(theme.BG))
        rows = ctl.rows
        first = max(0, int(self.vscroll.value() // theme.ROW_H))
        last = min(len(rows), first + h // theme.ROW_H + 2)
        rows_h = self.row_y(len(rows))
        p.fillRect(QtCore.QRectF(0, 0, w, max(0, min(h, rows_h))), theme.c(theme.ROW_BG))
        self.paint_frame_grid(p, min(h, rows_h))
        unsel, sel = [], []
        for i in range(first, last):
            self._paint_row(p, rows[i], self.row_y(i), unsel, sel)
        # all key ticks in two batched calls (one per colour) instead of one call per key
        p.setPen(Qt.NoPen)
        for rects, col in ((unsel, theme.KEY_UNSEL), (sel, theme.KEY_SEL)):
            if rects:
                p.setBrush(theme.c(col))
                p.drawRects(rects)
        self.paint_outside_range(p, h, rng)

    def _paint_row(self, p, row, y, unsel, sel):
        ctl = self.ctl
        H = theme.ROW_H
        frames, keys = self.row_data(row)
        if frames:
            x0, x1 = ctl.x_of(frames[0]), ctl.x_of(frames[-1])
            if row.kind == "channel":
                ch = ctl.channels[row.rid]
                col = theme.bar_color(ch.color)
                if not ctl.channel_visible(row.rid):
                    col.setAlpha(90)
            else:
                col = theme.c(theme.SUMMARY_BAR)
            p.fillRect(QtCore.QRectF(x0, y, max(1.0, x1 - x0), H - 1), col)
            w = self.width()
            lo = bisect.bisect_left(frames, ctl.frame_at(-5))
            hi = bisect.bisect_right(frames, ctl.frame_at(w + 5))
            rsel = self.row_selection(row)
            half = theme.KEY_W // 2
            last_x = None
            for f in frames[lo:hi]:
                x = int(round(ctl.x_of(f)))
                selected = f in rsel
                if x == last_x and not selected:
                    continue                  # zoomed out: many keys on one pixel column
                last_x = x
                (sel if selected else unsel).append(QtCore.QRect(x - half, int(y) + 1, theme.KEY_W, H - 3))
        p.setPen(theme.c(theme.ROW_SEP))
        p.drawLine(QtCore.QPointF(0, y + H - 0.5), QtCore.QPointF(self.width(), y + H - 0.5))

    # --------------------------------------------------------------------- input
    def mousePressEvent(self, ev):
        if self.start_nav(ev):
            return
        if ev.button() != Qt.LeftButton:
            return
        pos = event_pos(ev)
        mods = ev.modifiers()
        i, hit = self.hit_key(pos)
        ctl = self.ctl
        self._press = {"pos": pos, "mods": mods, "row": i, "hit": hit, "dragging": False}
        if hit is not None:
            f, pairs = hit
            was = all(ctl.is_selected(c, fr) for c, fr in pairs)
            self._press["was_sel"] = was
            if not mods & Qt.ShiftModifier and i is not None:
                self._anchor = (ctl.rows[i].rid, f)       # where a later Shift+click range starts
            if mods & Qt.ControlModifier:
                pass  # toggle on release, copy-drag on move
            elif mods & Qt.ShiftModifier:
                if not was:
                    ctl.select_keys(pairs, "add")      # (a Shift+drag moves it with the rest)
            elif not any(ctl.is_selected(c, fr) for c, fr in pairs):
                ctl.select_keys(pairs, "replace")
        elif not (mods & Qt.ControlModifier):
            self._box = (pos, pos)

    def mouseMoveEvent(self, ev):
        if self.nav_move(ev):
            return
        pr = self._press
        if pr is None:
            return
        if self.lost_release(ev, pr.get("button", Qt.LeftButton)):
            self.mouseReleaseEvent(ev)
            return
        pos = event_pos(ev)
        ctl = self.ctl
        if pr.get("mmb") is not None:
            self.mmb_move(pr, pos)
            return
        if self._box is not None:
            self._box = (self._box[0], pos)
            self.update()
            return
        if pr["hit"] is None:
            return
        if not pr["dragging"]:
            if (pos - pr["pos"]).manhattanLength() < DRAG_START:
                return
            if pr["mods"] & Qt.ControlModifier:
                f, pairs = pr["hit"]
                if not any(ctl.is_selected(c, fr) for c, fr in pairs):
                    ctl.select_keys(pairs, "add")
                pr["copy"] = True
            if not ctl.begin_drag():
                self._press = None
                return
            pr["dragging"] = True
            self.snap_setup(pr, pr["hit"][0])
        raw = ctl.frame_at(pos.x()) - ctl.frame_at(pr["pos"].x())
        df, self._snap_at = self.snapped(pr, raw)
        if pr.get("copy"):
            ctl.drag_move(lambda ch, fr: ops.copy_keys_offset(ch, fr, df))
        else:
            ctl.drag_move(lambda ch, fr: ops.move_keys(ch, fr, df))
        # offset, and where the grabbed key lands (snapped: the snap line shows it too)
        self._label = (pos, "%+g f   \u2192 %g%s" % (round(df, 3), round(pr["hit"][0] + df, 3),
                                                     "   snap" if self._snap_at is not None else ""))

    def mouseReleaseEvent(self, ev):
        if self.nav_release(ev):
            return
        if self._press is not None and ev.type() == QtCore.QEvent.MouseButtonRelease and \
                ev.button() != self._press.get("button", Qt.LeftButton):
            return                       # another button let go: the interaction goes on
        pr, self._press = self._press, None
        self._label = None
        self._snap_at = None
        if pr is None:
            return
        ctl = self.ctl
        pos = event_pos(ev)
        if pr.get("mmb") is not None:
            self.mmb_release(pr)
            return
        if pr["dragging"]:
            ctl.end_drag("Copy Keys" if pr.get("copy") else "Move Keys")
            return
        if self._box is not None:
            a, b = self._box
            self._box = None
            r = QtCore.QRectF(a, b).normalized()
            mode = "add" if pr["mods"] & Qt.ShiftModifier else "replace"
            if r.width() < 3 and r.height() < 3:
                # a click on empty space deselects - unless it is the click that committed a
                # Frame / Value field (the edited keys stay selected, the fields go on showing them)
                if mode == "replace" and not ctl.take_selection_guard():
                    ctl.select_keys([], "replace")
                self.update()
                return
            pairs = []
            f0, f1 = ctl.frame_at(r.left()), ctl.frame_at(r.right())
            for i, row in enumerate(ctl.rows):
                y = self.row_y(i)
                if y + theme.ROW_H < r.top() or y > r.bottom():
                    continue
                frames, keys = self.row_data(row)
                for f in frames[bisect.bisect_left(frames, f0 - 1e-6):bisect.bisect_right(frames, f1 + 1e-6)]:
                    pairs.extend(keys[f])
            ctl.select_keys(pairs, mode)
            return
        if pr["hit"] is not None:
            f, pairs = pr["hit"]
            row = ctl.rows[pr["row"]].rid if pr["row"] is not None and pr["row"] < len(ctl.rows) else None
            if pr.get("dbl"):
                ctl.select_keys(pairs, "replace")
                ctl.set_frame(f)
                self._anchor = (row, f)
            elif pr["mods"] & Qt.ControlModifier:
                ctl.select_keys(pairs, "toggle")
                self._anchor = (row, f)
            elif pr["mods"] & Qt.ShiftModifier:
                # After Effects: Shift+click on a selected key deselects it, on another key selects
                # everything from the last clicked key to it (rows and frames in between)
                if pr.get("was_sel"):
                    ctl.select_keys(pairs, "remove")
                else:
                    ctl.select_keys(self._range_pairs(getattr(self, "_anchor", None), (row, f)) or pairs, "add")
            else:
                ctl.select_keys(pairs, "replace")
                self._anchor = (row, f)
            return
        if pr["mods"] & Qt.ControlModifier and pr["row"] is not None:
            row = ctl.rows[pr["row"]]
            ctl.insert_keys(row.cids, float(round(ctl.frame_at(pos.x()))))

    def _range_pairs(self, a, b):
        """Keys between two clicked keys (row id, frame): every row from one to the other, every frame
        from one to the other - the block the two keys span."""
        ctl = self.ctl
        rids = [r.rid for r in ctl.rows]
        if not a or a[0] not in rids or b[0] not in rids:
            return []
        i0, i1 = sorted((rids.index(a[0]), rids.index(b[0])))
        f0, f1 = sorted((a[1], b[1]))
        out = []
        for row in ctl.rows[i0:i1 + 1]:
            frames, keys = self.row_data(row)
            for fk in frames[bisect.bisect_left(frames, f0 - 1e-6):bisect.bisect_right(frames, f1 + 1e-6)]:
                out.extend(keys[fk])
        return out

    def mouseDoubleClickEvent(self, ev):
        # Qt sends press, release, DOUBLE-CLICK, release: the double click is the second press
        # (a quick click-then-drag, a second pan stroke...). A double click on a key that doesn't
        # turn into a drag jumps to its frame on release.
        self.mousePressEvent(ev)
        if self._press is not None and ev.button() == Qt.LeftButton:
            self._press["dbl"] = True

    def shift_wheel(self, dy):
        self.vscroll.setValue(self.vscroll.value() - int(dy / 4))

    def pan_by(self, dx, dy):
        self.ctl.pan(dx)
        self.vscroll.setValue(self.vscroll.value() - int(dy))
