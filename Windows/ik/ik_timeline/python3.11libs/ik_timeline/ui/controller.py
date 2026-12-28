"""
Controller: owns the displayed channels, rows, selection and view transform, performs edits
(always through Houdini undo) and listens to Houdini (keyframe changes, frame, selection).
Views only draw and translate mouse input into controller calls.
"""

import time
import uuid

from ..qt import QtCore, QtWidgets, Signal
from .. import hou_io
from ..core import curve, loops, ops
from ..core.model import EPS, LINEAR, MODE_HAUTO, OTHER, SPLINE, STEP, frame_key


class Row(object):
    __slots__ = ("kind", "rid", "depth", "label", "cids", "node_path", "expandable", "parent")

    def __init__(self, kind, rid, depth, label, cids, node_path=None, expandable=False, parent=None):
        self.kind, self.rid, self.depth, self.label = kind, rid, depth, label
        self.cids, self.node_path, self.expandable, self.parent = cids, node_path, expandable, parent


class Controller(QtCore.QObject):
    changed = Signal()             # keys, selection, flags, rows: views repaint, panel refreshes fields
    view_changed = Signal()        # pan / zoom only: views repaint, nothing else to recompute
    rows_changed = Signal()        # tree structure
    frame_changed = Signal(float)
    status = Signal(str)           # transient message
    mode_changed = Signal(str)
    reveal = Signal(str)           # scroll the tree to a node row (a node that just joined Show All)
    picked = Signal()              # rows were picked from Houdini's selection (the F-Curve frames them)

    def __init__(self, parent=None):
        QtCore.QObject.__init__(self, parent)
        self.mode = "dope"
        self.auto_mode = True
        self.show_all = False          # Show All Animated Nodes: the list follows the scene (_scan_all)
        self.node_ids = []         # session ids of shown nodes (survive renames)
        self.watch_extra = []      # selected-but-not-yet-animated nodes (auto mode) - watched for first keys
        self.nodes = []            # [(path, name, [(group_rid, label, [cid...])...])]
        self.channels = {}         # cid -> Channel
        self.order = []            # cids in display order
        self.order_index = {}
        self.ancestors = {}        # cid -> [rid...]
        self.rows = []
        self._user_order = None    # node paths in the user's order (drag & drop), saved with the scene
        self._groups = None        # object groups [{"id", "name", "members"}], saved with the scene
        self.expanded = {}
        self.hidden, self.solo, self.locked = set(), set(), set()
        self.row_sel = set()
        self._sel = {}             # key selection: cid -> frozenset(frame_key)
        self._sel_cache = {}       # derived views of the selection, valid for one sel_version
        self.sel_version = 0
        self.version = 0           # bumped on every `changed` (views cache their rendering on it)
        self.f0, self.ppf = 0.0, 6.0          # time view: frame at x=0, px per frame
        self.view_w = 0                        # width of the time views (set by the views)
        self.vtop, self.ppv = 10.0, 20.0      # value view: value at y=0, px per value unit
        self.normalized = False        # F-Curve Normalized View: every curve drawn between 0 and 1
        self._norm_cache = {}          # cid -> (channel version, offset, scale)
        self.frame = 1.0
        self.bookmarks = []
        self.ease_clip = []
        self.key_clip = None
        self.live_update = True
        self.snap = True               # Dope Sheet: dragged keys snap to keys / current frame / markers
        self.writer = hou_io.Writer()
        self._drag = None
        self._rows_from_keys = None    # rows picked by a Dope Sheet -> F-Curve switch (see _carry_selection)
        self.link_handles = False      # F-Curve: a dragged handle also moves the one at the other end of its segment
        self._framed_once = False
        self.view_touched = False      # user zoomed/panned since the last automatic framing
        self.reframe_pending = False   # other nodes were just shown: frame them if needed (panel)
        self.data_version = 0          # bumped whenever key data changes (invalidates view caches)
        self.chan_ver = {}             # cid -> version of that channel's data (per-channel view caches)
        self._cv = 0
        self.changed.connect(self._bump_version)      # first connection: runs before any view slot
        self._pending = set()       # (node session id, parm tuple name or None) touched by Houdini events
        self._reload_timer = QtCore.QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.setInterval(40)
        self._reload_timer.timeout.connect(self._refresh)
        self._sel_timer = QtCore.QTimer(self)
        self._sel_timer.setSingleShot(True)
        self._sel_timer.setInterval(30)
        self._sel_timer.timeout.connect(self.follow_selection)
        self._pick_timer = QtCore.QTimer(self)
        self._pick_timer.setSingleShot(True)
        self._pick_timer.setInterval(30)
        self._pick_timer.timeout.connect(self._pick_houdini_selection)
        self.scrubbing = False
        self._scrub_target = None
        self._live_timer = QtCore.QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.timeout.connect(self._live_tick)
        self._pace_timer = QtCore.QTimer(self)
        self._pace_timer.setSingleShot(True)
        self._pace_timer.timeout.connect(self._drag_flush)
        self.paint_cost = 0.0          # recent paint time of the active view during drags (s)
        self._scrub_timer = QtCore.QTimer(self)
        self._scrub_timer.setSingleShot(True)
        self._scrub_timer.setInterval(0)
        self._scrub_timer.timeout.connect(self._apply_scrub)
        # Houdini has no callback for FPS / frame range changes: a cheap 1 s poll keeps key frames
        # (Houdini stores keys in seconds) and the range shading / time limits in sync
        try:           # what the scene is like now (a change in the first second counts too)
            self._scene_seen = (hou_io.fps(), tuple(hou_io.global_range()))
        except Exception:
            self._scene_seen = None
        self._poll = QtCore.QTimer(self)
        self._poll.setInterval(1000)
        self._poll.timeout.connect(self._poll_scene)
        self._poll.start()
        # Show All Animated Nodes follows the scene (_scan_all): a node's first key shows it within ~0.5 s
        self._scan_timer = QtCore.QTimer(self)
        self._scan_timer.setInterval(400)
        self._scan_timer.timeout.connect(self._scan_tick)
        self._scan_timer.start()
        self.callbacks = hou_io.Callbacks(self._on_node_event, self._on_frame, self._on_selection, self._on_hip,
                                          self._on_bookmarks, self._on_range)

    # ------------------------------------------------------------------------ lifecycle / data
    def close(self):
        self._poll.stop()
        self._scan_timer.stop()
        self.callbacks.close()

    def _poll_scene(self):
        try:
            state = (hou_io.fps(), tuple(hou_io.global_range()))
        except Exception:
            return
        d = self._drag
        if d is not None:
            # a drag whose mouse release never arrived (a popup, Cmd+Tab...) and that has been idle
            # for a while with no button held: finish it like the release would have
            if time.time() - d.get("last", time.time()) > 3.0 and not QtWidgets.QApplication.mouseButtons():
                self.end_drag("Edit Keys")
            return                           # (a change seen now is handled after the drag)
        if getattr(self, "_loading", False):
            return                           # a scene is being loaded / cleared: not a change of ours
        prev, self._scene_seen = self._scene_seen, state
        if prev is None or prev == state:
            return
        if prev[0] != state[0]:
            # new FPS: Houdini keeps key times in seconds, so every key sits on another frame now -
            # the ones that were on whole frames go back onto whole frames
            self.fps_changed(prev[0], state[0])
            self.reload()
        else:
            self._clamp_time()
            self._loops_follow_scene()
            self.view_changed.emit()

    def _scan_tick(self):
        if self._drag is not None:
            return
        # the node order / object groups changed in the scene (undo, redo): show them
        seen = getattr(self, "_layout_seen", None)
        if seen is not None and not getattr(self, "_loading", False):
            try:
                now = hou_io.layout_raw()
            except Exception:
                now = seen
            if now != seen:
                self._read_layout()
                self.reload()
        if getattr(self, "show_all", False) and not self.auto_mode:
            self._scan_all()

    def _locked_cids(self):
        return {cid for cid in self.channels if self.channel_locked(cid)}

    def _loops_follow_scene(self):
        """The scene range changed: loop sentinels (just outside the range) move with it - scene-wide,
        without an undo step (they only follow the range)."""
        try:
            locked = self._locked_cids()
            with hou_io.no_undo():
                n = hou_io.update_loops([p for p in hou_io.animated_parms() if p.path() not in locked],
                                        writer=self.writer)
        except Exception as e:
            self.status.emit("Loops could not follow the scene range: %s" % e)
            return
        if n:
            self.reload()

    def fps_changed(self, old, new):
        """After an FPS change: keys of the whole scene that sat on whole frames at the old FPS are
        put back onto whole frames (one undo step; keys between frames on purpose keep their time)."""
        try:
            locked = self._locked_cids()          # tracks locked in the panel stay as they are
            with hou_io.undo_group("Keys onto Whole Frames (%g -> %g fps)" % (old, new)):
                parms = [p for p in hou_io.animated_parms() if p.path() not in locked]
                n_ch, n_keys = hou_io.keys_to_whole_frames(parms, old_fps=old, writer=self.writer)
                hou_io.update_loops(parms, writer=self.writer)      # loop sentinels: new range / FPS
        except Exception as e:
            self.status.emit("FPS %g -> %g: could not move the keys onto whole frames: %s" % (old, new, e))
            return
        if n_keys:
            self.status.emit("FPS %g -> %g: %d key(s) on %d track(s) moved onto whole frames (Cmd+Z undoes)"
                             % (old, new, n_keys, n_ch))

    def keys_to_whole_frames_scene(self):
        """Functions menu: every key of the scene onto its nearest whole frame (e.g. a scene whose
        FPS was changed before)."""
        if self._drag is not None:
            return
        try:
            locked = self._locked_cids()
            with hou_io.undo_group("Keys onto Whole Frames (whole scene)"):
                n_ch, n_keys = hou_io.keys_to_whole_frames([p for p in hou_io.animated_parms()
                                                            if p.path() not in locked], writer=self.writer)
        except Exception as e:
            self.status.emit("Keys onto Whole Frames failed: %s" % e)
            return self.reload()
        self.reload()
        self.status.emit("%d key(s) on %d track(s) moved onto whole frames" % (n_keys, n_ch) if n_keys
                         else "Every key is on a whole frame already")

    def _bump_version(self):
        self.version += 1

    def touch(self, cids):
        """Mark channels as changed (views rebuild only what depends on them)."""
        for cid in cids:
            self._cv += 1
            self.chan_ver[cid] = self._cv

    def node_kind(self, path):
        """Tree icon of a node row: "null", "geo", "camera", "light" or "nested" (cached until the next reload)."""
        c = getattr(self, "_kind_cache", None)
        if c is None or c[0] != self.data_version:
            c = self._kind_cache = (self.data_version, {})
        k = c[1].get(path)
        if k is None:
            k = c[1][path] = hou_io.node_kind(path)
        return k

    def node_icon(self, path):
        """Houdini's icon for a node row (QIcon) or None (the panel draws C4D's null)."""
        kind = self.node_kind(path)
        c = self.__dict__.setdefault("_icon_cache", {})
        if kind not in c:
            c[kind] = hou_io.kind_icon(kind)
        return c[kind]

    @property
    def node_paths(self):
        out = []
        for sid in self.node_ids:
            n = hou_io.node_by_session_id(sid)
            if n is not None:
                out.append(n.path())
        return out

    def _selection_ids(self):
        """(session ids of selected animated nodes, selected unanimated nodes)."""
        ids, extra = [], []
        for n in hou_io.selected_nodes():
            try:
                if any(hou_io.is_animated(p) for p in n.parms()):
                    ids.append(n.sessionId())
                else:
                    extra.append(n)
            except Exception:
                pass
        return ids, extra

    def follow_selection(self, force=False):
        if not self.auto_mode or self._drag is not None:
            return
        ids, extra = self._selection_ids()
        self.watch_extra = extra
        # the same nodes in another order are the same nodes (the panel keeps its own order)
        same = set(ids) == set(self.node_ids)
        if not same or force:
            if not same:
                self.row_sel.clear()
                # other nodes: frame them if the view was framed automatically or would show
                # none of their keys (see panel._on_changed)
                self.reframe_pending = True
            self.node_ids = ids
            self.reload()
        else:
            self._watch()

    def _refresh(self):
        """Debounced reaction to Houdini changes: re-read only the channels of the parm tuples that
        changed when possible (a value change on an unanimated parm - e.g. moving the object in
        the viewport - costs nothing); anything structural reloads everything."""
        pending, self._pending = self._pending, set()
        cids = self._pending_cids(pending)
        if cids is None:
            if self.auto_mode:
                self.follow_selection(force=True)
            else:
                self.reload()
        elif cids:
            self.reload_channels(cids)

    def _pending_cids(self, pending):
        """Shown channels touched by `pending` events, or None if a full reload is needed."""
        if not pending or any(sid is None or name is None for sid, name in pending):
            return None
        if self.auto_mode and set(self._selection_ids()[0]) != set(self.node_ids):
            return None
        by_tuple = {}
        for cid, ch in self.channels.items():
            n = hou_io.node(ch.node_path)
            if n is not None:
                by_tuple.setdefault((hou_io.session_id(n), ch.tuple_name), []).append(cid)
        out = []
        for sid, name in pending:
            n = hou_io.node_by_session_id(sid)
            if n is None:
                return None
            try:
                tup = n.parmTuple(name)
                # a component of the tuple that just got its first key (e.g. tx keyed while ty
                # is shown) is a new row: full reload
                if tup is not None and any(p.path() not in self.channels and p.keyframes() for p in tup):
                    return None
            except Exception:
                return None
            out.extend(by_tuple.get((sid, name), []))
        return out

    def _watch(self, nodes=None):
        if nodes is None:
            nodes = [n for n in (hou_io.node_by_session_id(s) for s in self.node_ids) if n is not None]
        extra = []
        for n in self.watch_extra:
            try:
                n.path()
                extra.append(n)
            except Exception:
                pass
        self.callbacks.watch(list(nodes) + extra)

    def set_nodes(self, paths, auto=False, show_all=False):
        self.auto_mode = auto
        self.show_all = show_all
        self.node_ids = [hou_io.session_id(n) for n in (hou_io.node(p) for p in paths) if n is not None]
        self.watch_extra = []
        self.reload()

    def show_all_animated(self):
        """Show All Animated Nodes - and keep it that way: a node that gets its first key (or loses
        its last one) joins (leaves) the list within a second (see _scan_all)."""
        t0 = time.time()
        paths = [n.path() for n in hou_io.all_animated_nodes()]
        end = time.time()
        self._next_scan = end + max(0.35, (end - t0) * 25.0)     # (this was a scan too)
        self.set_nodes(paths, auto=False, show_all=True)

    def _scan_all(self):
        """Show All mode (timer): the scene's animated nodes vs the shown ones. Cheap scans run about
        twice a second; a scene where a scan costs more runs it less often (at most 4% of the time)."""
        now = time.time()
        if now < getattr(self, "_next_scan", 0.0) or hou_io.is_playing() or self.scrubbing:
            return
        try:
            nodes = hou_io.all_animated_nodes()
        except Exception:
            return
        end = time.time()
        # the next scan after 25x what this one cost: at most ~4% of the time, however big the scene
        self._next_scan = end + max(0.35, (end - now) * 25.0)
        ids = [hou_io.session_id(n) for n in nodes]
        sids = set(ids)
        if sids != set(self.node_ids):
            keep = [s for s in self.node_ids if s in sids]
            kept = set(keep)
            new = [s for s in ids if s not in kept]
            self.node_ids = keep + new                  # new ones at the end
            self.reload()
            # the node the user is keying (selected in Houdini) scrolls into view
            try:
                sel = {n.sessionId() for n in hou_io.selected_nodes()}
            except Exception:
                sel = set()
            for sid in reversed(new):
                if sid in sel:
                    n = hou_io.node_by_session_id(sid)
                    if n is not None:
                        self.reveal.emit(n.path())
                    break

    # ------------------------------------------------------------------------ node order, object groups
    def _read_layout(self):
        self._user_order = hou_io.get_node_order()
        self._groups = hou_io.get_groups()
        self._layout_seen = hou_io.layout_raw()

    def user_order(self):
        """Node paths in the order the user dragged them to (saved with the scene)."""
        if self._user_order is None:
            self._read_layout()
        return self._user_order

    def groups(self):
        """Object groups of the tree: [{"id", "name", "members": [node paths]}] (saved with the scene)."""
        if self._groups is None:
            self._read_layout()
        return self._groups

    def _save_layout(self, label=None, order=None, groups=None):
        """Store the node order / groups in the scene (one undo step when labelled) and show them."""
        if order is not None and label:
            # the order on screen now may never have been stored (the selection's order): store it
            # first, outside undo, so that undoing this puts exactly it back
            try:
                with hou_io.no_undo():
                    hou_io.set_node_order(self._order_with([p for p, _, _ in self.nodes])[:2000])
            except Exception:
                pass
        if order is not None:
            self._user_order = list(order)[:2000]
        if groups is not None:
            self._groups = [g for g in groups if g["members"]]
        ctx = hou_io.undo_group(label) if label else hou_io.no_undo()
        try:
            with ctx:
                if order is not None:
                    hou_io.set_node_order(self._user_order)
                if groups is not None:
                    hou_io.set_groups(self._groups)
        except Exception as e:
            self.status.emit("Could not store the object order: %s" % e)
        self._layout_seen = hou_io.layout_raw()

    def _prune_groups(self):
        """Members whose node is gone (deleted) leave their group - a new node that happens to get the
        same name must not join it (no undo step: it follows the deletion)."""
        if getattr(self, "_loading", False) or not self.groups():
            return
        groups = [dict(g, members=[m for m in g["members"] if hou_io.node(m) is not None]) for g in self.groups()]
        if any(len(a["members"]) != len(b["members"]) for a, b in zip(groups, self.groups())):
            self._save_layout(groups=groups)

    def group_of(self, path):
        """Id of the object group a node belongs to (None: not grouped)."""
        for g in self.groups():
            if path in g["members"]:
                return g["id"]
        return None

    def group_name(self, gid):
        for g in self.groups():
            if g["id"] == gid:
                return g["name"]
        return None

    def group_members(self, gid):
        """Shown members of a group, in the tree's order."""
        mem = set(next((g["members"] for g in self.groups() if g["id"] == gid), ()))
        return [p for p, _, _ in self.nodes if p in mem]

    def selected_node_paths(self):
        """Object rows selected in the tree, in the tree's order."""
        return [p for p, _, _ in self.nodes if p in self.row_sel]

    def _order_with(self, new):
        """The full user order: the shown nodes as `new`, the rest (not shown now) after them."""
        return new + [p for p in self.user_order() if p not in new]

    def group_nodes(self, paths):
        """RMB > Group: the objects become a group ("Group 01", "Group 02"...) placed where the first
        of them is; an object in another group moves to the new one."""
        shown = [p for p, _, _ in self.nodes]
        paths = [p for p in shown if p in set(paths)]
        if len(paths) < 2:
            self.status.emit("Select two or more objects to group")
            return None
        groups = [dict(g, members=[m for m in g["members"] if m not in paths]) for g in self.groups()]
        names = {g["name"] for g in groups}
        n = 1
        while "Group %02d" % n in names:
            n += 1
        # an id never used before: flags (eye / solo / lock / expanded) of an old group never carry over
        gid = "grp:" + uuid.uuid4().hex[:10]
        groups.append({"id": gid, "name": "Group %02d" % n, "members": list(paths)})
        # the members next to each other, where the first one was
        rest = [p for p in shown if p not in paths]
        at = shown.index(paths[0])
        before = next((p for p in shown[at:] if p not in paths), None)
        new = rest[:rest.index(before)] + paths + rest[rest.index(before):] if before else rest + paths
        self._save_layout("Group Objects", order=self._order_with(new), groups=groups)
        self.row_sel = {gid}
        self.reload()
        return gid

    def ungroup(self, gid):
        groups = [g for g in self.groups() if g["id"] != gid]
        if len(groups) == len(self.groups()):
            return
        self._save_layout("Ungroup Objects", groups=groups)
        self.row_sel.discard(gid)
        self.reload()

    def rename_group(self, gid, name):
        name = (name or "").strip()
        if not name or self.group_name(gid) in (None, name):
            return
        groups = [dict(g, name=name) if g["id"] == gid else dict(g) for g in self.groups()]
        self._save_layout("Rename Group", groups=groups)
        self.rebuild_rows()
        self.changed.emit()

    def remove_from_group(self, path):
        gid = self.group_of(path)
        if gid is None:
            return
        # it goes right after its group
        shown = [p for p, _, _ in self.nodes]
        mem = self.group_members(gid)
        new = [p for p in shown if p != path]
        last = [p for p in mem if p != path]
        at = new.index(last[-1]) + 1 if last else len(new)
        new.insert(at, path)
        groups = [dict(g, members=[m for m in g["members"] if m != path]) for g in self.groups()]
        self._save_layout("Remove from Group", order=self._order_with(new), groups=groups)
        self.reload()

    def move_node(self, path, before=None, group="keep"):
        """Drag & drop in the tree: node `path` goes right before node `before` (None: to the end).
        group: "keep" its group, None out of any group, or the id of the group it joins."""
        shown = [p for p, _, _ in self.nodes]
        if path not in shown:
            return
        if before == path:
            # "right before itself" (e.g. the top of its own group's row): it stays where it is,
            # only its group changes
            i = shown.index(path)
            before = shown[i + 1] if i + 1 < len(shown) else None
        new = [p for p in shown if p != path]
        new.insert(new.index(before) if before in new else len(new), path)
        if group != "keep" and group == self.group_of(path):
            group = "keep"
        if new == shown and group == "keep":
            return                       # dropped where it was: no undo step, no reload
        groups = None
        if group != "keep":
            groups = [dict(g, members=[m for m in g["members"] if m != path]) for g in self.groups()]
            for g in groups:
                if g["id"] == group:
                    g["members"].append(path)
        self._save_layout("Reorder Objects", order=self._order_with(new), groups=groups)
        self.reload()

    def move_node_into(self, path, gid):
        """Dropped onto a group row: the node becomes the group's last member."""
        mem = [p for p in self.group_members(gid) if p != path]
        shown = [p for p, _, _ in self.nodes]
        if not mem or path not in shown:
            return None               # (its own group, with nothing else in it: nothing to do)
        after = shown.index(mem[-1]) + 1
        before = next((p for p in shown[after:] if p != path), None)
        self.move_node(path, before, gid)

    def move_group(self, gid, before=None):
        """Drag & drop of a group row: its members move together, right before node `before`."""
        mem = self.group_members(gid)
        if not mem or before in mem:
            return
        shown = [p for p, _, _ in self.nodes]
        rest = [p for p in shown if p not in mem]
        at = rest.index(before) if before in rest else len(rest)
        new = rest[:at] + mem + rest[at:]
        if new == shown:
            return
        self._save_layout("Reorder Objects", order=self._order_with(new))
        self.reload()

    def select_rows_keys(self, rids, mode="add"):
        """Every key under several tree rows at once (Shift+click range in the tree)."""
        pairs = {(cid, k.frame) for rid in rids for cid in self.rid_cids(rid) if self.channel_visible(cid)
                 for k in self.channels[cid].keys}
        if pairs or mode == "replace":
            self.select_keys(sorted(pairs), mode)

    def select_row_keys(self, rid, mode="replace"):
        """A click on a tree row (object, group, parameter): every key under it (visible tracks) -
        Dope Sheet and F-Curve. Shift adds, Cmd toggles with the row."""
        pairs = [(cid, k.frame) for cid in self.rid_cids(rid) if self.channel_visible(cid)
                 for k in self.channels[cid].keys]
        if mode == "toggle":
            mode = "add" if rid in self.row_sel else "remove"
        if mode == "replace" or pairs:
            self.select_keys(pairs, mode)

    def reload(self):
        nodes = [n for n in (hou_io.node_by_session_id(s) for s in self.node_ids) if n is not None]
        # renamed nodes first: the order, the groups and the flags are keyed by path
        self._follow_renames({hou_io.session_id(n): n.path() for n in nodes})
        self._prune_groups()
        rank = {p: i for i, p in enumerate(self.user_order())}
        if rank:                         # nodes the user ordered first, in that order; the rest after
            nodes = [n for _, _, n in sorted((rank.get(n.path(), len(rank)), i, n) for i, n in enumerate(nodes))]
        # a group's members together, where its first one is (as the tree draws them): self.nodes is
        # then the order on screen, which drag & drop and Remove from Group work with
        gof = {m: g["id"] for g in self.groups() for m in g["members"]}
        if gof:
            out, done = [], set()
            for n in nodes:
                g = gof.get(n.path())
                if g is None:
                    out.append(n)
                elif g not in done:
                    done.add(g)
                    out.extend(m for m in nodes if gof.get(m.path()) == g)
            nodes = out
        self.node_ids = [hou_io.session_id(n) for n in nodes]
        try:
            data = hou_io.collect(nodes)
        except Exception as e:
            data = []
            self.status.emit("Could not read animation: %s" % e)
        self.nodes, self.channels, self.order, self.ancestors = [], {}, [], {}
        for node, groups in data:
            og = gof.get(node.path())
            gl = []
            for tup, chs in groups:
                try:
                    glabel = tup.parmTemplate().label()
                except Exception:
                    glabel = tup.name()
                gid = node.path() + "::" + tup.name()
                cids = []
                for ch in chs:
                    self.channels[ch.cid] = ch
                    self.order.append(ch.cid)
                    self.ancestors[ch.cid] = [node.path(), gid] + ([og] if og else []) + ["summary"]
                    cids.append(ch.cid)
                gl.append((gid, glabel, cids))
            self.nodes.append((node.path(), node.name(), gl))
        self.order_index = {cid: i for i, cid in enumerate(self.order)}
        self._index_rids()
        self.chan_ver = {}
        self.touch(self.channels)
        self._filter_selection(self.channels)
        self._watch(nodes)
        self.bookmarks = hou_io.bookmarks()
        try:
            self.frame = hou_io.current_frame()
        except Exception:
            pass
        self.data_version += 1
        self.rebuild_rows()
        self._repair_loops(self.channels.values())
        self.changed.emit()

    def _follow_renames(self, paths):
        """Row flags (eye / solo / lock / expanded), the tree and key selection are keyed by path:
        carry them over when a shown node (or a network above it) got renamed."""
        old, self._sid_paths = getattr(self, "_sid_paths", {}), paths
        moved = [(old[s], p) for s, p in paths.items() if s in old and old[s] != p]
        if not moved:
            return
        moved.sort(key=lambda m: -len(m[0]))

        def remap(rid):
            for a, b in moved:
                if rid == a or rid.startswith(a + "/") or rid.startswith(a + "::"):
                    return b + rid[len(a):]
            return rid
        for s in (self.hidden, self.solo, self.locked, self.row_sel):
            new = {remap(r) for r in s}
            s.clear()
            s.update(new)
        self.expanded = {remap(r): v for r, v in self.expanded.items()}
        self._set_sel({remap(c): fr for c, fr in self._sel.items()})
        if self._user_order or self._groups:
            self._save_layout(order=[remap(p) for p in self.user_order()],
                              groups=[dict(g, members=[remap(m) for m in g["members"]]) for g in self.groups()])

    def _repair_loops(self, chans):
        """Loops stored in Houdini (sentinel key + expression, core/loops.py) that no longer match
        their keys - keys changed outside the panel (Houdini's own editor, Set Key...) - are brought up
        to date right away, without an undo step: the repair only follows the keys, so it is right
        after an undo too (and simply happens again)."""
        stale = [ch for ch in chans if getattr(ch, "loop_stale", False) and ch.editable]
        if not stale or self._drag is not None:
            return
        try:
            with hou_io.no_undo():
                self.writer.write(stale)
        except Exception as e:
            self.status.emit("Loop update failed: %s" % e)
        for ch in stale:
            ch.loop_stale = False

    def reload_channels(self, cids, after_write=False):
        """Re-read only these channels (after our own edit, or a Houdini change limited to them).
        Falls back to a full reload when the set of animated channels changed.
        after_write: channels we just wrote are exact already unless Houdini computes part of them
        (auto-slope keys, unmodelled segment functions) - only those are read back."""
        fresh = {}
        for cid in cids:
            ch = self.channels.get(cid)
            parm = hou_io.get_parm(cid)
            if cid not in self.channels or parm is None:
                return self.reload()
            if after_write and ch.keys and not ch.samples and not any(
                    k.mode == MODE_HAUTO or k.interp == OTHER for k in ch.keys):
                fresh[cid] = ch
                continue
            try:
                kfs = parm.keyframes()
                if not kfs:
                    return self.reload()          # channel lost its last key: rows change
                fresh[cid] = hou_io.read_channel(parm, hou_io.auto_frames_for(parm.node(), parm.name()), kfs)
            except Exception:
                return self.reload()
        self.channels.update(fresh)
        self.touch(fresh)
        self._filter_selection(fresh)
        if not after_write:
            self._repair_loops(fresh.values())
        self.data_version += 1
        self.changed.emit()

    def _filter_selection(self, chans):
        """Drop selected frames that no longer exist in `chans` (all channels on a full reload)."""
        full = chans is self.channels
        sel = {}
        for cid, fr in self._sel.items():
            if cid in chans:
                sel[cid] = fr & {frame_key(k.frame) for k in chans[cid].keys}
            elif not full:
                sel[cid] = fr
        self._set_sel(sel)

    def rebuild_rows(self):
        """Summary, then objects - an object group ("ogroup" row) where its first shown member is,
        holding its members - each object with its parameter groups and channels."""
        rows = []
        if self.mode == "dope":
            rows.append(Row("summary", "summary", 0, "Summary", list(self.order)))
        gof = {m: g for g in self.groups() for m in g["members"]}
        done = set()
        for path, name, groups in self.nodes:
            g = gof.get(path)
            if g is None:
                self._node_rows(rows, path, name, groups, 0, None)
                continue
            if g["id"] in done:
                continue
            done.add(g["id"])
            mem = [(p, n, gs) for p, n, gs in self.nodes if gof.get(p) is g]
            allc = [cid for _, _, gs in mem for grp in gs for cid in grp[2]]
            rows.append(Row("ogroup", g["id"], 0, g["name"], allc, None, True))
            if self.expanded.get(g["id"], True):
                for p, n, gs in mem:
                    self._node_rows(rows, p, n, gs, 1, g["id"])
        self.rows = rows
        self.rows_changed.emit()

    def _node_rows(self, rows, path, name, groups, d, parent):
        allc = [cid for g in groups for cid in g[2]]
        rows.append(Row("node", path, d, name, allc, path, True, parent=parent))
        if not self.expanded.get(path, True):
            return
        for gid, glabel, cids in groups:
            if self.mode == "dope" and len(cids) > 1:
                rows.append(Row("group", gid, d + 1, glabel, cids, path, True, parent=path))
                if not self.expanded.get(gid, True):
                    continue
                for cid in cids:
                    rows.append(Row("channel", cid, d + 2, self.channels[cid].label, [cid], path, parent=gid))
            else:
                for cid in cids:
                    rows.append(Row("channel", cid, d + 1, self.channels[cid].label, [cid], path, parent=path))

    def set_mode(self, mode):
        if mode == self.mode:
            self.mode_changed.emit(mode)      # keeps toolbar/menu check states in sync
            return
        self.mode = mode
        self._carry_selection()
        self.rebuild_rows()
        self.mode_changed.emit(mode)
        self.changed.emit()

    def _carry_selection(self):
        """Dope Sheet <-> F-Curve: go on working with what is selected, without selecting it again.
        To the F-Curve: the curves of the selected keys are the ones shown (their rows become the
        picked ones) - also when another object is still picked in the tree from before: a click on a
        tree row selects exactly the keys under it, so keys that don't match the picked rows were
        selected after them and are what the user is working on. No keys selected: the picked rows.
        Back in the Dope Sheet the rows picked before come back. Parameter rows (Translate) exist
        only in the Dope Sheet: they turn into their curve rows and back, so the tree keeps showing
        what is picked."""
        rs = set(self.row_sel)
        groups = {gid: cids for _, _, gl in self.nodes for gid, _, cids in gl if len(cids) > 1}
        auto = getattr(self, "_rows_from_keys", None)
        self._rows_from_keys = None
        if self.mode == "fcurve":
            before = frozenset(rs)
            for gid in [r for r in rs if r in groups]:
                rs.discard(gid)
                rs.update(groups[gid])
            vis = [cid for cid in self.order if self.channel_visible(cid)]
            keyed = {cid for cid in vis if cid in self._sel}
            if keyed:
                under = set()
                for rid in rs:
                    under.update(self.rid_cids(rid))
                if keyed != under & set(vis):
                    rs = set() if len(keyed) == len(vis) else keyed      # (keys on every curve: every curve)
                    self._rows_from_keys = (frozenset(rs), before)
        else:
            if auto is not None and rs == auto[0]:
                # rows the switch itself picked: back to the ones picked before it
                rs = {r for r in auto[1] if self.rid_cids(r)}
            for gid, cids in groups.items():
                if all(c in rs for c in cids):
                    rs.difference_update(cids)
                    rs.add(gid)
        self.row_sel = rs

    # ------------------------------------------------------------------------ Houdini events
    def _on_node_event(self, kw):
        et = str(kw.get("event_type", ""))
        if self.writer.active:
            return
        if self._drag is not None:
            # changes of the dragged parameters during a drag are our own; a node deleted or renamed
            # meanwhile, or a key set in Houdini on another parameter (e.g. while a drag whose mouse
            # release got lost is still on), is remembered and handled when the drag ends
            if "BeingDeleted" in et or "NameChanged" in et:
                self._pending.add((None, None))
                return
            tup, node = kw.get("parm_tuple"), kw.get("node")
            try:
                if tup is not None and node is not None and "ParmTuple" in et and \
                        not any(p.path() in self._drag["snap"] for p in tup):
                    self._pending.add((node.sessionId(), tup.name()))
            except Exception:
                pass
            return
        tup = kw.get("parm_tuple")
        node = kw.get("node")
        try:
            sid = node.sessionId() if node is not None else None
            name = tup.name() if tup is not None and "ParmTuple" in et else None
        except Exception:
            sid = name = None
        self._pending.add((sid, name))
        self._reload_timer.start()

    def _on_range(self):
        """Houdini's scene or preview range changed (its playbar, a script): show it at once. What
        follows from a new scene range (time limits, loop sentinels) is done by the 1 s poll."""
        self.view_changed.emit()

    def _on_frame(self, frame):
        if self.scrubbing:          # our own setFrame echoing back (maybe an older frame): the ruler leads
            return
        if frame != self.frame:
            self.frame = frame
            self.frame_changed.emit(frame)

    def _on_selection(self):
        if time.time() < getattr(self, "_ignore_sel_until", 0.0):
            return                # our own Go to Object: the panel keeps what it shows
        if self.auto_mode:
            self._sel_timer.start()
        else:
            self._pick_timer.start()

    def _pick_houdini_selection(self):
        """Show All (or a pinned list): nodes selected in Houdini - the Network Editor, the viewport -
        that are in the list (they have keys) are picked in the tree like a click on their rows: their
        keys selected, the tree scrolled to the first one. A selection without such nodes leaves the
        panel as it is."""
        if self.auto_mode or self._drag is not None or self.scrubbing:
            return
        try:
            sel = {n.path() for n in hou_io.selected_nodes()}
        except Exception:
            return
        picked = [p for p, _, _ in self.nodes if p in sel]
        if not picked:
            return
        opened = False
        for p in picked:                      # a folded object group opens, so the node's row is there
            gid = self.group_of(p)
            if gid is not None and not self.expanded.get(gid, True):
                self.expanded[gid] = True
                opened = True
        if opened:
            self.rebuild_rows()
        self.select_rows(picked)
        self.select_rows_keys(picked, "replace")
        self.reveal.emit(picked[0])
        self.picked.emit()

    def row_target(self, rid):
        """(node path, parameter name or None) a tree row stands for."""
        ch = self.channels.get(rid)
        if ch is not None:
            return ch.node_path, ch.parm_name
        cids = self.rid_cids(rid)
        if not cids or rid == "summary" or rid.startswith("grp:"):
            return None, None
        ch = self.channels.get(cids[0])
        return (ch.node_path, ch.parm_name) if ch is not None else (None, None)

    def go_to_object(self, rid):
        """RMB > Go to Object: Houdini's Network Editor shows the node (selected, current, framed)
        and the Parameter Editor scrolls to the animated parameter. In automatic mode the panel keeps
        showing what it showed (the selection change is ours)."""
        path, pname = self.row_target(rid)
        if path is None:
            return
        self._ignore_sel_until = time.time() + 1.0
        try:
            ok = hou_io.show_node(path)
        except Exception as e:
            self.status.emit("Go to Object failed: %s" % e)
            return
        if not ok:
            self.status.emit("Go to Object: %s is gone" % path)
            return
        if pname:
            # after Houdini has switched the Parameter Editor to the node
            QtCore.QTimer.singleShot(150, lambda: hou_io.show_parm(path, pname))
        self.status.emit("%s%s" % (path, (" : " + pname) if pname else ""))

    def _on_hip(self, event_type):
        name = str(event_type)
        if "BeforeLoad" in name or "BeforeClear" in name or "AfterLoad" in name or "AfterClear" in name:
            # a drag still open (its release lost) must never write into another scene
            self._abandon_drag()
        if "Before" in name and ("Load" in name or "Clear" in name or "Merge" in name):
            self._loading = True             # the FPS poll waits for the After event
        elif "After" in name:
            self._loading = False
        if "AfterLoad" in name or "AfterClear" in name:
            self._user_order = self._groups = None     # the new scene's node order and groups
            for s in (self.hidden, self.solo, self.locked, self.row_sel):     # the old scene's groups
                s.difference_update([r for r in s if r.startswith("grp:")])
            self.expanded = {r: v for r, v in self.expanded.items() if not r.startswith("grp:")}
        if "AfterLoad" in name or "AfterClear" in name or "AfterMerge" in name:
            # another scene (or merged content): its FPS is not an FPS change to act on
            try:
                self._scene_seen = (hou_io.fps(), tuple(hou_io.global_range()))
            except Exception:
                pass
        if "AfterLoad" in name or "AfterClear" in name:
            self.node_ids = []
            self.watch_extra = []
            self._set_sel({})
            self.row_sel.clear()
            self._framed_once = False
            QtCore.QTimer.singleShot(0, self._after_scene)
        elif "AfterMerge" in name:
            # the shown nodes are still there: keep them, but re-read (merged nodes may be selected)
            QtCore.QTimer.singleShot(0, self._after_scene)

    def _after_scene(self):
        """Another scene (or merged content): show what the mode says - right away, also in Show All."""
        if self.auto_mode:
            self.follow_selection(force=True)
        elif self.show_all:
            self.show_all_animated()
        else:
            self.reload()

    def _abandon_drag(self):
        """Forget an open drag without writing anything (the scene it belonged to is gone)."""
        if self._drag is None:
            return
        self._pace_timer.stop()
        self._live_timer.stop()
        self._drag = None
        self.status.emit("Drag abandoned: the scene changed")

    def _on_bookmarks(self):
        self.bookmarks = hou_io.bookmarks()
        self.changed.emit()

    # ------------------------------------------------------------------------ visibility
    def rid_hidden(self, rid):
        return rid in self.hidden

    def _index_rids(self):
        """rid -> channels for every tree row that exists in either mode (nodes, parameter groups,
        channels, Summary): the Dope Sheet's group rows don't exist in F-Curve mode."""
        m = {"summary": list(self.order)}
        gof = {mm: g["id"] for g in self.groups() for mm in g["members"]}
        for path, name, groups in self.nodes:
            m[path] = [cid for g in groups for cid in g[2]]
            if path in gof:
                m.setdefault(gof[path], []).extend(m[path])
            for gid, glabel, cids in groups:
                m[gid] = list(cids)
                for cid in cids:
                    m[cid] = [cid]
        self._rid_cids = m

    def rid_cids(self, rid):
        return getattr(self, "_rid_cids", {}).get(rid, [])

    def active_solo(self):
        """Solo flags of rows that are shown now (a solo left on a node that is no longer shown
        would otherwise hide everything, with no solo button on screen to turn it off)."""
        known = getattr(self, "_rid_cids", {})
        key = (id(known), frozenset(self.solo))
        c = getattr(self, "_solo_cache", None)
        if c is None or c[0] != key:
            c = self._solo_cache = (key, frozenset(r for r in self.solo if r in known))
        return c[1]

    def channel_visible(self, cid):
        chain = [cid] + self.ancestors.get(cid, [])
        if any(r in self.hidden for r in chain):
            return False
        solo = self.active_solo() if self.solo else None
        if solo:
            return any(r in solo for r in chain) or "summary" in solo
        return True

    def channel_locked(self, cid):
        chain = [cid] + self.ancestors.get(cid, [])
        return any(r in self.locked for r in chain)

    def graph_cids(self):
        """Curves shown in F-Curve mode: visible ones, restricted to the tree selection if any."""
        vis = [cid for cid in self.order if self.channel_visible(cid)]
        if not self.row_sel:
            return vis
        chosen = set()
        for rid in self.row_sel:
            chosen.update(self.rid_cids(rid))
        sub = [cid for cid in vis if cid in chosen]
        return sub or vis

    def edit_scope(self):
        """Channels whose selected keys take part in edits: in F-Curve mode only the curves on
        screen (keys selected in the Dope Sheet on other tracks stay selected, untouched)."""
        if self.mode != "fcurve":
            return None
        key = (self.version, self.sel_version)
        c = getattr(self, "_scope_cache", None)
        if c is None or c[0] != key:
            c = self._scope_cache = (key, frozenset(self.graph_cids()))
        return c[1]

    def toggle_flag(self, rid, which):
        s = {"eye": self.hidden, "solo": self.solo, "lock": self.locked}[which]
        if rid in s:
            s.discard(rid)
        else:
            s.add(rid)
        self.changed.emit()

    def toggle_expand(self, rid):
        self.expanded[rid] = not self.expanded.get(rid, True)
        self.rebuild_rows()
        self.changed.emit()

    def select_rows(self, rids, mode="replace"):
        rids = set(rids)
        if mode == "replace":
            self.row_sel = rids
        elif mode == "add":
            self.row_sel |= rids
        elif mode == "toggle":
            self.row_sel ^= rids
        self.changed.emit()

    # ------------------------------------------------------------------------ key selection
    # stored per channel (cid -> frozenset of frame keys): every query is per channel, so this
    # avoids scanning the whole selection for each channel (quadratic on big selections)
    @property
    def key_sel(self):
        """The selection as a set of (cid, frame_key) pairs (built on demand, cached)."""
        c = self._sel_cached("pairs")
        if c is None:
            c = self._sel_cache["pairs"] = frozenset((cid, f) for cid, fr in self._sel.items() for f in fr)
        return c

    @key_sel.setter
    def key_sel(self, pairs):
        sel = {}
        for cid, f in pairs:
            sel.setdefault(cid, set()).add(f)
        self._set_sel({cid: frozenset(fr) for cid, fr in sel.items()})

    def _set_sel(self, sel):
        self._sel = {cid: fr for cid, fr in sel.items() if fr}
        self.sel_version += 1
        self._sel_cache = {"v": self.sel_version}

    def _sel_cached(self, name):
        return self._sel_cache.get(name) if self._sel_cache.get("v") == self.sel_version else None

    def set_channel_selection(self, cid, frames):
        """Replace the selected frames of one channel."""
        sel = dict(self._sel)
        sel[cid] = frozenset(frames)
        self._set_sel(sel)

    def is_selected(self, cid, frame):
        return frame_key(frame) in self._sel.get(cid, ())

    def guard_selection(self, seconds=1.5):
        """A Frame / Value field was just committed by clicking somewhere else: if that click is on
        empty space of a view, it must not also deselect the keys that were just edited (see
        take_selection_guard)."""
        self._sel_guard = time.time() + seconds

    def take_selection_guard(self):
        """True once, for the click that committed a field: the views then leave the selection alone."""
        g, self._sel_guard = getattr(self, "_sel_guard", 0.0), 0.0
        return time.time() < g

    def select_keys(self, pairs, mode="replace"):
        add = {}
        for cid, f in pairs:
            add.setdefault(cid, set()).add(frame_key(f))
        if mode == "replace":
            sel = {cid: frozenset(fr) for cid, fr in add.items()}
        else:
            sel = dict(self._sel)
            for cid, fr in add.items():
                cur = sel.get(cid, frozenset())
                sel[cid] = frozenset(cur | fr if mode == "add" else cur ^ fr if mode == "toggle" else cur - fr)
        self._set_sel(sel)
        self.changed.emit()

    def select_all(self):
        cids = self.graph_cids() if self.mode == "fcurve" else [c for c in self.order if self.channel_visible(c)]
        self._set_sel({cid: frozenset(frame_key(k.frame) for k in self.channels[cid].keys) for cid in cids})
        self.changed.emit()

    def sel_frames(self, cid):
        return self._sel.get(cid, frozenset())

    def has_selection(self):
        return bool(self._sel)

    def selected_cids(self):
        idx = self.order_index
        scope = self.edit_scope()
        return sorted((c for c in self._sel if c in idx and (scope is None or c in scope)), key=idx.get)

    def selected_targets(self):
        """[(channel, index)] of selected keys, ordered by time then channel order."""
        out = []
        for cid in self.selected_cids():
            ch = self.channels[cid]
            fr = self._sel[cid]
            oi = self.order_index[cid]
            for i, k in enumerate(ch.keys):
                if frame_key(k.frame) in fr:
                    out.append((k.frame, oi, ch, i))
        out.sort(key=lambda t: (t[0], t[1]))
        return [(ch, i) for _, _, ch, i in out]

    def selection_summary(self):
        """(unique frame or None, unique value or None, count) of the selected keys - stops early."""
        frame = value = None
        multi_f = multi_v = False
        n = 0
        for cid in self.selected_cids():
            fr = self._sel[cid]
            for k in self.channels[cid].keys:
                if frame_key(k.frame) not in fr:
                    continue
                n += 1
                if frame is None and not multi_f:
                    frame = k.frame
                elif not multi_f and abs(k.frame - frame) > 1e-9:
                    multi_f, frame = True, None
                v = round(k.value, 9)
                if value is None and not multi_v:
                    value = v
                elif not multi_v and v != value:
                    multi_v, value = True, None
                if multi_f and multi_v:
                    return None, None, n
        return frame, value, n

    def selection_range(self):
        scope = self.edit_scope()
        if scope is None:
            c = self._sel_cached("range")
        else:                                # F-Curve: the shown curves' keys (valid for one version)
            fc = self._sel_cached("range_fc")
            c = fc[1] if fc is not None and fc[0] == self.version else None
        if c is None:
            frs = [fr for cid, fr in self._sel.items() if scope is None or cid in scope]
            lo = [min(fr) for fr in frs]
            hi = [max(fr) for fr in frs]
            c = (min(lo), max(hi)) if lo else ()
            if scope is None:
                self._sel_cache["range"] = c
            else:
                self._sel_cache["range_fc"] = (self.version, c)
        return c or None

    # ------------------------------------------------------------------------ editing
    def _editable(self, cids):
        return [self.channels[c] for c in cids
                if c in self.channels and self.channels[c].editable and not self.channel_locked(c)]

    def _stale_tracks(self, chans, label):
        """A shown track whose parameter can't be found any more (a network above the node was
        renamed, a spare parameter deleted...): say so and re-read instead of dropping the edit."""
        try:
            fps_changed = self._scene_seen is not None and hou_io.fps() != self._scene_seen[0]
        except Exception:
            fps_changed = False
        if fps_changed:
            # the FPS changed since the keys were read (the 1 s poll hasn't seen it yet): every key
            # sits on another frame now - writing the old frames would add keys
            self.status.emit("%s: the FPS changed - keys re-read, try again" % label)
            QtCore.QTimer.singleShot(0, self._poll_scene)
            return True
        gone = [ch.cid for ch in chans if hou_io.get_parm(ch.cid) is None]
        if not gone:
            return False
        self.status.emit("%s: %s can't be found any more (renamed or deleted) - tracks re-read, try again"
                         % (label, gone[0]))
        QtCore.QTimer.singleShot(0, (lambda: self.follow_selection(force=True)) if self.auto_mode else self.reload)
        return True

    def is_editable(self, cid):
        """False for read-only channels (expressions, locked parameters) and tracks locked in the panel."""
        return bool(self._editable([cid]))

    def edit(self, label, cids, fn=None, fn_all=None):
        """Apply fn(channel) (returning an optional new frame selection) or fn_all(channels), write
        everything back as ONE Houdini undo step and re-read."""
        if self._drag is not None:
            # (a hotkey or menu in the middle of a drag: the drag rebuilds from its snapshot and
            # would undo this edit again, leaving a broken undo chain)
            self.status.emit("%s: finish the drag first" % label)
            return False
        chans = self._editable(cids)
        if not chans:
            self.status.emit("Nothing editable selected")
            return False
        if self._stale_tracks(chans, label):
            return False
        try:
            if fn_all is not None:
                fn_all(chans)
            else:
                for ch in chans:
                    r = fn(ch)
                    if isinstance(r, set):
                        self.set_channel_selection(ch.cid, r)
            with hou_io.undo_group(label):
                self.writer.write(chans)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.status.emit("%s failed: %s" % (label, e))
            self.reload()
            return False
        self.reload_channels([ch.cid for ch in chans], after_write=True)
        return True

    def apply_selected(self, label, op, *args):
        cids = self.selected_cids()
        if not cids:
            self.status.emit("Select keys first")
            return
        return self.edit(label, cids, lambda ch: op(ch, ops.indices(ch, self.sel_frames(ch.cid)), *args))

    # interpolation & tangent presets
    def set_interp(self, interp):
        """Spline / Linear / Step for the segments between selected keys; a key selected alone (no
        selected neighbour) gets it on both sides - into and out of it."""
        cids = self.selected_cids()
        if not cids:
            self.status.emit("Select keys first")
            return
        label = {SPLINE: "Spline", LINEAR: "Linear", STEP: "Step"}[interp]

        def fn(ch):
            idxs = ops.indices(ch, self.sel_frames(ch.cid))
            own = set(idxs)
            # a neighbour's segment (the side into a lone key) keeps a Houdini loop function
            segs = [j for j in ops.segments_of(ch, idxs) if j in own or ops.reshapeable(ch.keys[j])]
            ops.set_interp(ch, segs, interp)
        self.edit(label, cids, fn)

    def ease_ease(self):
        self.apply_selected("Ease Ease", ops.ease_ease)

    def ease_in(self):
        self.apply_selected("Ease In", ops.ease_in)

    def ease_out(self):
        self.apply_selected("Ease Out", ops.ease_out)

    def soft(self):
        self.apply_selected("Auto Tangents", ops.soft)

    def zero_angle(self):
        self.apply_selected("Zero Angle", ops.zero_angle)

    def zero_length(self):
        self.apply_selected("Zero Length", ops.zero_length)

    def break_tangents(self, on=True):
        self.apply_selected("Break Tangents" if on else "Unbreak Tangents", ops.set_broken, on)

    def unify(self):
        self.apply_selected("Unify Tangents", ops.unify)

    def reset_tangents(self):
        self.apply_selected("Reset Tangents", ops.reset_tangents)

    def quantize(self):
        self.apply_selected("Quantize", ops.quantize)

    def stagger(self, mode, step=0.0, lo=0.0, hi=0.0, whole_objects=False, rng=None):
        """Stagger the selected keys (C4D-style sequencing): each track with selected keys is a unit -
        its selected keys move together, as one section - or, whole_objects, all the selected
        tracks of an object are. Units follow the tree top to bottom ("down"), bottom to top ("up")
        or land at random ("random", [lo, hi] frames). One undo step."""
        cids = [c for c in self.selected_cids() if self.is_editable(c)]
        units = []
        if whole_objects:
            by_node = {}
            for c in cids:
                key = self.channels[c].node_path
                if key not in by_node:
                    by_node[key] = []
                    units.append(by_node[key])
                by_node[key].append(c)
        else:
            units = [[c] for c in cids]
        if len(units) < 2:
            self.status.emit("Stagger: select keys on two or more %s" % ("objects" if whole_objects else "tracks"))
            return False

        def start(unit):
            return min(k.frame for c in unit for k in self.channels[c].keys
                       if frame_key(k.frame) in self.sel_frames(c))
        starts = [start(u) for u in units]
        targets = ops.stagger_targets(starts, mode, step, lo, hi, rng)
        shift = {c: t - s0 for unit, s0, t in zip(units, starts, targets) for c in unit}
        label = {"down": "Stagger Down", "up": "Stagger Up"}.get(mode, "Random Stagger")

        def fn(ch):
            df = shift.get(ch.cid, 0.0)
            if abs(df) < 1e-9:
                return None
            return ops.move_keys(ch, self.sel_frames(ch.cid), df)
        moved = [c for c in cids if abs(shift.get(c, 0.0)) > 1e-9]
        if not moved:
            self.status.emit("%s: already in place" % label)
            return True
        ok = self.edit(label, moved, fn)
        if ok:
            self.status.emit("%s: %d %s" % (label, len(units), "objects" if whole_objects else "tracks"))
        return ok

    def delete_selected(self):
        cids = set(self.selected_cids())
        if not self.apply_selected("Delete Keys", ops.delete_keys):
            return
        # the deleted keys leave the selection; keys selected on tracks the F-Curve doesn't show stay
        self._set_sel({c: fr for c, fr in self._sel.items() if c not in cids})
        self.changed.emit()

    def row_cids(self):
        """Channels under the selected tree rows."""
        chosen = set()
        for rid in self.row_sel:
            chosen.update(self.rid_cids(rid))
        idx = self.order_index
        return sorted((c for c in chosen if c in idx), key=idx.get)

    def loop_mode(self, before):
        """Loop mode shared by the selected tracks (None if mixed / nothing selected)."""
        cids = self.selected_cids() or self.row_cids()
        # Houdini's Extend holds the end value on bezier / linear / constant curves: C4D's Constant
        modes = {"hold" if m == "extend" else m
                 for m in (self.channels[c].extrap_before if before else self.channels[c].extrap_after
                           for c in cids if c in self.channels)}
        return modes.pop() if len(modes) == 1 else None

    def loop_cycles(self, before):
        """Number of cycles shared by the selected tracks' loops on that side (0: endless; None if
        mixed / nothing selected)."""
        cids = self.selected_cids() or self.row_cids()
        counts = {loops.cycles(self.channels[c], before) for c in cids if c in self.channels}
        return counts.pop() if len(counts) == 1 else None

    def set_extrapolation(self, before, mode, cycles=None):
        """Loop Before / After of the selected tracks. cycles: how many times a repeating mode runs
        (0: endless); None keeps each track's count (the modes that don't repeat drop it)."""
        cids = self.selected_cids() or self.row_cids()
        if not cids:
            self.status.emit("Select keys or tracks first")
            return
        attr = "cycles_before" if before else "cycles_after"

        def fn(ch):
            if before:
                ch.extrap_before = mode
            else:
                ch.extrap_after = mode
            if mode not in loops.COUNTED:
                setattr(ch, attr, 0)
            elif cycles is not None:
                setattr(ch, attr, max(0, min(loops.MAX_CYCLES, int(cycles))))
        self.edit("Loop " + ("Before" if before else "After"), cids, fn)

    def reverse_sequence(self):
        """C4D Reverse Sequence: selected keys mirrored in time within the selection's range."""
        r = self.selection_range()
        if not r or r[1] <= r[0]:
            self.status.emit("Reverse Sequence: select at least two keys in time")
            return
        # the exact first / last key times (selection_range is rounded to 1e-4 frames: sub-frame
        # ends would drift a little on every reverse)
        sel = [ch.keys[i].frame for ch, i in self.selected_targets()]
        a, b = min(sel), max(sel)
        self.edit("Reverse Sequence", self.selected_cids(),
                  lambda ch: ops.reverse_keys(ch, self.sel_frames(ch.cid), a, b))

    def set_key_values(self, frame=None, value=None):
        """Frame / Value fields: the selected keys get this frame and / or value - and stay selected
        (the fields go on showing them)."""
        cids = self.selected_cids()
        want = {cid: ([float(frame)] if frame is not None else sorted(self.sel_frames(cid))) for cid in cids}

        def fn(ch):
            idxs = ops.indices(ch, self.sel_frames(ch.cid))
            ops.set_values(ch, idxs, value=value, frame=frame)
            if frame is not None:
                return {frame_key(frame)}
        if not self.edit("Set Key", cids, fn):
            return False
        # whatever the write and the re-read did (a key landing a hair off the typed frame...): the
        # edited keys are the selection
        sel = dict(self._sel)
        fixed = False
        for cid, frames in want.items():
            ch = self.channels.get(cid)
            if ch is None or not ch.keys or not self.is_editable(cid):
                continue
            have = self._sel.get(cid, frozenset())
            keys = {frame_key(k.frame) for k in ch.keys}
            if have and have <= keys:
                continue
            near = set()
            for f in frames:
                k = min(ch.keys, key=lambda q: abs(q.frame - f))
                if abs(k.frame - f) < 0.5:
                    near.add(frame_key(k.frame))
            if near and near != set(have):
                sel[cid] = frozenset(near)
                fixed = True
        if fixed:
            self._set_sel(sel)
            self.changed.emit()
        return True

    # copy / paste ease
    def copy_ease(self):
        targets = self.selected_targets()
        if not targets:
            self.status.emit("Copy Ease: select keys first")
            return
        self.ease_clip = ops.ease_clip(targets)
        self.status.emit("Ease copied from %d key(s)" % len(targets))

    def paste_ease(self, sides=("in", "out")):
        if not self.ease_clip:
            self.status.emit("Paste Ease: nothing copied yet")
            return
        cids = self.selected_cids()
        if not cids:
            self.status.emit("Paste Ease: select target keys")
            return

        def fn_all(chans):
            ok = {id(ch) for ch in chans}        # locked / read-only tracks stay as they are
            ops.paste_ease([(ch, i) for ch, i in self.selected_targets() if id(ch) in ok], self.ease_clip, sides)
        self.edit("Paste Ease", cids, fn_all=fn_all)

    # insert / copy keys
    def insert_keys(self, cids, frame, value=None, select=True):
        frame = float(frame)
        new = []

        def fn(ch):
            v = value
            if v is None:
                inside = ch.keys and ch.keys[0].frame <= frame <= ch.keys[-1].frame
                v = curve.evaluate(ch, frame) if inside else None
                if v is None:                       # outside the keys: Houdini's own extrapolation
                    v = hou_io.eval_parm(ch.cid, frame)
            i = ops.insert_key(ch, frame, v)
            new.append((ch.cid, ch.keys[i].frame))     # may be an existing key right next to `frame`
        if self.edit("Add Key", cids, fn) and select:
            self.select_keys(new)

    def copy_keys(self):
        clip = []
        for ch, i in self.selected_targets():
            clip.append((ch.cid, ch.keys[i].copy()))
        if clip:
            base = min(k.frame for _, k in clip)
            self.key_clip = [(cid, k, k.frame - base) for cid, k in clip]
            self.status.emit("%d key(s) copied" % len(clip))

    def _paste_plan(self):
        """{target cid: source cid} for Paste Keys (C4D-like):
        - tracks the user picked (selected keys or tree rows): one copied track goes into every
          picked track; several are matched by parameter name (same channel first);
        - nothing picked: by parameter name onto the shown nodes and the nodes selected in
          Houdini - so copying an object's animation and selecting another object pastes onto it,
          even if that object isn't animated yet."""
        src = list(dict.fromkeys(cid for cid, _, _ in self.key_clip))       # (ordered, unique)

        def pname(cid):
            return cid.rsplit("/", 1)[-1]
        picked = [c for c in dict.fromkeys(self.selected_cids() + self.row_cids()) if c in self.channels]
        src_set = set(src)
        plan = {}
        if picked:
            for t in picked:
                if len(src) == 1:
                    plan[t] = src[0]
                elif t in src_set:
                    plan[t] = t
                else:
                    same = [c for c in src if pname(c) == pname(t)]
                    if same:
                        plan[t] = same[0]
            return plan
        nodes, seen = [], set()
        for n in [hou_io.node(p) for p in self.node_paths] + list(hou_io.selected_nodes()):
            if n is not None and n.path() not in seen:
                seen.add(n.path())
                nodes.append(n)
        for n in nodes:
            for s in src:
                parm = n.parm(pname(s))
                if parm is not None and hou_io.is_numeric(parm):
                    plan.setdefault(parm.path(), s)
        return plan

    def paste_keys(self, at_frame=None):
        if not self.key_clip:
            return
        at = self.frame if at_frame is None else at_frame
        plan = self._paste_plan()
        if not plan:
            self.status.emit("Paste Keys: no matching track - select the target track or object")
            return
        created = []
        for t in plan:
            if t not in self.channels:
                ch = hou_io.empty_channel(t)
                if ch is not None:
                    self.channels[t] = ch
                    created.append(t)
        by_src = {}
        for cid, k, off in self.key_clip:
            by_src.setdefault(cid, []).append((k, off))
        new = []

        def fn(ch):
            pasted = []
            for k, off in by_src.get(plan.get(ch.cid), []):
                n = k.copy()
                n.frame = at + off
                pasted.append(n)
            new.extend((ch.cid, f) for f in ops.place_keys(ch, pasted))
        done = self.edit("Paste Keys", [t for t in plan if t in self.channels], fn)
        if created:                          # new animated parameters: new rows
            for t in created:
                if not done:
                    self.channels.pop(t, None)
            if done:
                for t in created:
                    n = hou_io.node(self.channels[t].node_path)
                    sid = hou_io.session_id(n) if n is not None else None
                    if sid is not None and sid not in self.node_ids:
                        self.node_ids.append(sid)
                self.reload()
        if done:
            self.select_keys(new)

    # ------------------------------------------------------------------------ interactive drags
    def begin_drag(self, cids=None):
        if self._drag is not None:        # a previous drag lost its mouse release: commit it first
            self.end_drag("Edit Keys")
        cids = cids if cids is not None else self.selected_cids()
        chans = self._editable(cids)
        if not chans:
            self._drag = None
            return False
        if self._stale_tracks(chans, "Drag"):
            self._drag = None
            return False
        self.paint_cost = 0.0
        self._drag = {"snap": {ch.cid: ch.copy_keys() for ch in chans},
                      "sel": {ch.cid: self.sel_frames(ch.cid) for ch in chans},
                      "t": 0.0, "gap": 0.03, "dirty": False, "pending": False, "last": time.time()}
        return True

    def drag_apply(self, fn):
        """fn(channel, selected_frames) -> new selected frames (or None). Always from the snapshot."""
        d = self._drag
        if d is None:
            return
        sel_updates = {}
        for cid, snap in d["snap"].items():
            ch = self.channels.get(cid)
            if ch is None:
                continue
            ch.keys = [k.copy() for k in snap]
            r = fn(ch, d["sel"][cid])
            if isinstance(r, set):
                sel_updates[cid] = frozenset(r)
            # tangents Houdini computes itself (auto slope keys): keep showing the last ones Houdini
            # gave during this drag, not the pre-drag ones from the snapshot - otherwise each move
            # flips them back and forth between the two (handles jittering while dragging)
            fresh = d.get("hauto", {}).get(cid)
            if fresh and len(fresh) == len(ch.keys):
                for k, hv in zip(ch.keys, fresh):
                    if hv is not None and k.mode == MODE_HAUTO:
                        k.lt, k.lv, k.rt, k.rv = hv
        if sel_updates:
            sel = dict(self._sel)
            sel.update(sel_updates)
            self._set_sel(sel)
        d["dirty"] = d["pending"] = True
        self.data_version += 1
        self.touch(d["snap"])
        if self.live_update and not d.get("live_failed"):
            wait = d["t"] + d["gap"] - time.time()
            if wait <= 0:
                self._write_live()
            elif not self._live_timer.isActive():      # trailing write: the viewport catches up
                self._live_timer.start(int(wait * 1000) + 1)   # when the mouse pauses
        self.changed.emit()

    # Pacing: every mouse move rebuilds the dragged channels and repaints. With big selections
    # that takes longer than the mouse delivers moves, Qt's event loop never goes idle and Houdini,
    # which redraws its own panes (Animation Editor, viewport) when idle, only catches up once the
    # mouse stops. Views therefore hand moves to drag_move(): the newest move wins and moves are
    # applied at a pace that leaves Houdini about a third of the time.
    def drag_move(self, fn):
        d = self._drag
        if d is None:
            return
        d["next_fn"] = fn
        d["last"] = time.time()
        wait = d.get("ready", 0.0) - time.time()
        if wait <= 0:
            self._drag_flush()
        elif not self._pace_timer.isActive():
            self._pace_timer.start(int(wait * 1000) + 1)

    def _drag_flush(self):
        d = self._drag
        if d is None or d.get("next_fn") is None:
            return
        fn = d.pop("next_fn")
        t0 = time.time()
        self.drag_apply(fn)
        now = time.time()
        d["ready"] = now + min(0.25, 0.5 * (now - t0 + self.paint_cost))

    def note_paint(self, dt):
        """Views report how long a paint took while dragging (drives the pacing above)."""
        self.paint_cost = dt if self.paint_cost <= 0 else 0.6 * self.paint_cost + 0.4 * dt

    def _live_tick(self):
        d = self._drag
        if d is not None and d.get("pending") and self.live_update and not d.get("live_failed"):
            self._write_live()
            self.changed.emit()

    def _write_live(self):
        """Write the dragged state to Houdini (no undo) so the viewport follows the drag. The pace
        adapts to what Houdini costs: never more than ~1/3 of the time goes into writing."""
        d = self._drag
        chans = [self.channels[c] for c in d["snap"] if c in self.channels]
        t0 = time.time()
        try:
            with hou_io.no_undo():
                self.writer.write(chans)
            for ch in chans:              # segments Houdini computes itself: show its real result
                if hou_io.refresh_display(ch):
                    self.touch([ch.cid])
                    d.setdefault("hauto", {})[ch.cid] = [(k.lt, k.lv, k.rt, k.rv) if k.mode == MODE_HAUTO else None
                                                         for k in ch.keys]
        except Exception as e:
            # off for the rest of THIS drag only (the menu setting stays as the user left it);
            # ch.written may not match Houdini any more: the release writes everything
            self.status.emit("Live update failed: %s - the keys are written on release" % e)
            d["live_failed"] = True
            for ch in chans:
                ch.written = None
        now = time.time()
        d["t"], d["gap"], d["pending"] = now, min(0.5, max(0.03, 2.0 * (now - t0))), False

    def end_drag(self, label):
        d = self._drag
        if d is None:
            return
        self._pace_timer.stop()
        if d.get("next_fn") is not None:     # the last mouse position always counts
            self.live_update, live = False, self.live_update
            try:
                self.drag_apply(d.pop("next_fn"))
            finally:
                self.live_update = live
        self._drag = None
        if self._pending:                    # nodes deleted / renamed during the drag
            self._reload_timer.start()
        if not d["dirty"]:
            return
        chans = [self.channels[c] for c in d["snap"] if c in self.channels]
        final = {ch.cid: ch.keys for ch in chans}
        try:
            # Houdini holds the last live state: put the pre-drag state back without undo, then write
            # the result as ONE undoable step
            for ch in chans:
                ch.keys = [k.copy() for k in d["snap"][ch.cid]]
            with hou_io.no_undo():
                self.writer.write(chans)
            for ch in chans:
                ch.keys = final[ch.cid]
            with hou_io.undo_group(label):
                self.writer.write(chans)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.status.emit("%s failed: %s" % (label, e))
            return self.reload()
        self.reload_channels([ch.cid for ch in chans], after_write=True)

    def cancel_drag(self):
        d = self._drag
        if d is None:
            return
        self._pace_timer.stop()
        self._drag = None
        if self._pending:
            self._reload_timer.start()
        for cid, snap in d["snap"].items():
            if cid in self.channels:
                self.channels[cid].keys = [k.copy() for k in snap]
        try:
            with hou_io.no_undo():
                self.writer.write([self.channels[c] for c in d["snap"] if c in self.channels])
        except Exception as e:
            self.status.emit("Cancel failed: %s" % e)
        sel = dict(self._sel)
        sel.update(d["sel"])
        self._set_sel(sel)
        self.reload_channels([c for c in d["snap"] if c in self.channels], after_write=True)

    def drag_snapshot(self, cid):
        """Keys of a channel as they were when the current drag began."""
        d = self._drag
        return d["snap"].get(cid, []) if d else []

    @property
    def dragging(self):
        return self._drag is not None

    # ------------------------------------------------------------------------ time / view
    def x_of(self, frame):
        return (frame - self.f0) * self.ppf

    def frame_at(self, x):
        return self.f0 + x / self.ppf

    def y_of(self, value):
        return (self.vtop - value) * self.ppv

    def value_at(self, y):
        return self.vtop - y / self.ppv

    # F-Curve Normalized View: each curve is drawn scaled into 0..1 (its lowest point at 0, its highest
    # at 1), so rotation 0..360 and scale 0..1 can be compared and edited together. The value view
    # (vtop / ppv, y_of / value_at) is then in these display units; the keys keep their real values.
    def normalization(self, cid):
        """(offset, scale) of a curve on screen: display = (value - offset) * scale. Identity unless
        the view is normalized. Frozen while a drag is on (the curve being edited doesn't rescale
        under the mouse); it fits the curve again once the drag has ended."""
        if not self.normalized:
            return 0.0, 1.0
        ver = self.chan_ver.get(cid)
        c = self._norm_cache.get(cid)
        if c is not None and ((ver is not None and c[0] == ver) or self._drag is not None):
            return c[1], c[2]
        ch = self.channels.get(cid)
        ext = curve.value_extent(ch) if ch is not None else None
        if ext is None:
            return 0.0, 1.0
        lo, hi = ext
        if hi - lo > 1e-9 * max(1.0, abs(lo), abs(hi)):
            off, scl = lo, 1.0 / (hi - lo)
        else:
            off, scl = lo - 0.5, 1.0            # a flat curve: a line through the middle, real units
        if len(self._norm_cache) > max(2000, 2 * len(self.channels)):
            self._norm_cache = {}
        self._norm_cache[cid] = (ver, off, scl)
        return off, scl

    def to_disp(self, cid, value):
        """A curve's real value -> the value axis of the F-Curve view."""
        off, scl = self.normalization(cid)
        return (value - off) * scl

    def from_disp(self, cid, v):
        """The value axis of the F-Curve view -> a curve's real value."""
        off, scl = self.normalization(cid)
        return v / scl + off

    def disp_bounds(self, cid, frames=None):
        """curve.bounds (keys and handles) of a curve with its values in view units."""
        bb = curve.bounds(self.channels[cid], True, frames)
        if bb is None or not self.normalized:
            return bb
        off, scl = self.normalization(cid)
        return bb[0], bb[1], (bb[2] - off) * scl, (bb[3] - off) * scl

    def set_normalized(self, on):
        on = bool(on)
        if on == self.normalized:
            return
        self.normalized = on
        self._norm_cache = {}
        self.changed.emit()

    # C4D-style time limits: the view can't scroll or zoom out past the scene range - extended to
    # the first / last key when keys lie outside it (keys from -100 let you scroll to -100)
    TIME_PAD = 12.0     # px of slack beyond the limits (the edge frame stays readable)

    def time_limits(self):
        try:
            lo, hi = hou_io.global_range()
        except Exception:
            lo, hi = 1.0, 240.0
        key = (lo, hi, self.data_version)
        if getattr(self, "_limits_key", None) != key:
            for ch in self.channels.values():
                if ch.keys:
                    lo, hi = min(lo, ch.keys[0].frame), max(hi, ch.keys[-1].frame)
            self._limits, self._limits_key = (lo, max(hi, lo + 1.0)), key
        return self._limits

    def _clamp_time(self):
        w = self.view_w
        if w <= 2 * self.TIME_PAD + 10:
            return
        lo, hi = self.time_limits()
        pad = self.TIME_PAD
        self.ppf = max(self.ppf, (w - 2 * pad) / (hi - lo))          # zoom-out stops at the full range
        f0_min = lo - pad / self.ppf
        f0_max = hi + pad / self.ppf - w / self.ppf
        self.f0 = min(max(self.f0, f0_min), max(f0_min, f0_max))

    def zoom_time(self, x, factor):
        self.view_touched = True
        f = self.frame_at(x)
        self.ppf = min(400.0, max(0.02, self.ppf * factor))
        self.f0 = f - x / self.ppf
        self._clamp_time()
        self.view_changed.emit()

    def zoom_value(self, y, factor):
        self.view_touched = True
        v = self.value_at(y)
        self.ppv = min(1e7, max(1e-6, self.ppv * factor))
        self.vtop = v + y / self.ppv
        self.view_changed.emit()

    def pan(self, dx, dy=0.0):
        self.view_touched = True
        self.f0 -= dx / self.ppf
        self.vtop += dy / self.ppv
        self._clamp_time()
        self.view_changed.emit()

    def frame_time_range(self, a, b, width):
        if b - a < 1.0:
            a, b = a - 5.0, b + 5.0
        span = b - a
        self.ppf = max(0.02, width * 0.9 / span)
        self.f0 = a - width * 0.05 / self.ppf
        if width > 0:
            self.view_w = width
        self._clamp_time()
        self.view_changed.emit()

    def frame_value_range(self, lo, hi, height):
        if hi - lo < 1e-6:
            lo, hi = lo - 1.0, hi + 1.0
        span = hi - lo
        self.ppv = max(1e-6, height * 0.8 / span)
        self.vtop = hi + height * 0.1 / self.ppv
        self.view_changed.emit()

    def frame_all(self, width, height, selected_only=False):
        self.view_touched = False
        cids = self.graph_cids() if self.mode == "fcurve" else [c for c in self.order if self.channel_visible(c)]
        b = None
        for cid in cids:
            fr = self.sel_frames(cid) if selected_only else None
            if selected_only and not fr:
                continue
            bb = self.disp_bounds(cid, fr) if self.mode == "fcurve" else curve.bounds(self.channels[cid], True, fr)
            if bb is None:
                continue
            b = bb if b is None else (min(b[0], bb[0]), max(b[1], bb[1]), min(b[2], bb[2]), max(b[3], bb[3]))
        if b is None:
            if selected_only:
                return self.frame_all(width, height, False)
            g0, g1 = hou_io.global_range()
            self.frame_time_range(g0, g1, width)
            return
        if selected_only or self.mode == "fcurve":
            self.frame_time_range(b[0], b[1], width)
        else:
            g0, g1 = hou_io.global_range()
            self.frame_time_range(min(g0, b[0]), max(g1, b[1]), width)
        if self.mode == "fcurve" and height > 0:
            self.frame_value_range(b[2], b[3], height)

    # ------------------------------------------------------------------------ playback helpers
    def set_frame(self, frame):
        hou_io.set_frame(frame)
        if frame != self.frame:
            self.frame = frame
            self.frame_changed.emit(frame)

    # interactive scrubbing: the playhead follows the mouse at once; Houdini (which cooks the scene
    # on every setFrame) gets only the latest frame, once per event-loop turn - moves can't queue up
    # behind a slow cook, and its echoes of older frames can't pull the playhead back
    def scrub_to(self, frame):
        try:                                   # like C4D / Houdini's playbar: scrubbing stays inside
            g0, g1 = hou_io.global_range()     # the scene range
            frame = min(max(float(frame), float(g0)), float(g1))
        except Exception:
            frame = float(frame)
        self.scrubbing = True
        self._scrub_target = frame
        if frame != self.frame:
            self.frame = frame
            self.frame_changed.emit(frame)
        if not self._scrub_timer.isActive():
            self._scrub_timer.start()

    def _apply_scrub(self):
        f = self._scrub_target
        if f is None:
            return
        try:
            if hou_io.current_frame() != f:
                hou_io.set_frame(f)
        except Exception:
            pass

    def end_scrub(self):
        self._scrub_timer.stop()
        self._apply_scrub()
        self._scrub_target = None
        self.scrubbing = False
        try:
            self._on_frame(hou_io.current_frame())
        except Exception:
            pass

    def status_text(self):
        try:
            p0, p1 = hou_io.playback_range()
        except Exception:
            p0 = p1 = 0
        txt = "Current Frame %g    Preview %g-->%g" % (round(self.frame, 2), p0, p1)
        r = self.selection_range()
        if r:
            txt += "    Selection %g-->%g" % (round(r[0], 2), round(r[1], 2))
        return txt
