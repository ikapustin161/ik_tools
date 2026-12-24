"""Left hierarchy: Summary / object group / node / parameter group / channel rows."""

from ..qt import QtCore, QtGui, QtWidgets, Qt, event_pos
from . import theme


_NESTED = []


def _nested_pixmap():
    """Houdini's Object Merge icon (a node brought in from another network) redrawn in the line style
    of C4D's null: 64 px grid, 32 px pixmap shown at 16 px, gaps cut around the overlapping parts."""
    if _NESTED:
        return _NESTED[0]
    col = theme.c("#cfd8ff")
    img = QtGui.QImage(32, 32, QtGui.QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.scale(0.5, 0.5)
    pen = QtGui.QPen(col)
    pen.setWidthF(4)
    pen.setJoinStyle(Qt.MiterJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRect(QtCore.QRectF(6, 8, 30, 22))                  # the other network (behind)
    p.setCompositionMode(QtGui.QPainter.CompositionMode_Clear)
    p.setPen(Qt.NoPen)
    p.setBrush(QtGui.QColor(0, 0, 0))
    p.drawRect(QtCore.QRectF(14, 20, 48, 42))
    p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRect(QtCore.QRectF(20, 26, 36, 30))                # this network
    p.drawLine(QtCore.QPointF(20, 34), QtCore.QPointF(56, 34))
    arrow = QtGui.QPolygonF([QtCore.QPointF(32, 4), QtCore.QPointF(42, 4), QtCore.QPointF(42, 22),
                             QtCore.QPointF(50, 22), QtCore.QPointF(37, 38), QtCore.QPointF(24, 22),
                             QtCore.QPointF(32, 22)])
    p.setCompositionMode(QtGui.QPainter.CompositionMode_Clear)
    gap = QtGui.QPen(QtGui.QColor(0, 0, 0))
    gap.setWidthF(6)
    gap.setJoinStyle(Qt.MiterJoin)
    p.setPen(gap)
    p.setBrush(QtGui.QColor(0, 0, 0))
    p.drawPolygon(arrow)
    p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
    p.setPen(Qt.NoPen)
    p.setBrush(col)
    p.drawPolygon(arrow)
    p.end()
    pm = QtGui.QPixmap.fromImage(img)
    _NESTED.append(pm)
    return pm


class TreeView(QtWidgets.QWidget):
    def __init__(self, ctl, vscroll, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        self.ctl = ctl
        self.vscroll = vscroll
        self.setMinimumWidth(120)
        self.setMouseTracking(True)
        vscroll.valueChanged.connect(self.update)
        ctl.changed.connect(self.update)
        ctl.rows_changed.connect(self.update)
        self.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Expanding)
        self.menu_cb = None          # (rid, global pos): RMB on a row
        self.rows_cb = None          # (): the row selection was changed by a click (F-Curve frames it)
        self._rdrag = None           # a node / object group row being dragged to a new place
        self._rename = None          # inline editor renaming an object group

    def sizeHint(self):
        return QtCore.QSize(theme.TREE_W, 300)

    # --------------------------------------------------------------------- geometry
    def row_at(self, y):
        y = y - theme.RULER_H + self.vscroll.value()
        if y < 0:
            return None
        i = int(y // theme.ROW_H)
        return i if 0 <= i < len(self.ctl.rows) else None

    def row_y(self, i):
        return theme.RULER_H + i * theme.ROW_H - self.vscroll.value()

    def _expander_rect(self, row):
        x = 4 + row.depth * 13
        return QtCore.QRectF(x, (theme.ROW_H - 9) / 2.0, 9, 9)

    # --------------------------------------------------------------------- painting
    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, theme.c(theme.BG))
        rows = self.ctl.rows
        p.save()
        p.setClipRect(0, theme.RULER_H, w, h - theme.RULER_H)
        first = max(0, int(self.vscroll.value() // theme.ROW_H))
        last = min(len(rows), first + h // theme.ROW_H + 2)
        for i in range(first, last):
            row = rows[i]
            y = self.row_y(i)
            p.fillRect(QtCore.QRectF(0, y, w, theme.ROW_H), theme.c(theme.BG_ALT if i % 2 == 0 else theme.BG))
            p.save()
            p.translate(0, y)
            self._paint_row(p, row, i)
            p.restore()
        self._paint_lines(p, first, last)
        d = self._rdrag
        if d is not None and d.get("active") and d.get("into") is not None:
            pen = QtGui.QPen(theme.c(theme.SNAP))
            pen.setWidthF(1.5)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(QtCore.QRectF(1.5, self.row_y(d["into_i"]) + 0.75, w - 3, theme.ROW_H - 1.5))
        elif d is not None and d.get("active") and d.get("y") is not None:
            pen = QtGui.QPen(theme.c(theme.SNAP))
            pen.setWidthF(2.0)
            p.setPen(pen)
            x0 = 2 + 13 * d.get("depth", 0)
            p.drawLine(QtCore.QPointF(x0, d["y"]), QtCore.QPointF(w - 2, d["y"]))
        if not rows:
            p.setPen(theme.c(theme.TEXT_DIM))
            p.setFont(theme.font(12))
            p.drawText(QtCore.QRectF(10, theme.RULER_H + 8, w - 20, 60), Qt.TextWordWrap,
                       "Select animated nodes\n(Automatic mode)")
        p.restore()
        # header
        p.fillRect(0, 0, w, theme.RULER_H, theme.c(theme.BG))
        p.setPen(theme.c(theme.TEXT))
        p.setFont(theme.font(13, True))
        title = "Dope Sheet" if self.ctl.mode == "dope" else "F-Curve Mode"
        p.drawText(QtCore.QRectF(10, 0, w - 10, theme.RULER_NUM_H + theme.RULER_TICK_H + 2),
                   Qt.AlignLeft | Qt.AlignVCenter, title)
        p.setPen(theme.c(theme.RULER_SEP))
        p.drawLine(0, theme.RULER_H - 1, w, theme.RULER_H - 1)
        p.setPen(theme.c("#1c1c1c"))
        p.drawLine(w - 1, 0, w - 1, h)
        p.end()

    def _paint_row(self, p, row, i):
        ctl = self.ctl
        H = theme.ROW_H
        sel = row.rid in ctl.row_sel
        x = 4 + row.depth * 13
        # expander
        if row.expandable:
            r = self._expander_rect(row)
            pen = QtGui.QPen(theme.c("#9a9a9a"))
            pen.setWidthF(1.0)
            p.setPen(pen)
            p.setBrush(theme.c(theme.BG_ALT))
            p.drawRect(r.adjusted(0.5, 0.5, -0.5, -0.5))
            cy = r.center().y()
            p.drawLine(QtCore.QPointF(r.left() + 2.5, cy), QtCore.QPointF(r.right() - 2.5, cy))
            if not ctl.expanded.get(row.rid, True):
                cx = r.center().x()
                p.drawLine(QtCore.QPointF(cx, r.top() + 2.5), QtCore.QPointF(cx, r.bottom() - 2.5))
        tx = x + 13
        # icon
        if row.kind == "summary":
            self._folder(p, 6, H / 2.0, filled=True)
            tx = 26
        elif row.kind == "node":
            self._node_icon(p, tx + 1, H / 2.0, row.rid)
            tx += 20
        elif row.kind == "group":
            self._folder(p, tx + 1, H / 2.0, filled=False)
            tx += 20
        elif row.kind == "ogroup":
            self._group_icon(p, tx + 1, H / 2.0)
            tx += 20
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(theme.c("#6a6a6a"))
            tri = QtGui.QPolygonF([QtCore.QPointF(x + 1, H / 2.0 - 3), QtCore.QPointF(x + 5, H / 2.0),
                                   QtCore.QPointF(x + 1, H / 2.0 + 3)])
            p.drawPolygon(tri)
            tx = x + 9
        # label
        ch = ctl.channels.get(row.rid) if row.kind == "channel" else None
        if row.kind == "channel":
            color = theme.TEXT_SEL if sel else theme.TEXT
            f = theme.font(13, sel)
            if ch is not None and not ch.editable:
                color = theme.TEXT_DIM
        elif row.kind == "summary":
            color, f = theme.TEXT, theme.font(13)
        else:
            color, f = (theme.TEXT_SEL_DIM if sel else theme.TEXT), theme.font(13)
        p.setFont(f)
        p.setPen(theme.c(color))
        right = self.width() - 6
        fm = QtGui.QFontMetrics(f)
        p.drawText(QtCore.QRectF(tx, 0, right - tx, H), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(row.label, Qt.ElideRight, int(max(10, right - tx))))
        if row.kind == "summary":
            p.setPen(theme.c(theme.SUMMARY_LINE))
            p.drawLine(QtCore.QPointF(0, H - 0.5), QtCore.QPointF(self.width(), H - 0.5))

    def _paint_lines(self, p, first, last):
        """Hierarchy lines from a parent's expander down to its children."""
        rows = self.ctl.rows
        pen = QtGui.QPen(theme.c(theme.TREE_LINE))
        pen.setWidthF(1.0)
        p.setPen(pen)
        index = {r.rid: i for i, r in enumerate(rows)}
        last_child = {}
        for i, r in enumerate(rows):
            if r.parent is not None:
                last_child[r.parent] = i
        for prid, li in last_child.items():
            pi = index.get(prid)
            if pi is None:
                continue
            if li < first or pi > last:
                continue
            prow = rows[pi]
            cx = self._expander_rect(prow).center().x()
            y0 = self.row_y(pi) + theme.ROW_H / 2.0 + 5
            y1 = self.row_y(li) + theme.ROW_H / 2.0
            p.drawLine(QtCore.QPointF(cx, y0), QtCore.QPointF(cx, y1))
            for ci in range(pi + 1, li + 1):
                if rows[ci].parent == prid:
                    yy = self.row_y(ci) + theme.ROW_H / 2.0
                    x1 = 4 + rows[ci].depth * 13 - (0 if rows[ci].expandable else 1)
                    p.drawLine(QtCore.QPointF(cx, yy), QtCore.QPointF(x1, yy))

    def _folder(self, p, x, cy, filled):
        path = QtGui.QPainterPath()
        path.moveTo(x, cy - 4)
        path.lineTo(x + 5, cy - 4)
        path.lineTo(x + 6.5, cy - 2.5)
        path.lineTo(x + 13, cy - 2.5)
        path.lineTo(x + 13, cy + 5)
        path.lineTo(x, cy + 5)
        path.closeSubpath()
        pen = QtGui.QPen(theme.c("#e8e8e8"))
        pen.setWidthF(1.2)
        p.setPen(pen)
        p.setBrush(theme.c("#f4f4f4") if filled else Qt.NoBrush)
        p.drawPath(path)

    def _group_icon(self, p, x, cy):
        """Object group: a folder in the objects' colour, filled (the Summary's folder is white)."""
        path = QtGui.QPainterPath()
        path.moveTo(x, cy - 4.5)
        path.lineTo(x + 5, cy - 4.5)
        path.lineTo(x + 6.5, cy - 3)
        path.lineTo(x + 13, cy - 3)
        path.lineTo(x + 13, cy + 5)
        path.lineTo(x, cy + 5)
        path.closeSubpath()
        col = theme.c("#cfd8ff")
        pen = QtGui.QPen(col)
        pen.setWidthF(1.3)
        p.setPen(pen)
        fill = theme.c("#cfd8ff")
        fill.setAlpha(70)
        p.setBrush(fill)
        p.drawPath(path)
        p.drawLine(QtCore.QPointF(x + 0.5, cy - 0.5), QtCore.QPointF(x + 12.5, cy - 0.5))

    def _node_icon(self, p, x, cy, path=None):
        ic = kind = None
        if path is not None:
            try:
                kind = self.ctl.node_kind(path)
                ic = self.ctl.node_icon(path)
            except Exception:
                ic = None
        if kind == "camera":
            self._camera_icon(p, x - 1, cy - 8)
            return
        if kind == "nested":
            p.drawPixmap(QtCore.QRectF(x - 1, cy - 8, 16, 16), _nested_pixmap(), QtCore.QRectF(0, 0, 32, 32))
            return
        if ic is not None:
            ic.paint(p, QtCore.QRect(int(round(x - 1)), int(round(cy - 8)), 16, 16))
            return
        pen = QtGui.QPen(theme.c("#cfd8ff"))
        pen.setWidthF(1.3)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QtCore.QPointF(x + 2, cy - 5), QtCore.QPointF(x + 2, cy + 4))
        p.drawLine(QtCore.QPointF(x + 2, cy + 4), QtCore.QPointF(x + 7, cy + 4))
        p.setBrush(theme.c("#cfd8ff"))
        p.drawEllipse(QtCore.QPointF(x + 9, cy - 2), 3, 3)

    def _camera_icon(self, p, ox, oy):
        """C4D's camera icon (its 64 px grid, in a 16 px box at ox, oy), in the null's colour."""
        s = 0.25
        col = theme.c("#cfd8ff")
        pen = QtGui.QPen(col)
        pen.setWidthF(4 * s)
        pen.setJoinStyle(Qt.MiterJoin)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QtCore.QRectF(ox + 10 * s, oy + 28 * s, 28 * s, 19 * s), 2.5 * s, 2.5 * s)
        path = QtGui.QPainterPath()
        path.moveTo(ox + 12 * s, oy + 15.5 * s)
        path.lineTo(ox + 33.5 * s, oy + 15.5 * s)
        path.lineTo(ox + 33.5 * s, oy + 28 * s)
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(ox + 44 * s, oy + 31.5 * s), QtCore.QPointF(ox + 56 * s, oy + 25.5 * s),
                                       QtCore.QPointF(ox + 56 * s, oy + 49.5 * s), QtCore.QPointF(ox + 44 * s, oy + 43.5 * s)]))

    # --------------------------------------------------------------------- input
    def mousePressEvent(self, ev):
        pos = event_pos(ev)
        i = self.row_at(pos.y())
        if i is None:
            if ev.button() == Qt.LeftButton:
                self.ctl.select_rows([])
                if self.rows_cb:
                    self.rows_cb()
            return
        row = self.ctl.rows[i]
        ly = pos.y() - self.row_y(i)
        local = QtCore.QPointF(pos.x(), ly)
        if ev.button() == Qt.RightButton and self.menu_cb:
            gp = ev.globalPosition().toPoint() if hasattr(ev, "globalPosition") else ev.globalPos()
            self.menu_cb(row.rid, gp)
            return
        if ev.button() != Qt.LeftButton:
            return
        if row.expandable and self._expander_rect(row).adjusted(-3, -3, 3, 3).contains(local):
            self.ctl.toggle_expand(row.rid)
            return
        mods = ev.modifiers()
        ctl = self.ctl
        # a click on a row selects every key under it - object, group, parameter (Dope Sheet and
        # F-Curve), ready to be moved or scaled together. Like layers in After Effects: Shift+click
        # selects everything from the last clicked row to this one; Shift+click on a selected row
        # deselects it; Cmd+click toggles one row.
        if mods & Qt.ShiftModifier and not mods & Qt.ControlModifier:
            if row.rid in ctl.row_sel:
                ctl.select_rows([row.rid], "toggle")
                ctl.select_row_keys(row.rid, "remove")
            else:
                rids = [r.rid for r in ctl.rows]
                a = getattr(self, "_anchor", None)
                i0 = rids.index(a) if a in rids else i
                span = rids[min(i0, i):max(i0, i) + 1]
                ctl.select_rows(span, "add")
                ctl.select_rows_keys(span, "add")
            if self.rows_cb:
                self.rows_cb()
            return
        mode = "toggle" if mods & Qt.ControlModifier else "replace"
        self._anchor = row.rid
        ctl.select_rows([row.rid], mode)
        ctl.select_row_keys(row.rid, mode)
        if self.rows_cb:
            self.rows_cb()
        if row.kind in ("node", "ogroup") and mode == "replace":
            self._rdrag = {"rid": row.rid, "kind": row.kind, "y0": pos.y(), "active": False}

    # drag & drop of node rows: a new order of the objects (controller.move_node)
    def _drop_target(self, y, kind="node"):
        """Where a dragged row lands: {"y": insertion line, "before": node path or None (the end),
        "group": group id the node joins / None (out of groups), "depth"} or, a node over the middle
        of a group row, {"into": group id, "into_i": row index}. A group row only moves between
        top-level rows."""
        ctl = self.ctl
        rows = ctl.rows
        H = theme.ROW_H
        cands = []
        for i, r in enumerate(rows):
            top = self.row_y(i)
            if r.kind == "ogroup":
                if kind == "node" and top + H * 0.25 <= y <= top + H * 0.75:
                    return {"into": r.rid, "into_i": i}
                mem = ctl.group_members(r.rid)
                cands.append((top, mem[0] if mem else None, None, 0))
            elif r.kind == "node":
                if r.parent is None:
                    cands.append((top, r.rid, None, 0))
                elif kind == "node":
                    cands.append((top, r.rid, r.parent, r.depth))
        cands.append((self.row_y(len(rows)), None, None, 0))
        top, before, group, depth = min(cands, key=lambda c: abs(y - c[0]))
        return {"y": top, "before": before, "group": group, "depth": depth}

    def mouseMoveEvent(self, ev):
        d = self._rdrag
        if d is None:
            return
        if not (ev.buttons() & Qt.LeftButton):
            self._rdrag = None
            self.update()
            return
        y = event_pos(ev).y()
        if not d["active"] and abs(y - d["y0"]) < 5:
            return
        d["active"] = True
        for k in ("y", "before", "group", "depth", "into", "into_i"):
            d.pop(k, None)
        d.update(self._drop_target(y, d.get("kind", "node")))
        self.setCursor(Qt.ClosedHandCursor)
        self.update()

    def mouseReleaseEvent(self, ev):
        d, self._rdrag = self._rdrag, None
        self.setCursor(Qt.ArrowCursor)
        if d is not None and d.get("active"):
            if d.get("kind") == "ogroup":
                self.ctl.move_group(d["rid"], d.get("before"))
            elif d.get("into") is not None:
                self.ctl.move_node_into(d["rid"], d["into"])
            else:
                self.ctl.move_node(d["rid"], d.get("before"), d.get("group"))
        self.update()

    def mouseDoubleClickEvent(self, ev):
        i = self.row_at(event_pos(ev).y())
        if i is None:
            return
        row = self.ctl.rows[i]
        local = QtCore.QPointF(event_pos(ev).x(), event_pos(ev).y() - self.row_y(i))
        on_button = row.expandable and self._expander_rect(row).adjusted(-3, -3, 3, 3).contains(local)
        if on_button or ev.button() != Qt.LeftButton:
            # a quick second click on the expander is a second click, not "select the row's keys"
            # (Qt sends no second press, only this double click)
            self.mousePressEvent(ev)
            return
        if row.kind == "ogroup":
            self.start_rename(row.rid)          # double click on a group: rename it (like C4D)
            return
        # double click: every key of the row, like a click (tracks hidden with the eye stay out)
        self.ctl.select_row_keys(row.rid, "add" if ev.modifiers() & Qt.ShiftModifier else "replace")

    def start_rename(self, gid):
        """Inline editor over a group row: Enter / leaving the field renames, Esc cancels."""
        rows = self.ctl.rows
        i = next((k for k, r in enumerate(rows) if r.rid == gid), None)
        if i is None:
            return
        self.finish_rename(False)
        row = rows[i]
        x = 4 + row.depth * 13 + 13 + 20
        right = self.width() - 6
        ed = QtWidgets.QLineEdit(self)
        ed.setText(row.label)
        ed.selectAll()
        ed.setGeometry(int(x - 3), int(self.row_y(i)), int(max(60, right - x + 3)), int(theme.ROW_H))
        ed.setStyleSheet("QLineEdit { background: #1d1d1d; color: #e6e6e6; border: 1px solid %s; "
                         "padding: 0 2px; font-size: 13px; }" % theme.KEY_SEL)
        self._rename = (gid, ed)
        ed.editingFinished.connect(lambda: self.finish_rename(True))
        ed.installEventFilter(self)
        ed.show()
        ed.setFocus(Qt.OtherFocusReason)

    def finish_rename(self, commit=True):
        r, self._rename = self._rename, None
        if r is None:
            return
        gid, ed = r
        text = ed.text()
        ed.removeEventFilter(self)
        ed.hide()
        ed.deleteLater()
        if commit:
            self.ctl.rename_group(gid, text)
        self.setFocus(Qt.OtherFocusReason)

    def eventFilter(self, obj, ev):
        if self._rename is not None and obj is self._rename[1] and ev.type() == QtCore.QEvent.KeyPress \
                and ev.key() == Qt.Key_Escape:
            self.finish_rename(False)
            return True
        return False

    def wheelEvent(self, ev):
        self.vscroll.setValue(self.vscroll.value() - int(ev.angleDelta().y() / 4))
