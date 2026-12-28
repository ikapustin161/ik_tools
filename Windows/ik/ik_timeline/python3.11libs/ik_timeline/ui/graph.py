"""F-Curve view: curves, keys, C4D-style tangent handles (left = triangle, right = circle)."""

import bisect
import math
import time

from ..qt import QtCore, QtGui, Qt, event_pos
from .. import hou_io
from ..core import curve, loops, ops
from ..core.model import EPS, OTHER, SPLINE, Channel, frame_key
from . import theme
from .dopesheet import DRAG_START, ViewBase
from .ruler import label_step


def nice_step(raw):
    if raw <= 0 or not math.isfinite(raw):
        return 1.0
    e = math.floor(math.log10(raw))
    b = raw / 10 ** e
    m = 1 if b <= 1 else 2 if b <= 2 else 5 if b <= 5 else 10
    return m * 10 ** e


class GraphView(ViewBase):
    def __init__(self, ctl, parent=None):
        ViewBase.__init__(self, ctl, parent)
        self._press = None
        self._box = None
        self._label = None
        self._extrap_cache = {}
        self._frames_cache = {}
        self._hlen_cache = {}
        self._curves = {}
        self._vis_paths = {}
        self._hq_key = self._last_key = None
        self._hq_timer = QtCore.QTimer(self)
        self._hq_timer.setSingleShot(True)
        self._hq_timer.setInterval(160)
        self._hq_timer.timeout.connect(self._hq_now)

    # --------------------------------------------------------------------- geometry
    def pt(self, f, v, cid=None):
        """Widget position of (frame, value) - a value of curve `cid` (Normalized View: scaled into 0..1)."""
        ctl = self.ctl
        if cid is not None and ctl.normalized:
            v = ctl.to_disp(cid, v)
        return QtCore.QPointF(ctl.x_of(f), ctl.y_of(v))

    def chan_transform(self, cid, T):
        """View transform for one curve's curve-space drawing (Normalized View: its own scaling first)."""
        off, scl = self.ctl.normalization(cid)
        if off == 0.0 and scl == 1.0:
            return T
        return QtGui.QTransform(1.0, 0.0, 0.0, scl, 0.0, -off * scl) * T

    # above this many visible curve segments (baked curves) the view renders hairlines while it is
    # changing and re-renders the real curves when it settles (see paintEvent)
    THICK_LIMIT = 3000

    def curve_path(self, ch, clip=True):
        ctl = self.ctl
        path = QtGui.QPainterPath()
        rng = (ctl.frame_at(-8), ctl.frame_at(self.width() + 8)) if clip else (None, None)
        for cmd in curve.path_commands(ch, *rng):
            if cmd[0] == "M":
                path.moveTo(ctl.x_of(cmd[1]), ctl.y_of(cmd[2]))
            elif cmd[0] == "L":
                path.lineTo(ctl.x_of(cmd[1]), ctl.y_of(cmd[2]))
            else:
                path.cubicTo(ctl.x_of(cmd[1]), ctl.y_of(cmd[2]), ctl.x_of(cmd[3]), ctl.y_of(cmd[4]),
                             ctl.x_of(cmd[5]), ctl.y_of(cmd[6]))
        return path

    def handle_points(self, ch, i):
        """[(side, QPointF end)] handles drawn for key i (only sides that shape a spline segment).
        The left handle hangs off the value the curve arrives at (a Houdini in-value can differ
        from the key's own value), like curve.segment_ctrl."""
        k = ch.keys[i]
        out = []
        if i > 0 and ch.keys[i - 1].interp == SPLINE:
            out.append(("l", self.pt(k.frame + k.lt, k.arrive() + k.lv, ch.cid)))
        if i + 1 < len(ch.keys) and k.interp == SPLINE:
            out.append(("r", self.pt(k.frame + k.rt, k.value + k.rv, ch.cid)))
        return out

    def visible_range(self, ch, x0, x1):
        """Index range [lo, hi) of keys whose frame lies between screen x0 and x1 (bisect)."""
        ctl = self.ctl
        frames = self._frames(ch)
        return (bisect.bisect_left(frames, ctl.frame_at(x0)), bisect.bisect_right(frames, ctl.frame_at(x1)))

    def _frames(self, ch):
        c = self._frames_cache
        if c.get("ver") != self.ctl.data_version:
            c.clear()
            c["ver"] = self.ctl.data_version
        fr = c.get(ch.cid)
        if fr is None or len(fr) != len(ch.keys):
            fr = c[ch.cid] = [k.frame for k in ch.keys]
        return fr

    KEY_CORE = 3.0      # px: pressing this close to a key's centre always grabs the key, not a handle

    def _longest_handle(self, ch):
        """Longest handle of the channel in frames (cached per channel version)."""
        c = self._hlen_cache
        ver = self.ctl.chan_ver.get(ch.cid)
        v = c.get(ch.cid)
        if v is None or v[0] != ver or ver is None:
            m = 0.0
            for k in ch.keys:
                m = max(m, -k.lt, k.rt)
            v = c[ch.cid] = (ver, m)
            if len(c) > 5000:
                c.clear()
        return v[1]

    def hit(self, pos):
        ctl = self.ctl
        cids = ctl.graph_cids()
        # 1) handle ends of selected keys (the nearest one) - only keys whose handles can reach the
        # cursor in time (hover runs this on every mouse move: never walk every selected key)
        hbest, hd = None, theme.HANDLE_END + 1e-6
        for cid in reversed(cids):
            ch = ctl.channels[cid]
            fr = ctl.sel_frames(cid)
            if not fr:
                continue
            reach = theme.HANDLE_END + 2 + self._longest_handle(ch) * ctl.ppf
            lo, hi = self.visible_range(ch, pos.x() - reach, pos.x() + reach)
            for i in range(lo, hi):
                k = ch.keys[i]
                if frame_key(k.frame) not in fr:
                    continue
                for side, hp in self.handle_points(ch, i):
                    d = max(abs(hp.x() - pos.x()), abs(hp.y() - pos.y()))
                    if d < hd:
                        hbest, hd = ("handle", cid, i, side), d
        # 2) keys (only those within the hit distance in time)
        best, bd = None, theme.HIT + 2
        for cid in reversed(cids):
            ch = ctl.channels[cid]
            lo, hi = self.visible_range(ch, pos.x() - bd - 1, pos.x() + bd + 1)
            for i in range(lo, hi):
                k = ch.keys[i]
                kp = self.pt(k.frame, k.value, cid)
                d = max(abs(kp.x() - pos.x()), abs(kp.y() - pos.y()))
                if d < bd or (d == bd and ctl.is_selected(cid, k.frame)):
                    best, bd = ("key", cid, i), d
        # zoomed out, short or zero-length handles end right next to their own key: the centre of
        # that key - or of any selected key, e.g. tx/ty/tz keys on one spot - moves the key;
        # otherwise the nearer of the two wins (a tie - a zero-length handle grabbed a few px
        # beside its key - pulls the handle out)
        core = False
        if best and hbest and bd <= self.KEY_CORE:
            kb = ctl.channels[best[1]].keys[best[2]]
            core = best[1:3] == hbest[1:3] or ctl.is_selected(best[1], kb.frame)
        if hbest and not (best and (bd < hd or core)):
            return hbest
        if best:
            return best
        # 3) curve body
        f = ctl.frame_at(pos.x())
        best, bd = None, 7.0
        for cid in reversed(cids):
            ch = ctl.channels[cid]
            inside = ch.keys and ch.keys[0].frame <= f <= ch.keys[-1].frame
            v = curve.evaluate(ch, f) if inside else hou_io.eval_parm(cid, f)
            if v is None:
                continue
            d = abs(ctl.y_of(ctl.to_disp(cid, v)) - pos.y())
            if d < bd:
                best, bd = ("curve", cid, v), d
        return best

    # --------------------------------------------------------------------- painting
    def _paint_state(self):
        """(background cache key, hq, global range, shown curves, live curves, version key) for a
        paint. live: during a drag that edits only some of the curves on screen, those curves (drawn
        on top at every paint); the others don't change until the drag ends, so their layer is
        cached under a key of its own - a move then strokes one curve instead of all of them."""
        ctl = self.ctl
        try:
            rng = hou_io.global_range()
        except Exception:
            rng = None
        view = (ctl.f0, ctl.ppf, ctl.vtop, ctl.ppv, rng)
        vkey = (ctl.version, ctl.data_version) + view + (ctl.dragging,)
        shown = ctl.graph_cids()
        live = None
        d = ctl._drag
        if d is not None:
            live = frozenset(c for c in shown if c in d["snap"])
            if not live or len(live) == len(shown):
                live = None
        # progressive quality: thick antialiased curves cost per pixel of line. Up to a few thousand
        # segments on screen: always the real curves. More (baked curves): hairlines - Qt's fast path,
        # ~50x cheaper - while the view / data keeps changing (pan, zoom, drag), then the real
        # curves once it settles.
        if live is None:
            hq = self._segments_for(vkey, shown) <= self.THICK_LIMIT or self._hq_key == vkey
            return vkey + (hq,), hq, rng, shown, None, vkey
        static = tuple(c for c in shown if c not in live)
        key = ("drag", id(d), live, static, tuple(ctl.chan_ver.get(c) for c in static), ctl.normalized) + view
        # the still curves are counted once per drag, the dragged ones at every paint
        segs = self._segments_for(key, static) + self._visible_segments(self.width(), [c for c in shown if c in live])
        hq = segs <= self.THICK_LIMIT or self._hq_key == vkey
        return key + (hq,), hq, rng, shown, live, vkey

    def background_key(self):
        return self._paint_state()[0]

    def _segments_for(self, key, cids):
        """_visible_segments of `cids`, counted once per data / view state `key` (not on every
        playback frame)."""
        w = self.width()
        c = getattr(self, "_segs", None)
        if c is None or c[0] != key or c[1] != w:
            c = self._segs = (key, w, self._visible_segments(w, cids))
        return c[2]

    def paintEvent(self, ev):
        ctl = self.ctl
        t0 = time.perf_counter()
        p = QtGui.QPainter(self)
        w, h = self.width(), self.height()
        key, hq, rng, shown, live, vkey = self._paint_state()
        static = None if live is None else [c for c in shown if c not in live]
        p.drawPixmap(0, 0, self.cached_background(
            key, lambda bp, bw, bh: self._paint_background(bp, bw, bh, rng, hq, static)))
        if live is not None:
            self._paint_curves(p, w, [c for c in shown if c in live], hq)
        if not hq:
            # (started after the render: a draft that takes longer than the timer would otherwise be
            # followed by the slow antialiased render at once, on every step of a pan)
            self._last_key = vkey
            self._hq_timer.start()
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

    def view_transform(self):
        """Curve space (frame, value) -> widget pixels. Curves, extrapolation and key markers are
        cached in curve space and drawn through this transform with cosmetic pens, so panning and
        zooming re-render without any per-key Python work."""
        c = self.ctl
        return QtGui.QTransform(c.ppf, 0.0, 0.0, -c.ppv, -c.f0 * c.ppf, c.vtop * c.ppv)

    def _curve_cache(self, ch):
        """(curve-space QPainterPath, QPolygonF of key positions) per channel data version."""
        ver = self.ctl.chan_ver.get(ch.cid)
        c = self._curves.get(ch.cid)
        if c is None or c[0] != ver or ver is None:
            path = QtGui.QPainterPath()
            for cmd in curve.path_commands(ch):
                if cmd[0] == "M":
                    path.moveTo(cmd[1], cmd[2])
                elif cmd[0] == "L":
                    path.lineTo(cmd[1], cmd[2])
                else:
                    path.cubicTo(cmd[1], cmd[2], cmd[3], cmd[4], cmd[5], cmd[6])
            pts = QtGui.QPolygonF([QtCore.QPointF(k.frame, k.value) for k in ch.keys])
            c = self._curves[ch.cid] = (ver, path, pts)
            if len(self._curves) > 2000:
                self._curves.clear()
        return c[1], c[2]

    def _visible_segments(self, w, cids=None):
        """What a paint has to stroke: curve segments on screen, plus the sampled points of loops
        (straight extrapolation is two points) - counted as a fifth each, they are short lines.
        cids: these curves (default: all shown)."""
        ctl = self.ctl
        n = 0
        ex = self._extrap_cache
        for cid in ctl.graph_cids() if cids is None else cids:
            lo, hi = self.visible_range(ctl.channels[cid], -8, w + 8)
            n += hi - lo + 1
            for before in (True, False):
                c = ex.get((cid, before))
                if c is not None:
                    n += c["poly"].size() // 5
        return n

    @staticmethod
    def _stroke_lines(p, polygon):
        """A polyline (widget px) as separate lines: thick antialiased LINES take Qt's fast line
        rasterizer - the same polyline drawn as a path goes through the generic stroker, 6x slower
        (measured on the Mac: 1.8 ms instead of 10.7 ms for a curve of 200 keys)."""
        pts = polygon.toList()
        if len(pts) > 1:
            p.drawLines([QtCore.QLineF(a, b) for a, b in zip(pts, pts[1:])])

    def _stroke(self, p, shape, T, pen, hq):
        """Draw a curve-space QPainterPath / QPolygonF through transform T with `pen` (width in
        widget px). hq: antialiased, as lines; otherwise (draft) a hairline."""
        if hq and pen.style() == Qt.SolidLine:
            p.resetTransform()
            p.setPen(pen)
            if isinstance(shape, QtGui.QPolygonF):
                self._stroke_lines(p, T.map(shape))
            else:
                for pg in T.map(shape).toSubpathPolygons():
                    self._stroke_lines(p, pg)
            return
        cpen = QtGui.QPen(pen)
        # a cosmetic pen's width is in device pixels: the pen's own width for dashed curves (read-only
        # channels, antialiased by the painter's hint), a hairline for the draft
        cpen.setWidthF(pen.widthF() * p.device().devicePixelRatioF() if hq else 1.0)
        cpen.setCosmetic(True)
        p.setTransform(T)
        p.setPen(cpen)
        if isinstance(shape, QtGui.QPolygonF):
            p.drawPolyline(shape)
        else:
            p.drawPath(shape)

    def _hq_now(self):
        self._hq_key = self._last_key
        self.update()

    def _paint_background(self, p, w, h, rng, hq=True, cids=None):
        """Grid, range shading, the curves `cids` (default: all shown) and the view's captions."""
        ctl = self.ctl
        p.fillRect(0, 0, w, h, theme.c(theme.BG))
        self._paint_grid(p, w, h)
        self.paint_outside_range(p, h, rng)
        shown = ctl.graph_cids()
        self._paint_curves(p, w, shown if cids is None else cids, hq)
        if not shown:
            p.setPen(theme.c(theme.TEXT_DIM))
            p.setFont(theme.font(13))
            p.drawText(QtCore.QRectF(0, 0, w, h), Qt.AlignCenter, "No curves - select animated nodes")
        elif ctl.normalized:
            p.setPen(theme.c(theme.TEXT_DIM))
            p.setFont(theme.font(12, True))
            p.drawText(QtCore.QRectF(0, 4, w - 10, 18), Qt.AlignRight | Qt.AlignVCenter, "NORMALIZED")

    def _paint_curves(self, p, w, cids, hq):
        """Curves (with extrapolation), the handles of selected keys and the key markers of `cids`;
        leaves the painter without transform or antialiasing."""
        ctl = self.ctl
        T = self.view_transform()
        dpr = p.device().devicePixelRatioF()     # cosmetic pen widths are in device pixels
        p.setRenderHint(QtGui.QPainter.Antialiasing, hq)
        for cid in cids:
            self._paint_curve(p, ctl.channels[cid], w, self.chan_transform(cid, T), hq)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        # handles of selected keys (screen space); the hairline draft of baked curves draws only
        # the first few hundred (thousands of selected keys: they come with the settled render)
        self._handle_budget = None if hq else 400
        for cid in cids:
            self._paint_handles(p, ctl.channels[cid])
        # key markers: two cosmetic square-cap point batches per channel (border, fill)
        p.setRenderHint(QtGui.QPainter.Antialiasing, False)
        border = QtGui.QPen(theme.c(theme.KEY_BORDER), (theme.KEY_SQ + 2) * dpr, Qt.SolidLine, Qt.SquareCap)
        fill = QtGui.QPen(theme.c(theme.KEY_UNSEL), theme.KEY_SQ * dpr, Qt.SolidLine, Qt.SquareCap)
        fill_sel = QtGui.QPen(theme.c(theme.KEY_SEL), theme.KEY_SQ * dpr, Qt.SolidLine, Qt.SquareCap)
        for pen in (border, fill, fill_sel):
            pen.setCosmetic(True)
        for cid in cids:
            ch = ctl.channels[cid]
            _, pts = self._curve_cache(ch)
            p.setTransform(self.chan_transform(cid, T))
            p.setPen(border)
            p.drawPoints(pts)
            p.setPen(fill)
            p.drawPoints(pts)
            fr = ctl.sel_frames(cid)
            if fr:
                p.setPen(fill_sel)
                p.drawPoints(QtGui.QPolygonF([QtCore.QPointF(k.frame, k.value) for k in ch.keys
                                              if frame_key(k.frame) in fr]))
        p.resetTransform()

    def _paint_grid(self, p, w, h):
        ctl = self.ctl
        # vertical (time)
        step = label_step(ctl.ppf)
        f = math.floor(ctl.frame_at(0))
        f1 = math.ceil(ctl.frame_at(w))
        if ctl.ppf >= 10:
            p.setPen(theme.c(theme.GRID_FINE))
            ff = f
            while ff <= f1:
                x = int(ctl.x_of(ff)) + 0.5
                p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))
                ff += 1
        p.setPen(theme.c(theme.GRID))
        ff = f - (f % step)
        while ff <= f1:
            x = int(ctl.x_of(ff)) + 0.5
            p.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, h))
            ff += step
        # horizontal (value)
        vstep = nice_step(46.0 / ctl.ppv)
        v_hi = ctl.value_at(0)
        v_lo = ctl.value_at(h)
        v = math.floor(v_lo / vstep) * vstep
        p.setFont(theme.font(13, True))
        decimals = max(0, -int(math.floor(math.log10(vstep)))) if vstep < 1 else 0
        n = 0
        while v <= v_hi + vstep and n < 400:
            y = int(ctl.y_of(v)) + 0.5
            if abs(v) < vstep * 1e-6 or (ctl.normalized and abs(v - 1.0) < vstep * 1e-6):
                pen = QtGui.QPen(theme.c(theme.ZERO_LINE))
                pen.setWidthF(2.0)
                p.setPen(pen)
            else:
                p.setPen(theme.c(theme.GRID))
            p.drawLine(QtCore.QPointF(0, y), QtCore.QPointF(w, y))
            p.setPen(theme.c(theme.VALUE_LABEL))
            txt = ("%." + str(decimals) + "f") % (0.0 if abs(v) < vstep * 1e-6 else v)
            p.drawText(QtCore.QRectF(6, y - 9, 80, 18), Qt.AlignLeft | Qt.AlignVCenter, txt)
            v += vstep
            n += 1

    def _paint_curve(self, p, ch, w, T, hq=True):
        ctl = self.ctl
        if not ch.keys:
            return
        path, _ = self._curve_cache(ch)
        # loops / extrapolation as C4D's dark "ghost" curves: Houdini's own evaluation, so every
        # mode (incl. Default, Cycle Offset, ping-pong...) looks exactly like the viewport. A channel
        # being dragged takes the model's extrapolation until the drag ends.
        epen = QtGui.QPen(theme.c(theme.GHOST), 1.5)
        epen.setCapStyle(Qt.FlatCap)
        epen.setJoinStyle(Qt.RoundJoin)
        p.setBrush(Qt.NoBrush)
        dragged = ctl.dragging and ch.cid in ctl._drag["snap"]
        for before in (True, False):
            poly = None if dragged else self._extrap_poly(ch, before, w)
            if poly is None:
                self._paint_extrap_model(p, ch, before, w, path, T, epen, hq)
            elif poly.size() > 1:
                self._stroke(p, poly, T, epen, hq)
        pen = QtGui.QPen(theme.c(ch.color), 2.0)
        pen.setCapStyle(Qt.FlatCap)
        if not ch.editable:
            pen.setStyle(Qt.DashLine)
        # zoomed in: only the segments on screen (the cached path is the whole curve - its off-screen
        # segments, huge at that zoom, would all be flattened into lines)
        n = len(ch.keys)
        if n > 4:
            lo, hi = self.visible_range(ch, -8, w + 8)
            i0, i1 = max(0, lo - 1), min(n - 1, hi)
            if i0 > 0 or i1 < n - 1:
                path = self._visible_path(ch, i0, i1)
        self._stroke(p, path, T, pen, hq)
        p.resetTransform()

    def _visible_path(self, ch, i0, i1):
        """Curve-space path of the segments between keys i0 and i1 (kept while the same keys are
        on screen: panning inside them reuses it)."""
        ver = self.ctl.chan_ver.get(ch.cid)
        c = self._vis_paths.get(ch.cid)
        if c is not None and ver is not None and c[0] == (ver, i0, i1):
            return c[1]
        path = QtGui.QPainterPath()
        f0, f1 = ch.keys[i0].frame, ch.keys[i1].frame
        for cmd in curve.path_commands(ch, f0, f1):
            if cmd[0] == "M":
                path.moveTo(cmd[1], cmd[2])
            elif cmd[0] == "L":
                path.lineTo(cmd[1], cmd[2])
            else:
                path.cubicTo(cmd[1], cmd[2], cmd[3], cmd[4], cmd[5], cmd[6])
        if len(self._vis_paths) > 2000:
            self._vis_paths.clear()
        self._vis_paths[ch.cid] = ((ver, i0, i1), path)
        return path

    def _extrap_poly(self, ch, before, w):
        """Curve-space polyline of Houdini's values outside the key range (drawn with the view
        transform). Sampled on a grid anchored at the end key (step = power of two ~2 px) over the
        visible part plus a margin; cached per channel version - panning reuses it."""
        ctl = self.ctl
        k = ch.keys[0] if before else ch.keys[-1]
        xk = ctl.x_of(k.frame)
        x0, x1 = (-4.0, min(xk, w + 4.0)) if before else (max(xk, -4.0), w + 4.0)
        if x1 <= x0:
            return QtGui.QPolygonF()
        step = 2.0 ** math.floor(math.log2(max(1e-6, 2.0 / ctl.ppf)))
        sgn = -1.0 if before else 1.0
        near, far = (ctl.frame_at(x1), ctl.frame_at(x0)) if before else (ctl.frame_at(x0), ctl.frame_at(x1))
        j0 = max(0, int(math.floor(abs(near - k.frame) / step)) - 1)
        j1 = int(math.ceil(abs(far - k.frame) / step)) + 1
        key = (ch.cid, before)
        ver = ctl.chan_ver.get(ch.cid)
        c = self._extrap_cache.get(key)
        if (c is None or c["ver"] != ver or ver is None or c["frame"] != k.frame or c["step"] != step
                or j0 < c["j0"] or j1 > c["j1"]):
            parm = hou_io.get_parm(ch.cid)
            if parm is None:
                return None
            margin = (j1 - j0) // 2 + 2                   # room for panning without resampling
            c0, c1 = max(0, j0 - margin), j1 + margin
            eps = 2.0 * hou_io.snap_margin()      # evalAtFrame snaps to the key value closer than this
            def sample(js):
                out = []
                for j in js:
                    f = k.frame + sgn * max(j * step, eps)
                    out.append((f, parm.evalAtFrame(f)))
                return out
            mode = ch.extrap_before if before else ch.extrap_after
            end_seg = ch.keys[0 if before else len(ch.keys) - 2].interp if len(ch.keys) > 1 else None
            try:
                pts = None
                if mode in ("hold", "extend", "slope") and end_seg != OTHER and c1 - c0 >= 16:
                    # hold / extend (Houdini's default) / slope: one straight line - 9 samples tell,
                    # instead of one every 2 px
                    few = sample(sorted({c0 + (c1 - c0) * i // 8 for i in range(9)}))
                    if len(self._straighten(few)) == 2:
                        pts = [few[0], few[-1]]
                if pts is None:
                    pts = self._straighten(sample(range(c0, c1 + 1)))
            except Exception:
                return None
            if c0 == 0:
                pts = self._straighten([(k.frame, k.value)] + pts)
            c = {"ver": ver, "frame": k.frame, "step": step, "j0": c0, "j1": c1,
                 "poly": QtGui.QPolygonF([QtCore.QPointF(f, v) for f, v in pts])}
            if len(self._extrap_cache) > max(400, 4 * len(ctl.channels)):    # (2 sides per curve)
                self._extrap_cache.clear()
            self._extrap_cache[key] = c
        return c["poly"]

    @staticmethod
    def _straighten(pts):
        """Drop the points inside straight runs of [(frame, value)] (hold and slope extrapolation:
        hundreds of samples on one line become its two ends - stroking them all was most of a paint)."""
        out = []
        for q in pts:
            if len(out) >= 2:
                a, b = out[-2], out[-1]
                dx = q[0] - a[0]
                if dx != 0.0:
                    on = a[1] + (q[1] - a[1]) * (b[0] - a[0]) / dx
                    if abs(b[1] - on) <= 1e-7 * (1.0 + abs(a[1]) + abs(q[1])):
                        out[-1] = q
                        continue
            out.append(q)
        return out

    def _paint_extrap_model(self, p, ch, before, w, path, T, pen, hq):
        """Model extrapolation (while dragging, or without Houdini): curve-space transforms of
        the curve itself for the cycle modes, straight lines otherwise."""
        ctl = self.ctl
        first, last = ch.keys[0], ch.keys[-1]
        span = last.frame - first.frame
        mode = ch.extrap_before if before else ch.extrap_after
        k = first if before else last
        f_lo, f_hi = ctl.frame_at(-10), ctl.frame_at(w + 10)
        if mode in ("cycle", "cycleoffset", "oscillate", "pingpong") and span > EPS:
            v_end = curve.loop_end_value(ch, before)
            dv = v_end - first.value
            yc = (first.value + v_end) / 2.0
            count = loops.cycles(ch, before)
            n_max = min(399, count) if count else 399
            n_range = range(-1, -n_max - 1, -1) if before else range(1, n_max + 1)
            if count:
                # after the last cycle: the value it ends on, held
                fe = first.frame - count * span if before else last.frame + count * span
                ve = curve.cycles_end_value(ch, before, count)
                f_end = f_lo if before else f_hi
                if (fe > f_end) if before else (fe < f_end):
                    self._stroke(p, QtGui.QPolygonF([QtCore.QPointF(fe, ve), QtCore.QPointF(f_end, ve)]), T, pen, hq)
            for n in n_range:
                a, b = first.frame + n * span, last.frame + n * span
                if b < f_lo or a > f_hi:
                    if (before and b < f_lo) or (not before and a > f_hi):
                        break
                    continue
                t = QtGui.QTransform()
                if mode == "pingpong" and n % 2:          # played backwards: x -> first + last - x
                    t.translate(first.frame + last.frame + n * span, 0.0)
                    t.scale(-1, 1)
                else:
                    t.translate(n * span, n * dv if mode == "cycleoffset" else 0.0)
                if mode == "oscillate" and n % 2:
                    t.translate(0, yc)
                    t.scale(1, -1)
                    t.translate(0, -yc)
                self._stroke(p, path, t * T, pen, hq)
        elif mode == "slope":
            s = curve.extrapolation_slope(ch, before)
            f_end = f_lo if before else f_hi
            self._stroke(p, QtGui.QPolygonF([QtCore.QPointF(k.frame, k.value),
                                             QtCore.QPointF(f_end, k.value + s * (f_end - k.frame))]), T, pen, hq)
        else:
            f_end = f_lo if before else f_hi
            self._stroke(p, QtGui.QPolygonF([QtCore.QPointF(k.frame, k.value), QtCore.QPointF(f_end, k.value)]),
                         T, pen, hq)

    def _paint_handles(self, p, ch):
        """Tangent handles of the selected keys (screen space; C4D: left = triangle, right = circle),
        batched per channel: all stems, all triangles, all circles."""
        ctl = self.ctl
        fr = ctl.sel_frames(ch.cid)
        if not fr:
            return
        r = theme.HANDLE_END / 2.0
        lo, hi = self.visible_range(ch, -200, self.width() + 200)
        stems, dots = [], []
        tris = QtGui.QPainterPath()
        budget = getattr(self, "_handle_budget", None)
        for i in range(max(0, lo - 3), min(len(ch.keys), hi + 3)):
            k = ch.keys[i]
            if frame_key(k.frame) not in fr:
                continue
            if budget is not None:
                if budget <= 0:
                    break
                budget = self._handle_budget = budget - 1
            hps = self.handle_points(ch, i)
            if not hps:
                continue
            kp = self.pt(k.frame, k.value, ch.cid)
            ap = self.pt(k.frame, k.arrive(), ch.cid) if k.in_value is not None else kp
            for side, hp in hps:
                stems.append(QtCore.QLineF(ap if side == "l" else kp, hp))
                if side == "l":
                    x, y = hp.x(), hp.y()
                    tris.moveTo(x, y - r - 0.5)
                    tris.lineTo(x + r + 0.5, y + r)
                    tris.lineTo(x - r - 0.5, y + r)
                    tris.closeSubpath()
                else:
                    dots.append(hp)
        if not stems:
            return
        col = theme.c(theme.HANDLE)
        p.setPen(QtGui.QPen(col, 1.0))
        p.drawLines(stems)
        if not tris.isEmpty():
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawPath(tris)
            p.setBrush(Qt.NoBrush)
        if dots:
            p.setPen(QtGui.QPen(col, 2.0 * r, Qt.SolidLine, Qt.RoundCap))     # round points = circles
            p.drawPoints(dots)

    # --------------------------------------------------------------------- navigation
    def zoom_at(self, pos, factor):
        self.ctl.zoom_time(pos.x(), factor)
        self.ctl.zoom_value(pos.y(), factor)

    def wheelEvent(self, ev):
        pos = event_pos(ev)
        d = ev.angleDelta()
        mods = ev.modifiers()
        if mods & Qt.ShiftModifier:
            # macOS turns Shift + mouse wheel into a horizontal scroll: take whichever axis moved
            self.ctl.pan(0, (d.y() if d.y() else d.x()) / 2.0)
            return
        if abs(d.x()) > abs(d.y()):
            self.ctl.pan(d.x() / 2.0)
            return
        factor = 1.0015 ** d.y()
        if mods & Qt.ControlModifier:
            self.ctl.zoom_value(pos.y(), factor)
        elif mods & Qt.AltModifier:
            self.ctl.zoom_time(pos.x(), factor)
        else:
            self.zoom_at(pos, factor)

    def pan_by(self, dx, dy):
        self.ctl.pan(dx, dy)

    def zoomdrag_by(self, origin, dx, dy):
        self.ctl.zoom_time(origin.x(), 1.01 ** dx)
        self.ctl.zoom_value(origin.y(), 1.01 ** (-dy))

    # --------------------------------------------------------------------- input
    def mousePressEvent(self, ev):
        pos = event_pos(ev)
        # macOS: Qt turns Control+click into a RIGHT click. Control+drag on a tangent handle is the
        # "keep slope" drag (as in Houdini's editor), not a context menu.
        if ev.button() == Qt.RightButton and ev.modifiers() & Qt.MetaModifier and self._press is None:
            h = self.hit(pos)
            if h and h[0] == "handle":
                self._press = {"pos": pos, "mods": ev.modifiers(), "hit": h, "dragging": False,
                               "button": Qt.RightButton}
                return
        if self.start_nav(ev):
            return
        if ev.button() != Qt.LeftButton:
            return
        ctl = self.ctl
        mods = ev.modifiers()
        h = self.hit(pos)
        self._press = {"pos": pos, "mods": mods, "hit": h, "dragging": False}
        if h and h[0] == "handle":
            return
        if h and h[0] == "key":
            _, cid, i = h
            f = ctl.channels[cid].keys[i].frame
            if not mods & Qt.ShiftModifier:
                self._anchor = (cid, f)                   # where a later Shift+click range starts
            if mods & Qt.ControlModifier:
                pass
            elif mods & Qt.ShiftModifier:
                # Shift+click adds to the selection; Shift+DRAG of an unselected key is a time-only
                # move of that key alone (resolved when the drag starts)
                self._press["shift_added"] = not ctl.is_selected(cid, f)
                ctl.select_keys([(cid, f)], "add")
            elif not ctl.is_selected(cid, f):
                ctl.select_keys([(cid, f)], "replace")
            return
        if not (mods & Qt.ControlModifier):
            self._box = (pos, pos)

    def mouseMoveEvent(self, ev):
        if self.nav_move(ev):
            return
        pr = self._press
        pos = event_pos(ev)
        if pr is None:
            h = self.hit(pos)
            self.setCursor(Qt.PointingHandCursor if h and h[0] in ("key", "handle") else Qt.ArrowCursor)
            return
        if self.lost_release(ev, pr.get("button", Qt.LeftButton)):
            self.mouseReleaseEvent(ev)
            return
        ctl = self.ctl
        if pr.get("mmb") is not None:
            self.mmb_move(pr, pos)             # middle-drag: the selected keys in time
            return
        if self._box is not None:
            self._box = (self._box[0], pos)
            self.update()
            return
        h = pr["hit"]
        if not h or h[0] not in ("key", "handle"):
            return
        if not pr["dragging"]:
            if (pos - pr["pos"]).manhattanLength() < DRAG_START:
                return
            # a handle drag edits the same-side tangent of every selected key (C4D), so all
            # channels with selected keys take part
            cids = sorted(set([h[1]] + ctl.selected_cids())) if h[0] == "handle" else None
            if h[0] == "handle" and not ctl.is_editable(h[1]):
                # a handle of a locked / read-only track: nothing to drag (the other selected keys
                # follow the grabbed handle, so they stay put too)
                self._press = None
                return
            if h[0] == "key" and pr.get("shift_added"):
                ctl.select_keys([(h[1], ctl.channels[h[1]].keys[h[2]].frame)], "replace")
            if h[0] == "key" and pr["mods"] & Qt.ControlModifier:
                # Cmd+drag duplicates (like C4D): the grabbed key joins the selection, copies move
                f = ctl.channels[h[1]].keys[h[2]].frame
                if not ctl.is_selected(h[1], f):
                    ctl.select_keys([(h[1], f)], "add")
                pr["copy"] = True
            if not ctl.begin_drag(cids):
                self._press = None
                return
            pr["dragging"] = True
            if h[0] == "handle":
                ch0 = ctl.channels[h[1]]
                k = ch0.keys[h[2]]
                pr["key"] = (k.frame, k.arrive() if h[3] == "l" else k.value)    # where the handle hangs
                pr["norm0"] = ops.handle_norm(ch0, h[2], h[3])
                pr["others"] = len(ctl.key_sel) > 1
        mods = ev.modifiers() | pr["mods"]
        if h[0] == "handle":
            _, cid, i, side = h
            kf, kv = pr["key"]
            dt = ctl.frame_at(pos.x()) - kf
            dv = ctl.from_disp(cid, ctl.value_at(pos.y())) - kv      # (real units)
            brk = bool(mods & Qt.ShiftModifier)
            # Control (as in Houdini's editor; Qt calls the Mac Control key Meta) or Cmd: keep the
            # slope, change only the length. Alt: keep the length. Shift: break the tangents.
            keep = ("slope" if mods & (Qt.ControlModifier | Qt.MetaModifier)
                    else ("length" if mods & Qt.AltModifier else None))

            n0 = pr.get("norm0")
            n1 = None
            if n0 is not None and pr.get("others"):
                # where the grabbed handle really ends up (clamping, keep modes), from the snapshot
                tmp = Channel(cid, [k.copy() for k in ctl.drag_snapshot(cid)])
                ops.set_handle(tmp, i, side, dt, dv, break_tangents=brk, keep=keep)
                n1 = ops.handle_norm(tmp, i, side)

            link = ctl.link_handles

            def fn(ch, fr, i=i):
                others = [j for j, k2 in enumerate(ch.keys) if frame_key(k2.frame) in fr
                          and not (ch.cid == cid and j == i)] if n1 is not None else []
                moved = others + ([i] if ch.cid == cid else [])
                old = {j: ((ch.keys[j].rt, ch.keys[j].rv) if side == "r" else (ch.keys[j].lt, ch.keys[j].lv))
                       for j in moved} if link else None
                if others:                    # every other selected key: same change of its easing
                    ops.follow_handle(ch, others, side, n0, n1, break_tangents=brk, keep=keep)
                if ch.cid == cid:
                    ops.set_handle(ch, i, side, dt, dv, break_tangents=brk, keep=keep)
                if link and moved:
                    # Link Handles: the handle at the other end of each segment mirrors the change
                    for j in moved:
                        ops.link_handle(ch, j, side, old[j], break_tangents=brk, keep=keep)
                    ops.update_auto(ch)
            ctl.drag_move(fn)
            k = ctl.channels[cid].keys[i]
            s = k.left_slope() if side == "l" else k.right_slope()
            self._label = (pos, "slope %.3g" % s)
            return
        if "snap_t" not in pr:
            snap = ctl.drag_snapshot(h[1])
            self.snap_setup(pr, snap[h[2]].frame if h[2] < len(snap) else ctl.frame_at(pr["pos"].x()))
        df = ctl.frame_at(pos.x()) - ctl.frame_at(pr["pos"].x())
        dv = ctl.value_at(pos.y()) - ctl.value_at(pr["pos"].y())
        # axis locks, read live so they can be pressed / released mid-drag:
        # Option(Alt) = value only (vertical), Shift = time only (horizontal)
        live = ev.modifiers()
        lock = ""
        if live & Qt.AltModifier and not live & Qt.ShiftModifier:
            df, lock = 0.0, "value only   "
            self._snap_at = None
        else:
            if live & Qt.ShiftModifier and not live & Qt.AltModifier:
                dv, lock = 0.0, "time only   "
            df, self._snap_at = self.snapped(pr, df)       # whole frames, or snapped (Enable Snap)
        # dv is in view units: each curve moves by its own share of it (Normalized View)
        if pr.get("copy"):
            ctl.drag_move(lambda ch, fr: ops.copy_keys_offset(ch, fr, df, dv / ctl.normalization(ch.cid)[1]))
        else:
            ctl.drag_move(lambda ch, fr: ops.move_keys(ch, fr, df, dv / ctl.normalization(ch.cid)[1]))
        dvr = dv / ctl.normalization(h[1])[1]
        snap = ctl.drag_snapshot(h[1])
        k0 = snap[h[2]] if h[2] < len(snap) else None
        where = ("   \u2192 f %g   v %.5g" % (round(k0.frame + df, 3), k0.value + dvr)) if k0 is not None else ""
        self._label = (pos, "%s%s%+g f   %+.4g%s%s" % ("copy " if pr.get("copy") else "", lock, round(df, 3), dvr,
                                                     where, "   snap" if self._snap_at is not None else ""))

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
        h = pr["hit"]
        if pr.get("mmb") is not None:
            self.mmb_release(pr)
            return
        if pr["dragging"]:
            ctl.end_drag("Edit Tangent" if h[0] == "handle" else "Copy Keys" if pr.get("copy") else "Move Keys")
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
            for cid in ctl.graph_cids():
                for k in ctl.channels[cid].keys:
                    if r.contains(self.pt(k.frame, k.value, cid)):
                        pairs.append((cid, k.frame))
            ctl.select_keys(pairs, mode)
            return
        if h and h[0] == "key":
            _, cid, i = h
            f = ctl.channels[cid].keys[i].frame
            if pr.get("dbl"):
                ctl.select_keys([(cid, f)], "replace")
                ctl.set_frame(f)
            elif pr["mods"] & Qt.ControlModifier:
                ctl.select_keys([(cid, f)], "toggle")
            elif pr["mods"] & Qt.ShiftModifier:
                # After Effects: Shift+click on a selected key deselects it, on another key selects
                # everything from the last clicked key to it (curves in between, frames in between)
                if not pr.get("shift_added"):
                    ctl.select_keys([(cid, f)], "remove")
                else:
                    ctl.select_keys(self._range_pairs(getattr(self, "_anchor", None), (cid, f)), "add")
            else:
                ctl.select_keys([(cid, f)], "replace")
            return
        if pr["mods"] & Qt.ControlModifier:
            frame = float(round(ctl.frame_at(pos.x())))
            if h and h[0] == "curve":
                ctl.insert_keys([h[1]], frame)
            else:
                cids = ctl.graph_cids()
                if len(cids) == 1:
                    ctl.insert_keys(cids, frame, ctl.from_disp(cids[0], ctl.value_at(pos.y())))

    def _range_pairs(self, a, b):
        """Keys between two clicked keys (curve id, frame): on the curves shown from one to the other
        (tree order), at the frames from one to the other."""
        ctl = self.ctl
        cids = ctl.graph_cids()
        if not a or a[0] not in cids or b[0] not in cids:
            return [b]
        i0, i1 = sorted((cids.index(a[0]), cids.index(b[0])))
        f0, f1 = sorted((a[1], b[1]))
        return [(c, k.frame) for c in cids[i0:i1 + 1] for k in ctl.channels[c].keys
                if f0 - 1e-6 <= k.frame <= f1 + 1e-6]

    def mouseDoubleClickEvent(self, ev):
        # Qt sends press, release, DOUBLE-CLICK, release: the double click is the second press
        # (a quick click-then-drag, a second pan stroke...). A double click on a key that doesn't
        # turn into a drag jumps to its frame on release.
        self.mousePressEvent(ev)
        if self._press is not None and ev.button() == Qt.LeftButton:
            self._press["dbl"] = True
