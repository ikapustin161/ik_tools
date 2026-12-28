"""
IK Controls — promote any parameter to a central Controls node (/obj/Controls).

RMB on a parameter -> IK Controls ->
    Add to Controls            copy the parm (type, range, menu, defaults) to Controls, move its
                               value / keys / expression there and link the source to it.
                               Already linked -> jumps to the existing control
                               (or offers a separate control when the control is shared).
    Add to Folder  >           same, into a chosen folder (or a new one).
    Add Parameters...          pick parms of the same tab from a list (the clicked one is ticked).
    Add Whole Tab              every parm of the clicked one's tab, nested sections included.
    Remove from Controls       move the control's current value / keys / expression back into
                               every linked parm, unlink, delete the control.
    Link to Copied Parameter   retarget: the control now drives the parm copied with
                               RMB > Copy Parameter; the old parms keep their current state.
    Rename...                  label and internal name; references are rewritten.
    Go to Source Node / Go to Control  select + scroll the parameter dialog to the parm.
    Move to Folder  >          move a control to another tab (or a new one).
    Rename Folder...           rename the tab a control sits in.
    Clean Unused...            delete orphans, repair renamed links, merge extra Controls nodes,
                               refresh names.
    Remove All from Controls   dissolve the controls of one node, or everything.
    Group Controls by Node / Ungroup Controls   sections with a header per source node.

RMB on a node -> IK Controls -> Add Animated / Changed Parameters...

Protection: deleting the Controls node dissolves it (values/animation go back to the sources,
Undo brings everything back). The node is recognised by user data, not by name.

Houdini 21, Python 3.11.
Install: the src/ files go to $HOUDINI_USER_PREF_DIR/ik/ik_controls/ (python3.11libs/ik_controls.py,
PARMmenu.xml, OPmenu.xml, scripts/obj/null_On*.py), the package to $HOUDINI_USER_PREF_DIR/ik/packages/.
"""

import ast
import io
import json
import os
import re
import shlex
import sys
import tokenize
import traceback
import uuid

import hou

__version__ = "3.10"

# --------------------------------------------------------------------------- #
#  Constants
# --------------------------------------------------------------------------- #

CONTROLS_PARENT = "/obj"
CONTROLS_NAME = "Controls"
MAIN_FOLDER = "controls_folder"
FOLDER_NAME = MAIN_FOLDER                  # backwards compatible name
FOLDER_LABEL = "Controls"

UD_MARK = "ik_controls"
UD_REGISTRY = "ik_controls_registry"
UD_REV = "ik_controls_rev"
UD_BUILTIN = "ik_controls_builtin"       # spare parms other plugins (e.g. Redshift) put on the node

TAG_ID = "ik_controls_id"
TAG_SOURCE = "ik_controls_source"
TAG_AUTOLABEL = "ik_controls_autolabel"
TAG_AUTONAME = "ik_controls_autoname"
TAG_COND = "ik_controls_cond"
TAG_MENU = "ik_controls_menu"
TAG_MENU_CACHE = "ik_controls_menu_cache"
TAG_SECTION = "ik_controls_section"
TAG_SECTION_NODE = "ik_controls_section_node"
TAG_BUTTON = "ik_controls_button"        # "1" on a button control: it presses the source button
TAG_HEADER = "ik_controls_header"            # "label" on the header, "sep" on its separator

CALLBACK = "__import__('ik_controls').on_control_changed(kwargs)"
BUTTON_CALLBACK = "__import__('ik_controls').press_button(kwargs)"
MENU_SCRIPT = "__import__('ik_controls').proxy_menu(kwargs)"
SETTINGS_FILE = "ik_controls.json"

_T = hou.parmTemplateType
_UNSUPPORTED = {_T.Button, _T.Folder, _T.FolderSet, _T.Separator, _T.Label, _T.Data}
_NUMERIC = {_T.Float, _T.Int, _T.Toggle, _T.Menu}
_STRINGISH = {_T.String}

_BUSY = [0]                    # >0 while the tool itself edits the scene
_PENDING = set()               # deferred event work, deduplicated
_SETTINGS_OVERRIDE = {}        # tests


class ControlsError(Exception):
    pass


class _Busy(object):
    def __enter__(self):
        _BUSY[0] += 1

    def __exit__(self, *exc):
        _BUSY[0] -= 1
        return False


def _log(msg):
    print("[IK Controls] " + msg)
    if hou.isUIAvailable():
        try:
            hou.ui.setStatusMessage("IK Controls: " + msg, hou.severityType.Warning)
        except Exception:
            pass


# --------------------------------------------------------------------------- #
#  Settings
# --------------------------------------------------------------------------- #

def _settings_path():
    return os.path.join(hou.homeHoudiniDirectory(), SETTINGS_FILE)


def get_setting(key, default=None):
    if key in _SETTINGS_OVERRIDE:
        return _SETTINGS_OVERRIDE[key]
    try:
        with open(_settings_path()) as f:
            return json.load(f).get(key, default)
    except (OSError, ValueError):
        return default


def set_setting(key, value):
    data = {}
    try:
        with open(_settings_path()) as f:
            data = json.load(f)
    except (OSError, ValueError):
        pass
    data[key] = value
    with open(_settings_path(), "w") as f:
        json.dump(data, f, indent=2)


def group_by_node():
    return bool(get_setting("group_by_node", True))


# --------------------------------------------------------------------------- #
#  Controls node(s)
# --------------------------------------------------------------------------- #

def _is_marked(node):
    try:
        return bool(node.userData(UD_MARK))
    except hou.Error:
        return False


def is_controls_node(node):
    """A node with the tool's mark (anywhere: moved into a subnet by hand it still counts), or an
    unmarked /obj/Controls made by a very old version."""
    if node is None:
        return False
    if _is_marked(node):
        return True
    parent = node.parent()
    return parent is not None and parent.path() == CONTROLS_PARENT and node.name().lower() == CONTROLS_NAME.lower()


def all_controls():
    """Controls nodes: the ones in /obj first, then marked ones moved deeper by hand."""
    parent = hou.node(CONTROLS_PARENT)
    found = [c for c in parent.children() if is_controls_node(c)]
    seen = {c.path() for c in found}
    try:
        nulls = hou.nodeType(hou.objNodeTypeCategory(), "null").instances()
    except (hou.Error, AttributeError):
        nulls = ()
    for n in nulls:
        if n.path() not in seen and n.path().startswith(CONTROLS_PARENT + "/") and _is_marked(n):
            found.append(n)
    return found


def primary_controls(create=False):
    nodes = all_controls()
    node = next((n for n in nodes if n.name() == CONTROLS_NAME), None)
    if node is None and nodes:
        node = nodes[0]
    if node is None and create:
        node = _create_controls()
    if node is not None and create:
        _ensure(node)
    return node


def find_controls(create=False):
    return primary_controls(create)


def _create_controls():
    parent = hou.node(CONTROLS_PARENT)
    keep = hou.selectedNodes()
    node = parent.createNode("null", CONTROLS_NAME)
    node.setSelected(False)                 # createNode selects the new node: give the selection back
    for n in keep:
        n.setSelected(True)
    node.setUserData(UD_MARK, "1")
    node.moveToGoodPosition()
    node.setColor(hou.Color((1.0, 0.8, 0.0)))
    try:
        node.setDisplayFlag(False)
    except hou.Error:
        pass
    ptg = node.parmTemplateGroup()
    for entry in ptg.entries():                         # hide Transform / Render / Misc
        if entry.type() == _T.Folder:
            entry.hide(True)
            ptg.replace(entry.name(), entry)
    node.setParmTemplateGroup(ptg)
    node.setUserData(UD_BUILTIN, json.dumps(sorted(p.name() for p in node.spareParms())))
    return node


def _user_leftovers(controls):
    """Spare parms on a Controls node that are neither ours nor a plugin's."""
    try:
        builtin = set(json.loads(controls.userData(UD_BUILTIN) or "[]"))
    except ValueError:
        builtin = set()
    tool = set()
    for pt in controls_of(controls):
        tool.update(p.name() for p in _leaves(pt))
    out = []
    for p in controls.spareParms():
        if p.name() in builtin or p.name() in tool:
            continue
        if p.parmTemplate().type() in (_T.Folder, _T.FolderSet, _T.Separator, _T.Label):
            continue
        out.append(p)
    return out


def _ensure(controls):
    """Called at the start of every write operation (inside an undo group)."""
    with _Busy():
        if not _is_marked(controls):
            controls.setUserData(UD_MARK, "1")
        rev = controls.userData(UD_REV) or "0"
        controls.setUserData(UD_REV, str(int(rev) + 1 if rev.isdigit() else 1))
        if controls.userData(UD_BUILTIN) is None:
            # older / foreign Controls node: whatever is outside our folder belongs to plugins
            main = controls.parmTemplateGroup().find(MAIN_FOLDER)
            ours = set()
            if main is not None:
                for t in _iter_templates(main):
                    pt = controls.parmTuple(t.name())
                    if pt is not None:
                        ours.update(p.name() for p in _leaves(pt)) if t.type() != _T.Folder else None
            names = [p.name() for p in controls.spareParms() if p.name() not in ours
                     and not _is_tool_template(p.tuple().parmTemplate())]
            controls.setUserData(UD_BUILTIN, json.dumps(sorted(names)))
        _ensure_folder(controls)
        _migrate(controls)
        _register(controls)


def _ensure_folder(node):
    ptg = node.parmTemplateGroup()
    if ptg.find(MAIN_FOLDER) is not None:
        return
    folder = hou.FolderParmTemplate(MAIN_FOLDER, FOLDER_LABEL, folder_type=hou.folderType.Tabs)
    entries = ptg.entries()
    if entries:
        ptg.insertBefore(entries[0], folder)
    else:
        ptg.append(folder)
    node.setParmTemplateGroup(ptg)


def _iter_templates(group):
    stack = list(group.entries() if isinstance(group, hou.ParmTemplateGroup) else group.parmTemplates())
    while stack:
        t = stack.pop(0)
        yield t
        if t.type() == _T.Folder:
            stack[0:0] = list(t.parmTemplates())


def _is_tool_template(t):
    tags = t.tags()
    return (t.type() not in _UNSUPPORTED or TAG_BUTTON in tags) and (TAG_ID in tags or TAG_SOURCE in tags)


def _addable_type(t):
    """Parameters that can become controls: values, and buttons (Render to Disk...)."""
    return t.type() not in _UNSUPPORTED or t.type() == _T.Button


def _is_button(pt):
    return pt.parmTemplate().type() == _T.Button


def _callback_of(t):
    return BUTTON_CALLBACK if t.type() == _T.Button else CALLBACK


def controls_of(node):
    """Tool-made control tuples on a Controls node."""
    out = []
    for t in _iter_templates(node.parmTemplateGroup()):
        if _is_tool_template(t):
            pt = node.parmTuple(t.name())
            if pt is not None:
                out.append(pt)
    return out


def is_control(pt):
    if pt is None or not is_controls_node(pt.node()):
        return False
    try:
        return pt[0].isSpare() and _is_tool_template(pt.parmTemplate())
    except (hou.Error, IndexError):
        return False


def _new_id():
    return uuid.uuid4().hex[:12]


def _registry(controls):
    try:
        return json.loads(controls.userData(UD_REGISTRY) or "{}")
    except ValueError:
        return {}


def _current_ids(controls):
    out = {}
    for t in _iter_templates(controls.parmTemplateGroup()):
        if _is_tool_template(t) and TAG_ID in t.tags():
            out[t.tags()[TAG_ID]] = t.name()
    return out


def _save_registry(controls):
    with hou.undos.disabler():
        controls.setUserData(UD_REGISTRY, json.dumps(_current_ids(controls)))


def _migrate(controls):
    """Bring controls made by older versions (or duplicated ids) up to date."""
    ptg = controls.parmTemplateGroup()
    changed = False
    seen = set()
    for t in list(_iter_templates(ptg)):
        if not _is_tool_template(t):
            continue
        tags = dict(t.tags())
        dirty = False
        if TAG_ID not in tags or tags[TAG_ID] in seen:
            tags[TAG_ID] = _new_id()
            dirty = True
        seen.add(tags[TAG_ID])
        if TAG_AUTOLABEL not in tags:
            tags[TAG_AUTOLABEL] = "1" if t.label().endswith(")") else "0"
            dirty = True
        if TAG_AUTONAME not in tags:
            tags[TAG_AUTONAME] = "1"
            dirty = True
        if TAG_COND not in tags:
            tags[TAG_COND] = "{}"
            dirty = True
        if t.scriptCallback() != _callback_of(t):
            t.setScriptCallback(_callback_of(t))
            t.setScriptCallbackLanguage(hou.scriptLanguage.Python)
            dirty = True
        if TAG_MENU not in tags and _has_menu(t):
            tags[TAG_MENU] = "static"
            pt = controls.parmTuple(t.name())
            prim = _primary(pt) if pt is not None else None
            if prim is not None and _menu_script_of(prim.parmTemplate()):
                t, tags = _make_proxy_menu(t, tags, prim[0])
            dirty = True
        if dirty:
            t.setTags(tags)
            ptg.replace(t.name(), t)
            changed = True
    if changed:
        _set_ptg_preserving(controls, ptg)


# --------------------------------------------------------------------------- #
#  Event callbacks on the Controls node
# --------------------------------------------------------------------------- #

def _ik_controls_event(**kwargs):
    import ik_controls
    ik_controls._dispatch_event(**kwargs)


def _register(node):
    try:
        _watch(hou.node(CONTROLS_PARENT))
        _watch(node.parent())
        for _types, cb in node.eventCallbacks():
            if getattr(cb, "__name__", "") == "_ik_controls_event":
                return
        node.addEventCallback((hou.nodeEventType.ParmTupleChanged,
                               hou.nodeEventType.SpareParmTemplatesChanged), _ik_controls_event)
    except hou.Error:
        pass


def _ik_controls_obj_event(**kwargs):
    import ik_controls
    ik_controls._child_created(**kwargs)


def _watch(net):
    """Undo brings a deleted Controls node back without the Python callbacks on it (and so
    without link repair after a rename in Edit Parameter Interface): watch its network for it."""
    if net is None:
        return
    for _types, cb in net.eventCallbacks():
        if getattr(cb, "__name__", "") == "_ik_controls_obj_event":
            return
    net.addEventCallback((hou.nodeEventType.ChildCreated,), _ik_controls_obj_event)


def _child_created(event_type=None, node=None, child_node=None, **kwargs):
    if child_node is not None:
        path = child_node.path()                  # after the undo: the node's mark is back then
        _defer(("arrived", path), lambda: _arrived(path), skip_now=True)


def on_controls_loaded(node):
    """OnLoaded: a scene load, or the Controls node pasted, duplicated or moved to another
    network (Houdini moves a node by copying it and deleting the old one)."""
    _register(node)
    path = node.path()
    if hou.hipFile.isLoadingHipFile():
        _defer(("loaded", path), lambda: _after_load(path), skip_now=True)
    else:
        _defer(("arrived", path), lambda: _arrived(path), skip_now=True)


def heal(node=None):
    """What the tool does by itself in a Houdini session after the Controls node was moved,
    pasted or brought back by Undo. A script in hython (no UI, so no 'after the operation')
    calls it itself after such a change."""
    for c in ([node] if node is not None else all_controls()):
        _templates_changed_deferred(c.path())
        _arrived(c.path())


def _after_load(path):
    """After a scene load: ramps linked the pre-3.9 way (ch() on the count) are linked again
    point by point (see _link_ramp), source nodes are watched for renames again (callbacks are
    not saved in the file) and labels follow names changed meanwhile. Nothing to undo then."""
    n = hou.node(path)
    if n is None or not is_controls_node(n):
        return
    with _Busy(), hou.undos.disabler():
        for pt in controls_of(n):
            if _is_ramp(pt):
                sync_ramp(pt)
        _sync_labels(n)


def _arrived(path):
    """A Controls node appeared (moved, pasted, or back by Undo): callbacks, then heal its links."""
    n = hou.node(path)
    if n is None or not is_controls_node(n):
        return
    _register(n)
    undone = _after_undo()
    with _Busy():
        _retrack_consumers(n)
        with hou.undos.disabler() if undone else hou.undos.group("IK Controls: link ramp points"):
            for pt in controls_of(n):
                if _is_ramp(pt):
                    sync_ramp(pt, counts=not undone)   # points the Undo's replay dropped
        _relink(n)


def _retrack_consumers(controls):
    """Houdini moves the references into a moved / pasted / undeleted node by parm index; ramp
    points added since then shift those indices, so parmsReferencingThis() lists the wrong
    parms and the next rename breaks the links. Set every expression that points into the node
    again (undo off, nothing changes). Only in the root take, as _relink."""
    if hou.takes.currentTake() != hou.takes.rootTake():
        return
    with hou.undos.disabler():
        for d in controls.dependents(include_children=False):
            if d == controls or is_controls_node(d):
                continue
            names = []
            for p in d.parms():
                ref = _pure_ref(p)
                if ref is not None and ref.node() == controls:
                    names.append(p.name())
            # ramp counts last: setting one can rebuild the ramp's points
            names.sort(key=lambda nm: d.parm(nm).parmTemplate().type() == hou.parmTemplateType.Ramp)
            for nm in names:
                p = d.parm(nm)
                if p is None:
                    continue
                try:
                    _retrack(p)
                except hou.Error:
                    pass


def _defer(key, fn, skip_now=False):
    """Run fn after the current operation (incl. undo/redo) has finished. Without the UI (hython)
    there is no 'after': fn runs at once, or not at all with skip_now (work that must not run in
    the middle of a load or a move) or inside an Undo (writing then corrupts what it restores)."""
    if not hou.isUIAvailable():
        if not skip_now and not _after_undo():
            fn()
        return
    if key in _PENDING:
        return
    _PENDING.add(key)

    def run():
        _PENDING.discard(key)
        try:
            fn()
        except Exception:
            traceback.print_exc()
    try:
        import hdefereval
        hdefereval.executeDeferred(run)
    except ImportError:
        run()


def _dispatch_event(event_type=None, node=None, **kwargs):
    if _BUSY[0] or node is None:
        return
    try:
        if event_type == hou.nodeEventType.ParmTupleChanged:
            pt = kwargs.get("parm_tuple")
            ramp = _ramp_of(pt) if pt is not None else None
            if pt is None or ramp is not None:
                path = node.path()
                name = ramp.name() if ramp is not None else None
                _defer(("ramp", path, name), lambda: _sync_ramps_deferred(path, name))
        elif event_type == hou.nodeEventType.SpareParmTemplatesChanged:
            path = node.path()
            _defer(("tmpl", path), lambda: _templates_changed_deferred(path))
    except Exception:
        traceback.print_exc()


def _after_undo():
    """Right after an Undo (Redo still possible): the scene is a past state that was consistent;
    deferred repairs must not write anything undoable then, or the user's Redo is gone."""
    try:
        return bool(hou.undos.redoLabels())
    except hou.Error:
        return False


def _sync_ramps_deferred(path, name):
    node = hou.node(path)
    if node is None:
        return
    # after an Undo: heal what its replay broke (points that lost their link) without an undo
    # step, so the Redo stays
    undone = _after_undo()
    with _Busy(), (hou.undos.disabler() if undone else hou.undos.group("IK Controls: link ramp points")):
        for pt in controls_of(node):
            if _is_ramp(pt) and (name is None or pt.name() == name):
                sync_ramp(pt, counts=not undone)


def _retrack(p):
    """Set p's lone expression again (deleting it first: the same text again is a no-op)."""
    keys = p.keyframes()
    if len(keys) != 1 or not keys[0].isExpressionSet():
        return
    e, lang = keys[0].expression(), keys[0].expressionLanguage()
    with _Unlocked(p):
        p.deleteAllKeyframes()
        p.setExpression(e, lang)


def _retrack_tuple(pt):
    """_retrack every parm of a tuple, fetched by name each time (a ramp's count can rebuild its
    points); ramp points first, the count last, as _link does."""
    node = pt.node()
    names = [p.name() for p in _leaves(pt)]
    if _is_ramp(pt):
        names = names[1:] + names[:1]
    for name in names:
        p = node.parm(name)
        if p is None:
            continue
        try:
            _retrack(p)
        except hou.Error:
            pass


def _relink(controls):
    """After Undo / Redo Houdini can stop tracking a reference it restored before its target was
    back (a control's own expression: a button's link, an expression moved over from a source;
    a source's link to its control). Renames then leave such a path behind and the link breaks.
    Setting the expressions again makes Houdini track them; undo stays off, nothing changes.
    Only in the root take (elsewhere this would write the take's values)."""
    if hou.takes.currentTake() != hou.takes.rootTake():
        return
    with hou.undos.disabler():
        for name in [pt.name() for pt in controls_of(controls)]:
            pt = controls.parmTuple(name)
            if pt is None:
                continue
            src = pt.parmTemplate().tags().get(TAG_SOURCE)
            _retrack_tuple(pt)
            spt = hou.parmTuple(src) if src else None
            if spt is not None and not is_controls_node(spt.node()):
                _retrack_tuple(spt)
            if _is_ramp(pt):                          # links to ramp points: see _referrers
                for c, _p in _referrers(pt).values():
                    if c.node() != controls:
                        try:
                            _retrack(c)
                        except hou.Error:
                            pass


def _templates_changed_deferred(path):
    node = hou.node(path)
    if node is None:
        return
    with _Busy():
        if _after_undo():                             # a past, consistent state: keep the Redo
            result = reconcile(node, write=False)
            _save_registry(node)                      # undo is off for the registry
            with hou.undos.disabler():
                for pt in controls_of(node):
                    if _is_ramp(pt):
                        sync_ramp(pt, counts=False)   # points the Undo's replay dropped
        else:
            result = reconcile(node, write=True)      # repair first: it finds sources by their links
        _relink(node)
    if result["lost"]:
        lines = sorted({p.path() for p in result["lost"]})
        text = ("A control was removed from %s outside the IK Controls menu.\n"
                "%d parameter(s) now point to a missing parameter and evaluate to 0.\n\n"
                "Undo (Ctrl+Z) brings the control back; use 'Remove from Controls' to remove "
                "a control safely." % (node.path(), len(lines)))
        if hou.isUIAvailable():
            hou.ui.displayMessage(text, severity=hou.severityType.Warning, title="IK Controls",
                                  details="\n".join(lines))
        else:
            _log(text)
    if result["repaired"]:
        _status("IK Controls: repaired %d link(s) after a rename" % result["repaired"])


def on_controls_deleted(node):
    """Deleting the Controls node = remove everything from it (values go back to the sources)."""
    if hou.hipFile.isLoadingHipFile() or hou.hipFile.isShuttingDown():
        return
    if not controls_of(node):
        return
    with _Busy(), _RootTake():
        n, warnings = _dissolve(node, remove_templates=False)
    if n:
        _status("Controls deleted: %d parameter(s) got their values and animation back" % n)
    for w in warnings:
        _log(w)


# --------------------------------------------------------------------------- #
#  Takes
# --------------------------------------------------------------------------- #

def _root_take():
    return hou.takes.rootTake()


class _RootTake(object):
    """Run in the root take; restore the user's take afterwards."""

    def __enter__(self):
        self.prev = hou.takes.currentTake()
        self.root = _root_take()
        if self.prev.name() != self.root.name():
            hou.takes.setCurrentTake(self.root)

    def __exit__(self, *exc):
        cur = hou.takes.currentTake()
        if cur.name() != self.prev.name():
            t = hou.takes.findTake(self.prev.name())
            if t is not None:
                hou.takes.setCurrentTake(t)
        return False


def _takes_including(pt):
    root = _root_take().name()
    out = []
    for t in hou.takes.takes():
        if t.name() == root:
            continue
        try:
            if t.hasParmTuple(pt):
                out.append(t)
        except hou.Error:
            pass
    return out


def _in_take(take, fn):
    hou.takes.setCurrentTake(take)
    try:
        return fn()
    finally:
        hou.takes.setCurrentTake(_root_take())


# --------------------------------------------------------------------------- #
#  Parm helpers
# --------------------------------------------------------------------------- #

def _is_ramp(pt):
    return pt.parmTemplate().type() == _T.Ramp


def _is_string(parm):
    return parm.parmTemplate().type() in _STRINGISH


def _has_menu(t):
    if t.type() == _T.Menu:
        return True
    if t.type() == _T.String:
        try:
            return t.menuType() != hou.menuType.Normal or bool(t.menuItems()) or bool(t.itemGeneratorScript())
        except AttributeError:
            return False
    return False


def _pt_path(pt):
    return pt.node().path() + "/" + pt.name()


def _ramp_of(pt):
    """The ramp tuple if pt is a ramp or one of its point parms."""
    if pt is None:
        return None
    try:
        if _is_ramp(pt):
            return pt
        p = pt[0]
        if p.isMultiParmInstance():
            parent = p.parentMultiParm()
            if parent is not None and parent.tuple().parmTemplate().type() == _T.Ramp:
                return parent.tuple()
    except (hou.Error, IndexError):
        pass
    return None


_POINT_RE = re.compile(r"_?(\d+)(\D.*)$")


def _point_key(ramp_name, parm_name):
    """(point number, field) of a ramp point parm: ramp2pos -> (2, 'pos'), q1_2pos -> (2, 'pos')."""
    m = _POINT_RE.match(parm_name[len(ramp_name):])
    return (int(m.group(1)), m.group(2)) if m else None


def _point_name(ramp_name, key):
    """Name of point parm `key` of the ramp ramp_name. Houdini puts '_' between a name that ends
    in a digit and the point number: ramp2pos, but q1_2pos."""
    return "%s%s%d%s" % (ramp_name, "_" if ramp_name[-1:].isdigit() else "", key[0], key[1])


def _point_of(src_ramp, sp, dst_ramp):
    """The point parm of ramp parm dst_ramp that matches point parm sp of ramp parm src_ramp."""
    key = _point_key(src_ramp.name(), sp.name())
    return dst_ramp.node().parm(_point_name(dst_ramp.name(), key)) if key else None


def _leaves(pt):
    """All real parms that make up a tuple (ramp: count parm + point parms)."""
    if _is_ramp(pt):
        return [pt[0]] + list(pt[0].multiParmInstances())
    return list(pt)


def _unique_tuples(parms):
    seen, out = set(), []
    for p in parms:
        if p is None:
            continue
        pt = _ramp_of(p.tuple()) or p.tuple()
        key = _pt_path(pt)
        if key not in seen:
            seen.add(key)
            out.append(pt)
    return out


_PURE_RE = re.compile(r"""^\s*(?:ch|chs|chf|chi|chsraw)\(\s*(["'])([^"']+)\1\s*\)\s*$""")


def _pure_ref(parm):
    """The parm this one is a *direct* plain channel reference to, or None.
    (hou.Parm.getReferencedParm follows whole chains, which is not what we need.)"""
    try:
        keys = parm.keyframes()
        if len(keys) != 1:
            return None
        k = keys[0]
        if not k.isExpressionSet() or k.expressionLanguage() != hou.exprLanguage.Hscript:
            return None
        m = _PURE_RE.match(k.expression())
        if not m:
            return None
        ref = parm.node().parm(m.group(2))
    except (hou.Error, AttributeError):
        return None
    if ref is None or ref.path() == parm.path():
        return None
    return ref


def linked_control(pt):
    """If pt is driven by a control on a Controls node, return that control tuple."""
    if pt is None or is_controls_node(pt.node()):
        return None
    if _is_button(pt):
        for r in pt[0].parmsReferencingThis():
            if is_controls_node(r.node()) and is_control(r.tuple()):
                ref = _pure_ref(r)
                if ref is not None and ref.path() == pt[0].path():
                    return r.tuple()
        return None
    if _is_ramp(pt):
        return _ramp_link(pt)
    for p in pt:
        ref = _pure_ref(p)
        if ref is not None and is_controls_node(ref.node()):
            rpt = _ramp_of(ref.tuple()) or ref.tuple()
            if is_control(rpt):
                return rpt
    return None


def _ramp_link(rpt):
    """The control ramp a ramp is linked to: through its points (its count is a plain number,
    see _link_ramp) or, in scenes from before 3.9, through its count."""
    for p in _leaves(rpt):
        ref = _pure_ref(p)
        if ref is not None and is_controls_node(ref.node()):
            cpt = _ramp_of(ref.tuple())
            if cpt is not None and is_control(cpt):
                return cpt
    return None


def foreign_links(pt):
    """Leaves of pt that are channel references to something other than a control."""
    out = []
    for p in _leaves(pt):
        ref = _pure_ref(p)
        if ref is not None and not is_controls_node(ref.node()):
            out.append((p, ref))
    return out


def consumers(ctl_pt):
    """(ramps, pairs, complex):
    ramps   -- ramp tuples whose points are plain links to this ramp control
    pairs   -- [(consumer_parm, control_leaf)] plain links
    complex -- parms whose expressions use the control in some other way
    A button control is the other way round: it points at the button it presses (its one pair)."""
    if _is_button(ctl_pt):
        ref = _pure_ref(ctl_pt[0])
        return [], ([(ref, ctl_pt[0])] if ref is not None else []), []
    leaves = _leaves(ctl_pt)
    leaf_paths = {p.path() for p in leaves}
    ramp = _is_ramp(ctl_pt)
    count = leaves[0].path()
    pure_ramps, pure_parms, complex_ = {}, {}, {}
    for c, p in _referrers(ctl_pt).values():
        if c.path() in leaf_paths:
            continue
        ref = _pure_ref(c)
        if ref is not None and ref.path() == p.path():
            owner = _ramp_of(c.tuple()) if ramp and p.path() != count else None
            if ramp and p.path() == count:
                pure_ramps[c.path()] = c.tuple()          # a scene from before 3.9: the count linked
            elif owner is not None and _is_ramp(owner) and \
                    _point_key(owner.name(), c.name()) == _point_key(ctl_pt.name(), p.name()):
                pure_ramps[owner[0].path()] = owner       # a ramp linked point by point
            else:
                pure_parms[c.path()] = (c, p)
        else:
            complex_[c.path()] = c
    if pure_ramps:
        covered = set()
        for rpt in pure_ramps.values():
            covered.update(x.path() for x in rpt[0].multiParmInstances())
        pure_parms = {k: v for k, v in pure_parms.items() if k not in covered}
        complex_ = {k: v for k, v in complex_.items() if k not in covered}
    return list(pure_ramps.values()), list(pure_parms.values()), list(complex_.values())


def _referrers(ctl_pt):
    """{path: (parm, control leaf it uses)} for every parm whose expression uses this control.
    Houdini tracks references to ramp points by index: after the Controls node's templates
    change, parmsReferencingThis() misses most of them (and a rename of the node then leaves
    their paths behind, see _relink). For a ramp the nodes that depend on Controls are searched
    as well; that list stays right."""
    leaves = _leaves(ctl_pt)
    out = {}
    for p in leaves:
        for c in p.parmsReferencingThis():
            out.setdefault(c.path(), (c, p))
    if _is_ramp(ctl_pt):
        node = ctl_pt.node()
        by_path = {p.path(): p for p in leaves}
        for d in node.dependents(include_children=False):
            if d == node:
                continue
            for rpt in _ramp_tuples(d):
                rl = _leaves(rpt)
                if not any(r is not None and r.path() in by_path for r in map(_pure_ref, rl[:4])):
                    continue                          # count and first point: not linked here
                for c in rl:
                    ref = _pure_ref(c)
                    if ref is not None and ref.path() in by_path:
                        out.setdefault(c.path(), (c, by_path[ref.path()]))
    return out


_RAMP_NAMES = {}


def _ramp_tuples(node):
    """The ramp parm tuples of a node. Names come from its type (cached) plus its spare parms;
    a type with ramps inside multiparm blocks is searched parm by parm."""
    key = node.type().nameWithCategory()
    if key not in _RAMP_NAMES:
        names, nested = [], False
        for t in _iter_templates(node.type().parmTemplateGroup()):
            if t.type() == _T.Ramp:
                nested = nested or "#" in t.name()
                names.append(t.name())
        _RAMP_NAMES[key] = None if nested else names
    names = _RAMP_NAMES[key]
    if names is None:
        return [pt for pt in node.parmTuples() if _is_ramp(pt)]
    out = [pt for pt in (node.parmTuple(n) for n in names) if pt is not None]
    seen = {pt.name() for pt in out}
    for p in node.spareParms():                   # (an OBJ has ~150: render properties)
        parent = p.parentMultiParm() if p.isMultiParmInstance() else None
        pt = parent.tuple() if parent is not None else None
        if pt is not None and pt.name() not in seen:
            seen.add(pt.name())
            if _is_ramp(pt):
                out.append(pt)
    return out


def _consumer_tuples(links):
    ramps, pairs, _cx = links
    out, seen = [], set()
    for pt in list(ramps) + [c.tuple() for c, _ in pairs]:
        key = _pt_path(pt)
        if key not in seen:
            seen.add(key)
            out.append(pt)
    return out


def _source_of(ctl_pt):
    """The parm tuple named by the control's source tag, if it really is linked to the control
    (cheap: no search through every parm that references it)."""
    try:
        src = ctl_pt.parmTemplate().tags().get(TAG_SOURCE)
        cand = hou.parmTuple(src) if src else None
        if cand is None:
            return None
        ref = _pure_ref(ctl_pt[0]) if _is_button(ctl_pt) else _pure_ref(cand[0])
        want = cand[0] if _is_button(ctl_pt) else ctl_pt[0]
        return cand if ref is not None and ref.path() == want.path() else None
    except (hou.Error, IndexError):
        return None


def _primary(ctl_pt, links=None):
    """The consumer tuple a control 'belongs' to (for names, menus, conditions)."""
    if links is None:
        fast = _source_of(ctl_pt)
        if fast is not None:
            return fast
    cands = _consumer_tuples(links or consumers(ctl_pt))
    if not cands:
        return None
    src = ctl_pt.parmTemplate().tags().get(TAG_SOURCE)
    for c in cands:
        if _pt_path(c) == src:
            return c
    return sorted(cands, key=_pt_path)[0]


def _consumer_nodes(ctl_pt):
    return sorted({pt.node().path() for pt in _consumer_tuples(consumers(ctl_pt))})


# --------------------------------------------------------------------------- #
#  Expressions: string literals, path fixing, reference rewriting
# --------------------------------------------------------------------------- #

_CH_FUNCS = (r"ch|chf|chi|chs|chsraw|chexpr|chexprf|chexprt|chv|ch2|ch3|ch4|chramp|"
             r"chrampderiv|chp|chu|chsop|chop|chopf|chopt|evalParm|evalParmTuple|parm|parmTuple")
_CH_BEFORE_RE = re.compile(r"(?:(?<=hou\.)|(?<![\w$.]))(?:" + _CH_FUNCS + r")\s*\(\s*$")
_PWD_RE = re.compile(r"(?<![\w.])(hou\.)?pwd\(\)")
_CTX_RE = re.compile(r"\$\{?(OS|OPNAME|CH|OPINPUT\d*|OPINPUTPATH\d*)\b|opname\(|opfullpath\(\s*['\"]\.['\"]")
_BACKTICK_RE = re.compile(r"`([^`]*)`")


def _hscript_literals(expr):
    """[(start, end, prefix, quote, value)] for quoted strings, escape aware."""
    out, i, n = [], 0, len(expr)
    while i < n:
        ch = expr[i]
        if ch in "\"'":
            q, j, buf = ch, i + 1, []
            while j < n and expr[j] != q:
                if expr[j] == "\\" and j + 1 < n:
                    buf.append(expr[j + 1])
                    j += 2
                    continue
                buf.append(expr[j])
                j += 1
            if j >= n:
                break
            out.append((i, j + 1, "", q, "".join(buf)))
            i = j + 1
        else:
            i += 1
    return out


def _python_literals(expr):
    lines = expr.splitlines(True)
    starts, pos = [], 0
    for line in lines:
        starts.append(pos)
        pos += len(line)
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(expr).readline):
            if tok.type != tokenize.STRING:
                continue
            s = starts[tok.start[0] - 1] + tok.start[1]
            e = starts[tok.end[0] - 1] + tok.end[1]
            m = re.match(r"([rRbBuUfF]*)('''|\"\"\"|'|\")", tok.string)
            prefix, q = (m.group(1), m.group(2)) if m else ("", '"')
            value = None
            if "f" not in prefix.lower() and "b" not in prefix.lower():
                try:
                    value = ast.literal_eval(tok.string)
                except (ValueError, SyntaxError):
                    value = None
            out.append((s, e, prefix, q, value))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return _hscript_literals(expr)
    return out


def _string_literals(expr, language=None):
    if language == hou.exprLanguage.Python:
        return _python_literals(expr)
    return _hscript_literals(expr)


def _make_literal(prefix, quote, value):
    esc = value.replace("\\", "\\\\")
    if len(quote) == 1:
        esc = esc.replace(quote, "\\" + quote)
    return prefix + quote + esc + quote


def _replace_literals(expr, language, fn):
    """fn(start, end, value) -> new value or None."""
    lits = _string_literals(expr, language)
    out, last = [], 0
    for s, e, prefix, q, value in lits:
        if value is None:
            continue
        new = fn(s, e, value)
        if new is None or new == value:
            continue
        out.append(expr[last:s])
        out.append(_make_literal(prefix, q, new))
        last = e
    out.append(expr[last:])
    return "".join(out)


def _ppath(p):
    if isinstance(p, hou.Parm):
        return p.path()
    return p.node().path() + "/" + p.name()


def _abs_path(s, base, want_parm):
    prefix = ""
    if s.startswith("op:"):
        prefix, s = "op:", s[3:]
    if not s or s.startswith("/"):
        return None
    try:
        if want_parm:
            p = base.parm(s) or base.parmTuple(s)
            if p is not None:
                return prefix + _ppath(p)
        n = base.node(s)
        if n is not None:
            return prefix + n.path()
        if "/" in s:
            p = base.parm(s) or base.parmTuple(s)
            if p is not None:
                return prefix + _ppath(p)
    except hou.Error:
        pass
    return None


def _pathlike(s):
    return s.startswith(".") or ("/" in s and not s.startswith("/"))


def fix_expression(expr, base, language=None):
    """Make node-relative references absolute so the expression can live on another node.
    Returns (new_expr, warnings)."""
    warnings = []
    if not expr:
        return expr, warnings
    dynamic = []

    def sub(s, e, value):
        before = expr[:s]
        if _CH_BEFORE_RE.search(before):
            path = _abs_path(value, base, want_parm=True)
            if path is not None:
                return path
        if _pathlike(value):
            path = _abs_path(value, base, want_parm=False)
            if path is not None:
                return path
            after = expr[e:].lstrip()[:1]
            if value.endswith("/") or after == "+" or before.rstrip().endswith("+"):
                dynamic.append(value)
        return None

    out = _replace_literals(expr, language, sub)
    if language == hou.exprLanguage.Python:
        out = _PWD_RE.sub('hou.node("%s")' % base.path(), out)
        for s, e, prefix, q, value in _python_literals(out):
            if value is None and "f" in prefix.lower() and ("../" in out[s:e] or "./" in out[s:e]):
                dynamic.append(out[s:e])
    for d in dynamic:
        warnings.append("path is built dynamically and can't be fixed: %s  (in %s)" % (d, out))
    if _CTX_RE.search(out):
        warnings.append("uses node-local variables ($OS / $CH / opname...): %s" % out)
    return out, warnings


def fix_string_value(value, base):
    warnings = []

    def bt(m):
        e, w = fix_expression(m.group(1), base)
        warnings.extend(w)
        return "`" + e + "`"

    out = _BACKTICK_RE.sub(bt, value)
    if re.search(r"\$\{?OS\b", out):
        out = re.sub(r"\$\{OS\}|\$OS\b", base.name(), out)
        warnings.append("$OS replaced with '%s'" % base.name())
    return out, warnings


def _literal_to_abs_parm(node, value):
    """Absolute parm path a string literal points to (the parm itself may not exist)."""
    v = value[3:] if value.startswith("op:") else value
    if not v or v.endswith("/"):
        return None
    if "/" in v:
        nodepart, seg = v.rsplit("/", 1)
        try:
            n = hou.node("/") if nodepart == "" else node.node(nodepart)
        except hou.Error:
            n = None
    else:
        n, seg = node, v
    if n is None or not seg:
        return None
    return n.path().rstrip("/") + "/" + seg


def _parm_exprs(p):
    out = []
    try:
        for k in p.keyframes():
            if k.isExpressionSet():
                out.append((k.expression(), k.expressionLanguage()))
    except (hou.Error, AttributeError):
        pass
    if not out and _is_string(p):
        try:
            for m in _BACKTICK_RE.finditer(p.unexpandedString()):
                out.append((m.group(1), hou.exprLanguage.Hscript))
        except hou.Error:
            pass
    return out


def _rewrite_parm_refs(p, fn):
    """Rewrite literals in p's expressions: fn(abs_parm_path) -> new abs path or None."""
    node = p.node()

    def lit(s, e, value):
        ab = _literal_to_abs_parm(node, value)
        return fn(ab) if ab else None

    changed = False
    keys = p.keyframes()
    if keys:
        new_keys = []
        for k in keys:
            try:
                if k.isExpressionSet():
                    lang = k.expressionLanguage()
                    e = k.expression()
                    ne = _replace_literals(e, lang, lit)
                    if ne != e:
                        k.setExpression(ne, lang)
                        changed = True
            except (hou.Error, AttributeError):
                pass
            new_keys.append(k)
        if changed:
            with _Unlocked(p):
                p.deleteAllKeyframes()
                p.setKeyframes(new_keys)
    elif _is_string(p):
        s = p.unexpandedString()
        if "`" in s:
            ns = _BACKTICK_RE.sub(lambda m: "`" + _replace_literals(m.group(1), None, lit) + "`", s)
            if ns != s:
                with _Unlocked(p):
                    p.set(ns)
                changed = True
    return changed


def _rewrite_refs(parms, fn):
    n = 0
    for p in parms:
        try:
            if _rewrite_parm_refs(p, fn):
                n += 1
            for take in _takes_including(p.tuple()):
                _in_take(take, lambda: _rewrite_parm_refs(p, fn))
        except hou.Error as e:
            _log("couldn't rewrite %s: %s" % (p.path(), e))
    return n


def _references_to(controls):
    """[(parm, abs_path, exists)] for references from other nodes into this Controls node."""
    cpath = controls.path()
    out = []
    # nodes Houdini lists as depending on Controls, and the controls' sources (a broken or
    # untracked link no longer makes its node a dependent)
    deps = {n.path(): n for n in controls.dependents(include_children=False)}
    for t in _iter_templates(controls.parmTemplateGroup()):
        src = t.tags().get(TAG_SOURCE, "").rsplit("/", 1)[0] if _is_tool_template(t) else ""
        n = hou.node(src) if src else None
        if n is not None:
            deps.setdefault(n.path(), n)
    for dep in deps.values():
        dpath = dep.path()
        if dpath == cpath or dpath.startswith(cpath + "/"):
            continue
        for p in dep.parms():
            for e, lang in _parm_exprs(p):
                for _s, _e, _pre, _q, value in _string_literals(e, lang):
                    if value is None:
                        continue
                    ab = _literal_to_abs_parm(p.node(), value)
                    if ab and ab.rsplit("/", 1)[0] == cpath:
                        seg = ab.rsplit("/", 1)[1]
                        exists = controls.parm(seg) is not None or controls.parmTuple(seg) is not None
                        out.append((p, ab, exists))
    return out


# --------------------------------------------------------------------------- #
#  State transfer (value / keys / expression)
# --------------------------------------------------------------------------- #

def _capture(parm, base):
    """Snapshot of a parm's value/animation, with paths made absolute relative to `base`."""
    warnings = []
    keys = parm.keyframes()
    if keys:
        fixed = []
        for k in keys:
            try:
                if k.isExpressionSet():
                    lang = k.expressionLanguage()
                    e, w = fix_expression(k.expression(), base, lang)
                    warnings.extend(w)
                    k.setExpression(e, lang)
            except (hou.Error, AttributeError):
                pass
            fixed.append(k)
        return ("keys", fixed), warnings
    if _is_string(parm):
        v, w = fix_string_value(parm.unexpandedString(), base)
        return ("value", v), w
    return ("value", parm.eval()), warnings


class _Unlocked(object):
    """A parm the user locked is written anyway (giving a value back, repairing a link) and locked
    again: it showed the control's value, it keeps showing it."""

    def __init__(self, parm):
        self.parm = parm
        self.locked = False

    def __enter__(self):
        try:
            self.locked = self.parm.isLocked()
            if self.locked:
                self.parm.lock(False)
        except hou.Error:
            pass
        return self.parm

    def __exit__(self, *exc):
        if self.locked:
            try:
                self.parm.lock(True)
            except hou.Error:
                pass
        return False


def _apply(parm, state):
    with _Unlocked(parm):
        _apply_unlocked(parm, state)


def _apply_unlocked(parm, state):
    kind, data = state
    parm.deleteAllKeyframes()
    if kind == "keys":
        parm.setKeyframes(data)
    else:
        if isinstance(data, float) and parm.parmTemplate().type() in (_T.Int, _T.Menu, _T.Toggle):
            data = int(round(data))             # a float control retargeted to an int parm
        parm.set(data)


def _snapshot(pt, base):
    warnings = []
    if _is_ramp(pt):
        r = pt[0]
        inst = {}
        for p in r.multiParmInstances():
            st, w = _capture(p, base)
            warnings += w
            inst[_point_key(r.name(), p.name())] = st
        return {"ramp": r.evalAsRamp(), "inst": inst}, warnings
    states = []
    for p in pt:
        st, w = _capture(p, base)
        warnings += w
        states.append(st)
    return {"states": states}, warnings


def _ramp_unlocked(rpt):
    """Unlock a ramp and its points; returns how to lock them again (by name: the points are
    rebuilt when the count changes)."""
    node, r = rpt.node(), rpt[0]
    names = [p.name() for p in [r] + list(r.multiParmInstances()) if p.isLocked()]
    for n in names:
        node.parm(n).lock(False)

    def relock():
        for n in names:
            p = node.parm(n)
            if p is not None:
                p.lock(True)
    return relock


def _restore(pt, snap):
    if "ramp" in snap:
        r = pt[0]
        relock = _ramp_unlocked(pt)
        try:
            for p in r.multiParmInstances():
                p.deleteAllKeyframes()
            r.deleteAllKeyframes()
            r.set(snap["ramp"])
            for key, st in snap["inst"].items():
                p = pt.node().parm(_point_name(r.name(), key)) if key else None
                if p is not None:
                    _apply(p, st)
        finally:
            relock()
        return
    for p, st in zip(pt, snap["states"]):
        _apply(p, st)


def _values(pt):
    """Evaluated state at the current frame (for verification), or None."""
    try:
        if _is_ramp(pt):
            r = pt[0].evalAsRamp()
            return ("ramp", tuple(r.keys()), tuple(r.values()), tuple(str(b) for b in r.basis()))
        return tuple(p.evalAsString() if _is_string(p) else p.eval() for p in pt)
    except hou.Error:
        return None


def _same(a, b, tol=1e-5):
    if a is None or b is None:
        return True
    if isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)):
        return len(a) == len(b) and all(_same(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= tol * max(1.0, abs(a), abs(b))
    return a == b


def _fmt(v):
    if v and v[0] == "ramp":
        return "ramp%s" % (v[2],)
    return ", ".join(str(round(x, 4)) if isinstance(x, float) else str(x) for x in v) if v else str(v)


def _link_parm(src, ctl):
    fn = "chs" if _is_string(src) else "ch"
    with _Unlocked(src):
        src.deleteAllKeyframes()
        src.setExpression('%s("%s")' % (fn, ctl.path()), hou.exprLanguage.Hscript)


def _link(src_pt, ctl_pt):
    if _is_ramp(src_pt):
        relock = _ramp_unlocked(src_pt)
        try:
            _link_ramp(src_pt, ctl_pt)
        finally:
            relock()
        return
    for sp, cp in zip(src_pt, ctl_pt):
        _link_parm(sp, cp)


def _link_ramp(src_pt, ctl_pt):
    s, c = src_pt[0], ctl_pt[0]
    for p in s.multiParmInstances():
        p.deleteAllKeyframes()
    s.deleteAllKeyframes()
    s.set(c.evalAsRamp())                        # same number of points first
    for sp in s.multiParmInstances():
        cp = _point_of(s, sp, c)
        if cp is not None:
            _link_parm(sp, cp)
    # The count stays a plain number (sync_ramp keeps it equal). With ch() on it, Undo of a
    # rename of the Controls node or of its network brings the old path back before the old
    # name: the count reads 0 for a moment, Houdini drops the points under its own Undo and
    # crashes (or hangs, for a network).


def sync_ramp(ctl_pt, counts=True):
    """Make every ramp driven by this control ramp follow it: as many points (its count is a
    plain number, see _link_ramp), every point linked. counts=False right after an Undo: only
    relink points, a new count then would not be in the undo history. A ramp from before 3.9
    (count linked by ch()) is linked again the new way."""
    if not _is_ramp(ctl_pt):
        return 0
    c = ctl_pt[0]
    fixed = 0
    rpts = {_pt_path(r): r for r in consumers(ctl_pt)[0]}
    src = hou.parmTuple(ctl_pt.parmTemplate().tags().get(TAG_SOURCE) or "/")
    if src is not None and _is_ramp(src) and not is_controls_node(src.node()):
        link = _ramp_link(src)                      # (a ramp unlinked by hand is left alone)
        if link is not None and _pt_path(link) == _pt_path(ctl_pt):
            rpts.setdefault(_pt_path(src), src)     # Houdini may not list it after an Undo
    for rpt in rpts.values():
        rp = rpt[0]
        try:
            if counts and (_pure_ref(rp) is not None or
                           len(rp.multiParmInstances()) != len(c.multiParmInstances())):
                relock = _ramp_unlocked(rpt)
                try:
                    _link_ramp(rpt, ctl_pt)
                finally:
                    relock()
                fixed += 1
                continue
            for sp in rp.multiParmInstances():
                cp = _point_of(rp, sp, c)
                if cp is None:
                    continue
                r = _pure_ref(sp)
                if r is None or r.path() != cp.path():
                    _link_parm(sp, cp)
                    fixed += 1
        except hou.Error as e:
            _log("ramp sync failed on %s: %s" % (rp.path(), e))
    return fixed


def on_control_changed(kwargs):
    """Parm callback of every control (fires on UI edits, like native callbacks):
    sync ramp points and run the python callbacks of the linked parms."""
    if _BUSY[0]:
        return
    parm = kwargs.get("parm")
    if parm is None:
        return
    try:
        pt = _ramp_of(parm.tuple()) or parm.tuple()
        if not is_control(pt):
            return
        if _is_ramp(pt):
            with _Busy():
                sync_ramp(pt)
        _forward_callbacks(pt)
    except Exception:
        traceback.print_exc()


def press_button(kwargs):
    """Callback of a button control: press the button it was made from (Render to Disk...)."""
    parm = kwargs.get("parm")
    ref = _pure_ref(parm) if parm is not None else None
    if ref is None:
        _msg("The button this control presses is gone (was its node deleted?).", hou.severityType.Warning)
        return
    try:
        ref.pressButton()
    except hou.Error as e:
        _msg("%s: %s" % (ref.path(), e), hou.severityType.Warning)


def _forward_callbacks(ctl_pt):
    ramps, pairs, _cx = consumers(ctl_pt)
    seen = set()
    for tpl, parm in [(r, r[0]) for r in ramps] + [(c.tuple(), c) for c, _p in pairs]:
        key = _pt_path(tpl)
        if key in seen:
            continue
        seen.add(key)
        t = tpl.parmTemplate()
        script = t.scriptCallback()
        if not script or t.scriptCallbackLanguage() != hou.scriptLanguage.Python:
            continue
        try:
            v0 = parm.evalAsString()
        except hou.Error:
            v0 = ""
        kw = {"node": parm.node(), "parm": parm, "parm_name": parm.name(), "parm_tuple": tpl,
              "script_parm": tpl.name(), "script_value0": v0, "script_value": v0,
              "script_multiparm_index": "-1", "script_multiparm_nesting": "0"}
        prev = hou.pwd()
        try:
            hou.setPwd(parm.node())
            exec(compile(script, "<callback %s>" % parm.path(), "exec"),
                 {"hou": hou, "kwargs": kw, "__name__": "__main__"})
        except Exception:
            traceback.print_exc()
            _log("callback of %s failed (see console)" % parm.path())
        finally:
            try:
                hou.setPwd(prev)
            except hou.Error:
                pass


def _restore_consumers(ctl_pt, links):
    """Give every plain consumer the control's state (root and takes), unlinking it.
    Returns ({control leaf path: restored parm path}, [consumer tuples], warnings)."""
    controls = ctl_pt.node()
    ramps, pairs, _cx = links
    warnings = []
    mapping = {}
    prim = _primary(ctl_pt, links)
    snap, w = _snapshot(ctl_pt, controls)
    warnings += w
    for rpt in ramps:
        _restore(rpt, snap)
    for c, p in pairs:
        st, w = _capture(p, controls)
        warnings += w
        _apply(c, st)
    tuples = _consumer_tuples(links)
    prim_path = _pt_path(prim) if prim is not None else None
    for rpt in sorted(ramps, key=lambda t: _pt_path(t) == prim_path):     # primary last = wins
        src, dst = ctl_pt[0], rpt[0]
        mapping[src.path()] = dst.path()
        for sp in src.multiParmInstances():
            dp = _point_of(src, sp, dst)
            if dp is not None:
                mapping[sp.path()] = dp.path()
    for c, p in sorted(pairs, key=lambda cp: _pt_path(cp[0].tuple()) == prim_path):
        mapping[p.path()] = c.path()
    if prim is not None:
        mapping[_pt_path(ctl_pt)] = _pt_path(prim)
    for take in _takes_including(ctl_pt):
        def per_take():
            tsnap, _w = _snapshot(ctl_pt, controls)
            for cpt in tuples:
                if not take.hasParmTuple(cpt):
                    take.addParmTuple(cpt)
                if _is_ramp(cpt):
                    _restore(cpt, tsnap)
            for c, p in pairs:
                st, _w = _capture(p, controls)
                _apply(c, st)
        try:
            _in_take(take, per_take)
        except hou.Error as e:
            warnings.append("take '%s': %s" % (take.name(), e))
    return mapping, tuples, warnings


# --------------------------------------------------------------------------- #
#  Menus (proxy) and conditionals
# --------------------------------------------------------------------------- #

def _menu_script_of(t):
    try:
        return t.itemGeneratorScript() if hasattr(t, "itemGeneratorScript") else ""
    except hou.Error:
        return ""


def _menu_items_of(parm):
    """Flat [token, label, ...] of a parm's menu, evaluating dynamic menu scripts."""
    t = parm.parmTemplate()
    script = _menu_script_of(t)
    if not script:
        out = []
        for tok, lab in zip(t.menuItems(), t.menuLabels()):
            out += [tok, lab]
        return out
    kw = {"node": parm.node(), "parm": parm, "parm_name": parm.name(),
          "script_parm": parm.tuple().name(), "script_multiparm_index": "-1",
          "script_multiparm_nesting": "0"}
    lang = t.itemGeneratorScriptLanguage()
    if lang == hou.scriptLanguage.Python:
        ns = {"hou": hou, "kwargs": kw}
        src = script.strip()
        try:
            res = eval(compile(src, "<menu %s>" % parm.path(), "eval"), ns)
        except SyntaxError:
            body = "\n".join("    " + line for line in script.splitlines())
            exec(compile("def __controls_menu(kwargs):\n" + body, "<menu %s>" % parm.path(), "exec"), ns)
            res = ns["__controls_menu"](kw)
    else:
        res = shlex.split(hou.hscript(script)[0])
    return [str(x) for x in (res or [])]


def _make_proxy_menu(t, tags, src_parm):
    try:
        cache = _menu_items_of(src_parm)
    except Exception:
        cache = []
    t.setItemGeneratorScript(MENU_SCRIPT)
    t.setItemGeneratorScriptLanguage(hou.scriptLanguage.Python)
    tags[TAG_MENU] = "proxy"
    tags[TAG_MENU_CACHE] = json.dumps(cache)
    return t, tags


def proxy_menu(kwargs):
    """Item generator of controls whose source has a dynamic menu: ask the source."""
    parm = kwargs.get("parm")
    try:
        cache = json.loads(parm.parmTemplate().tags().get(TAG_MENU_CACHE) or "[]")
    except Exception:
        cache = []
    try:
        pt = parm.tuple()
        prim = _primary(pt)
        if prim is None:
            return cache
        names = [p.name() for p in pt]
        idx = names.index(parm.name()) if parm.name() in names else 0
        src = prim[idx] if idx < len(prim) else prim[0]
        items = _menu_items_of(src)
        return items or cache
    except Exception:
        return cache


_COND_RE = re.compile(r"(^|[{\s])([A-Za-z_][A-Za-z0-9_]*)(\s*)(==|!=|<=|>=|<|>|=~|!~)")


def _translate_cond(cond, src_node, controls):
    """Rewrite a source conditional to control names; '' if not every parm is a control."""
    if not cond or src_node is None:
        return ""
    ok = [True]

    def sub(m):
        name = m.group(2)
        p = src_node.parm(name)
        tpl = src_node.parmTuple(name)
        leaf = p if p is not None else (tpl[0] if tpl is not None else None)
        ref = _pure_ref(leaf) if leaf is not None else None
        if ref is None or ref.node().path() != controls.path():
            ok[0] = False
            return m.group(0)
        new = ref.name() if p is not None else ref.tuple().name()
        return m.group(1) + new + m.group(3) + m.group(4)

    out = _COND_RE.sub(sub, cond)
    return out if ok[0] else ""


def _refresh_conditionals(controls):
    ptg = controls.parmTemplateGroup()
    changed = False
    for t in list(_iter_templates(ptg)):
        if not _is_tool_template(t):
            continue
        try:
            conds = json.loads(t.tags().get(TAG_COND) or "{}")
        except ValueError:
            conds = {}
        if not any(conds.values()):
            continue                      # the source had none; one set by hand on the control stays
        pt = controls.parmTuple(t.name())
        prim = _primary(pt) if pt is not None else None
        src_node = prim.node() if prim is not None else None
        dirty = False
        current = t.conditionals()
        for key, ctype in (("disable", hou.parmCondType.DisableWhen), ("hide", hou.parmCondType.HideWhen)):
            new = _translate_cond(conds.get(key, ""), src_node, controls)
            if current.get(ctype, "") != new:
                t.setConditional(ctype, new)
                dirty = True
        if dirty:
            ptg.replace(t.name(), t)
            changed = True
    if changed:
        controls.setParmTemplateGroup(ptg)


# --------------------------------------------------------------------------- #
#  Templates, names, sections
# --------------------------------------------------------------------------- #

def _parm_base(name):
    if name.startswith("xn__"):
        try:
            dec = hou.text.decode(name)
            name = dec.split(":")[-1] or dec
        except Exception:
            pass
    return name


def _sanitize(s):
    s = re.sub(r"[^A-Za-z0-9_]", "_", s) or "ctl"
    return "p_" + s if s[0].isdigit() else s


def _auto_name(pt):
    return _sanitize("%s_%s" % (pt.node().name(), _parm_base(pt.name())))


def _auto_label(pt, in_section):
    desc = pt.description()
    return desc if in_section else "%s (%s)" % (desc, pt.node().name())


_SUFFIXES = ("", "x", "y", "z", "w", "r", "g", "b", "a", "1", "2", "3", "4", "u", "v")


_SCHEME_SUFFIXES = {"XYZW": ("x", "y", "z", "w"), "XYWH": ("x", "y", "w", "h"), "UVW": ("u", "v", "w"),
                    "RGBA": ("r", "g", "b", "a"), "MinMax": ("min", "max"), "MaxMin": ("max", "min"),
                    "StartEnd": ("start", "end"), "BeginEnd": ("begin", "end")}


def _component_names(t, name):
    """Names of the parms template t makes when it is called `name` (a ramp: its count parm)."""
    n = 1 if t.type() == _T.Ramp else t.numComponents()
    if n == 1:
        return [name]
    sfx = _SCHEME_SUFFIXES.get(t.namingScheme().name())
    if sfx is None:
        return [name + str(i + 1) for i in range(n)]
    return [name + x for x in sfx[:n]]


def _owned_by(p, owner):
    """p (parm or tuple) is part of the parm tuple called `owner`, ramp points included."""
    if owner is None:
        return False
    pt = p if isinstance(p, hou.ParmTuple) else p.tuple()
    ramp = _ramp_of(pt)
    return pt.name() == owner or (ramp is not None and ramp.name() == owner)


def _name_taken(node, ptg, name, ignore=None, reserved=()):
    """`name` or a component name made from it is used by a parm other than the tuple `ignore`
    (or by a parm that is about to be made: `reserved`)."""
    if any(name + x in reserved for x in _SUFFIXES):
        return True
    t = ptg.find(name)
    if t is not None and t.name() != ignore:
        return True
    for s in _SUFFIXES:
        for p in (node.parm(name + s), node.parmTuple(name + s)):
            if p is not None and not _owned_by(p, ignore):
                return True
    return False


def _unique_name(node, ptg, base, ignore=None, reserved=()):
    base = _sanitize(base)
    name, i = base, 1
    while _name_taken(node, ptg, name, ignore, reserved):
        name = "%s_%d" % (base, i)
        i += 1
    return name


def _make_template(src_pt, name, in_section):
    src_parm = src_pt[0]
    t = src_pt.parmTemplate()
    warnings = []
    if not _addable_type(t):
        raise ControlsError("'%s': parameters of type %s can't be added."
                            % (src_pt.name(), t.type().name()))
    button = t.type() == _T.Button
    orig_conds = t.conditionals()
    orig_callback = t.scriptCallback()
    orig_cb_lang = t.scriptCallbackLanguage()
    t.setName(name)
    t.setLabel(_auto_label(src_pt, in_section))
    t.hide(False)
    t.setJoinWithNext(False)
    for ct in (hou.parmCondType.DisableWhen, hou.parmCondType.HideWhen):
        try:
            t.setConditional(ct, "")
        except hou.Error:
            pass
    t.setScriptCallback(_callback_of(t))
    t.setScriptCallbackLanguage(hou.scriptLanguage.Python)
    if orig_callback and orig_cb_lang != hou.scriptLanguage.Python and not button:
        warnings.append("hscript callback of %s is not forwarded" % src_pt.name())
    try:
        t.setDefaultExpression(tuple("" for _ in range(t.numComponents())))
    except (AttributeError, hou.Error, TypeError):
        pass

    tags = dict(t.tags())
    for k in list(tags):
        if k.startswith("script_") or k in ("autoscope",) or k.startswith("ik_controls_"):
            tags.pop(k)
    if _has_menu(t):
        if _menu_script_of(t):
            t, tags = _make_proxy_menu(t, tags, src_parm)
        else:
            tags[TAG_MENU] = "static"
    if button:
        tags[TAG_BUTTON] = "1"
    tags[TAG_ID] = _new_id()
    tags[TAG_SOURCE] = _pt_path(src_pt)
    tags[TAG_AUTOLABEL] = "1"
    tags[TAG_AUTONAME] = "1"
    tags[TAG_COND] = json.dumps({
        "disable": orig_conds.get(hou.parmCondType.DisableWhen, ""),
        "hide": orig_conds.get(hou.parmCondType.HideWhen, "")})
    t.setTags(tags)
    return t, warnings


def _folders(controls):
    """[(folder_template, label_path)] of visible folders, main folder first."""
    out = []

    def walk(templates, prefix):
        for t in templates:
            if t.type() == _T.Folder and not t.isHidden():
                try:
                    is_multi = t.folderType() in (hou.folderType.MultiparmBlock, hou.folderType.ScrollingMultiparmBlock,
                                                  hou.folderType.TabbedMultiparmBlock)
                except AttributeError:
                    is_multi = False
                if is_multi:
                    continue
                label = prefix + t.label()
                out.append((t, label))
                walk(t.parmTemplates(), label + " / ")

    walk(controls.parmTemplateGroup().entries(), "")
    out.sort(key=lambda x: x[0].name() != MAIN_FOLDER)
    return out


def _section_of_node(ptg, node, folder_name=None):
    """(sid, folder_name) of the section holding controls of `node`: its header names the
    node, or one of its controls comes from the node."""
    path = node.path()
    headers, owned = [], set()
    for t in _iter_templates(ptg):
        tags = t.tags()
        if tags.get(TAG_HEADER) == "label":
            headers.append((t.name(), tags.get(TAG_SECTION), tags.get(TAG_SECTION_NODE) == path))
        elif tags.get(TAG_SECTION) and tags.get(TAG_SOURCE, "").rsplit("/", 1)[0] == path \
                and _is_tool_template(t):
            owned.add(tags.get(TAG_SECTION))
    for name, sid, named in headers:
        if named or sid in owned:
            f = _containing(ptg, name)
            fname = f.name() if f is not None else None
            if folder_name is None or fname == folder_name:
                return sid, fname
    return None, None


def _place(ptg, tmpl, folder_name, src_node, group):
    """Insert tmpl into ptg (into its node's section when grouping)."""
    if folder_name is None and group:
        _sid, fname = _section_of_node(ptg, src_node)
        folder_name = fname
    folder = ptg.find(folder_name or MAIN_FOLDER) or ptg.find(MAIN_FOLDER)
    fname = folder.name()
    if not group:
        ptg.appendToFolder(ptg.find(fname), tmpl)
        return
    sid, _f = _section_of_node(ptg, src_node, folder.name())
    entries = list(folder.parmTemplates())
    tags = dict(tmpl.tags())
    if sid is not None:
        idx = next(i for i, e in enumerate(entries) if e.tags().get(TAG_SECTION) == sid
                   and e.tags().get(TAG_HEADER) == "label")
        j = idx
        while j + 1 < len(entries) and entries[j + 1].tags().get(TAG_SECTION) == sid \
                and entries[j + 1].tags().get(TAG_HEADER) != "sep":
            j += 1
        tags[TAG_SECTION] = sid
        tmpl.setTags(tags)
        ptg.insertAfter(entries[j].name(), tmpl)
        return
    sid = _new_id()
    new = []
    if entries:
        sep = hou.SeparatorParmTemplate("ctlsep_" + sid)
        sep.setTags({TAG_SECTION: sid, TAG_HEADER: "sep"})
        new.append(sep)
    hdr = hou.LabelParmTemplate("ctlhdr_" + sid, src_node.name(), column_labels=("",))
    hdr.setTags({TAG_SECTION: sid, TAG_HEADER: "label", TAG_SECTION_NODE: src_node.path()})
    new.append(hdr)
    tags[TAG_SECTION] = sid
    tmpl.setTags(tags)
    for t in new + [tmpl]:
        ptg.appendToFolder(ptg.find(fname), t)       # re-find: templates from find() are copies


def _containing(ptg, name):
    try:
        return ptg.containingFolder(name)
    except hou.Error:
        return None


def _tidy_sections(ptg):
    """Remove headers/separators of sections without controls; no leading separators."""
    live = {t.tags().get(TAG_SECTION) for t in _iter_templates(ptg) if _is_tool_template(t)}
    for t in list(_iter_templates(ptg)):
        tags = t.tags()
        if tags.get(TAG_HEADER) and tags.get(TAG_SECTION) not in live:
            ptg.remove(t.name())
    folders = [None] + [t.name() for t in _iter_templates(ptg) if t.type() == _T.Folder]
    for fname in folders:
        kids = list(ptg.entries()) if fname is None else list(ptg.find(fname).parmTemplates())
        vis = [k for k in kids if not k.isHidden()]
        if vis and vis[0].tags().get(TAG_HEADER) == "sep":
            ptg.remove(vis[0].name())


def _drop_template(ptg, name, tidy=True):
    """Remove a control template and its section if it became empty (tidy=False: the caller
    tidies once after dropping many)."""
    if ptg.find(name) is None:
        return
    ptg.remove(name)
    if tidy:
        _tidy_sections(ptg)


def _sync_labels(controls):
    """Keep auto labels, source tags and section headers in sync with renamed nodes."""
    ptg = controls.parmTemplateGroup()
    changed = False
    first_node_of_section = {}
    watched = set()
    for t in list(_iter_templates(ptg)):
        if not _is_tool_template(t):
            continue
        pt = controls.parmTuple(t.name())
        if pt is None:
            continue
        prim = _primary(pt)
        if prim is None:
            continue
        if prim.node().sessionId() not in watched:
            watched.add(prim.node().sessionId())
            _watch_source(prim.node())
        tags = dict(t.tags())
        dirty = False
        path = _pt_path(prim)
        if tags.get(TAG_SOURCE) != path:
            tags[TAG_SOURCE] = path
            dirty = True
        sid = tags.get(TAG_SECTION)
        if sid:
            first_node_of_section.setdefault(sid, prim.node())
        if tags.get(TAG_AUTOLABEL) == "1":
            label = _auto_label(prim, bool(sid))
            if t.label() != label:
                t.setLabel(label)
                dirty = True
        if dirty:
            t.setTags(tags)
            ptg.replace(t.name(), t)
            changed = True
    for t in list(_iter_templates(ptg)):
        tags = t.tags()
        if tags.get(TAG_HEADER) != "label":
            continue
        n = first_node_of_section.get(tags.get(TAG_SECTION))
        if n is not None and (t.label() != n.name() or tags.get(TAG_SECTION_NODE) != n.path()):
            t.setLabel(n.name())
            nt = dict(tags)
            nt[TAG_SECTION_NODE] = n.path()
            t.setTags(nt)
            ptg.replace(t.name(), t)
            changed = True
    if changed:
        controls.setParmTemplateGroup(ptg)
    return changed


def _ik_controls_source_event(**kwargs):
    import ik_controls
    ik_controls._source_renamed(**kwargs)


def _watch_source(node):
    """A node with a control: its new name goes to the labels and group headers right away."""
    try:
        for _types, cb in node.eventCallbacks():
            if getattr(cb, "__name__", "") == "_ik_controls_source_event":
                return
        node.addEventCallback((hou.nodeEventType.NameChanged,), _ik_controls_source_event)
    except hou.Error:
        pass


def _source_renamed(event_type=None, node=None, **kwargs):
    if not _BUSY[0]:
        _defer(("names",), _names_changed, skip_now=True)


def _names_changed():
    """Labels, group headers and source tags after a node was renamed (also by its Undo / Redo).
    They follow the node names alone, so undo is off: one Ctrl+Z takes back the rename, and this
    runs again for the old name."""
    for c in all_controls():
        with _Busy():
            with hou.undos.disabler():
                changed = _sync_labels(c)
            if changed:
                _relink(c)                            # a template change: see _referrers


# --------------------------------------------------------------------------- #
#  Core operations (no UI)
# --------------------------------------------------------------------------- #

def check_addable(pt):
    node = pt.node()
    if is_controls_node(node):
        raise ControlsError("'%s' is already on the Controls node." % pt.name())
    t = pt.parmTemplate()
    if not _addable_type(t):
        raise ControlsError("'%s': %s parameters can't be added." % (pt.name(), t.type().name()))
    if node.isInsideLockedHDA():
        raise ControlsError("'%s' is inside a locked asset." % node.path())
    for p in _leaves(pt):
        if p.isLocked():
            raise ControlsError("'%s' is locked." % p.name())


def _after_change(controls):
    ptg = controls.parmTemplateGroup()
    before = [t.name() for t in _iter_templates(ptg)]
    _tidy_sections(ptg)
    if [t.name() for t in _iter_templates(ptg)] != before:
        controls.setParmTemplateGroup(ptg)
    _sync_labels(controls)
    _refresh_conditionals(controls)
    _save_registry(controls)


def add(pt, bake_foreign_links=False, folder=None, group=None):
    """Promote parm tuple `pt`. Returns (control_tuple, created: bool, warnings)."""
    existing = linked_control(pt)
    if existing is not None:
        return existing, False, []
    check_addable(pt)
    if bake_foreign_links:
        with _Busy():
            for p, _ in foreign_links(pt):
                v = p.evalAsString() if _is_string(p) else p.eval()
                p.deleteAllKeyframes()
                p.set(v)
    (_pt, ctl, warnings), = add_many([pt], folder=folder, group=group)
    return ctl, True, warnings


def add_many(pts, folder=None, group=None):
    """Promote parm tuples with one change of the Controls template group and one whole-node
    pass (both get slow with many controls). Linked ones are skipped; any that can't be added
    raises. Returns [(source tuple, control tuple, warnings)]."""
    todo, seen = [], set()
    for pt in pts:
        if _pt_path(pt) in seen or linked_control(pt) is not None:
            continue
        check_addable(pt)
        seen.add(_pt_path(pt))
        todo.append(pt)
    if not todo:
        return []
    group = group_by_node() if group is None else group
    with _Busy():
        controls = primary_controls(create=True)
        ptg = controls.parmTemplateGroup()
        plan, reserved = [], set()
        for pt in todo:
            name = _unique_name(controls, ptg, _auto_name(pt), reserved=reserved)
            tmpl, w = _make_template(pt, name, in_section=group)
            _place(ptg, tmpl, folder, pt.node(), group)
            reserved.update(_component_names(tmpl, name))
            plan.append((pt, name, list(w), _values(pt), _takes_including(pt)))
        controls.setParmTemplateGroup(ptg)

        for pt, name, warnings, before, takes in plan:
            src_node = pt.node()
            ctl = controls.parmTuple(name)
            if _is_button(pt):
                # nothing to move over: the control points at the button and presses it
                ctl[0].setExpression('ch("%s")' % pt[0].path(), hou.exprLanguage.Hscript)
                continue
            snap, w = _snapshot(pt, src_node)
            warnings += w
            _restore(ctl, snap)
            _link(pt, ctl)
            for take in takes:
                def per_take():
                    take.addParmTuple(ctl)
                    tsnap, _w = _snapshot(pt, src_node)
                    _restore(ctl, tsnap)
                    take.removeParmTuple(pt)
                try:
                    _in_take(take, per_take)
                except hou.Error as e:
                    warnings.append("take '%s': %s" % (take.name(), e))
            after = _values(pt)
            if not _same(before, after):
                warnings.append("value changed after moving to Controls: %s -> %s" % (_fmt(before), _fmt(after)))
        _after_change(controls)
    return [(pt, controls.parmTuple(name), warnings) for pt, name, warnings, _b, _t in plan]


def split(pt, folder=None, group=None):
    """Give pt its own control when its current control is shared with other nodes."""
    old = linked_control(pt)
    if old is None:
        return add(pt, folder=folder, group=group)
    group = group_by_node() if group is None else group
    with _Busy():
        controls = old.node()
        _ensure(controls)
        ptg = controls.parmTemplateGroup()
        t = old.parmTemplate()
        name = _unique_name(controls, ptg, _auto_name(pt))
        t.setName(name)
        tags = dict(t.tags())
        tags.pop(TAG_SECTION, None)
        tags[TAG_ID] = _new_id()
        tags[TAG_SOURCE] = _pt_path(pt)
        tags[TAG_AUTONAME] = "1"
        t.setTags(tags)
        if tags.get(TAG_AUTOLABEL) == "1":
            t.setLabel(_auto_label(pt, group))
        old_name = old.name()
        _place(ptg, t, folder, pt.node(), group)
        controls.setParmTemplateGroup(ptg)
        # parm handles point at an index: after setParmTemplateGroup fetch them again by name
        old = controls.parmTuple(old_name)
        ctl = controls.parmTuple(name)
        snap, warnings = _snapshot(old, controls)
        _restore(ctl, snap)
        for take in _takes_including(old):
            def per_take():
                take.addParmTuple(ctl)
                tsnap, _w = _snapshot(old, controls)
                _restore(ctl, tsnap)
            _in_take(take, per_take)
        _link(pt, ctl)
        _after_change(controls)
    return controls.parmTuple(name), True, warnings


def _redirect_map(ctl_pt, mapping):
    keys = {p.path() for p in _leaves(ctl_pt)} | {_pt_path(ctl_pt)}
    return {k: v for k, v in mapping.items() if k in keys}


def _unlink_complex(complex_, mapping, bake):
    """Point complex consumers at the restored parms; bake whatever can't be redirected."""
    for c in complex_:
        _rewrite_refs([c], lambda ab: mapping.get(ab))
    baked = []
    if bake:
        for c in complex_:
            still = any(_literal_to_abs_parm(c.node(), v) in mapping
                        for e, lang in _parm_exprs(c) for _s, _e, _p, _q, v in _string_literals(e, lang) if v)
            if still:
                v = c.evalAsString() if _is_string(c) else c.eval()
                with _Unlocked(c):
                    c.deleteAllKeyframes()
                    c.set(v)
                baked.append(c)
    return baked


def remove(ctl_pt, bake_complex=True):
    """Move control state back into all linked parms, unlink, delete control.
    Returns (restored_count, warnings)."""
    if not is_control(ctl_pt):
        raise ControlsError("'%s' is not a control." % ctl_pt.name())
    controls = ctl_pt.node()
    with _Busy():
        _ensure(controls)
        n, warnings = _unlink_control(controls.parmTuple(ctl_pt.name()), bake_complex)
        ptg = controls.parmTemplateGroup()
        _drop_template(ptg, ctl_pt.name())
        controls.setParmTemplateGroup(ptg)
        _after_change(controls)
    return n, warnings


def _unlink_control(ctl_pt, bake_complex=True):
    """remove() without deleting the template: every consumer gets the control's state back."""
    if _is_button(ctl_pt):
        return len(consumers(ctl_pt)[1]), []         # a button has nothing to give back
    before = _values(ctl_pt)
    links = consumers(ctl_pt)
    prim = _primary(ctl_pt, links)
    mapping, tuples, warnings = _restore_consumers(ctl_pt, links)
    baked = _unlink_complex(links[2], _redirect_map(ctl_pt, mapping), bake_complex)
    for c in baked:
        warnings.append("baked %s (it used the control inside an expression)" % c.path())
    if prim is not None:
        after = _values(prim)
        if not _same(before, after):
            warnings.append("%s changed after restoring: %s -> %s" % (_pt_path(prim), _fmt(before), _fmt(after)))
    return len(tuples), warnings


def _dissolve(controls, remove_templates=True):
    count, warnings = 0, []
    for ctl in controls_of(controls):
        if _is_button(ctl):
            continue                                  # a button has nothing to give back
        links = consumers(ctl)
        mapping, tuples, w = _restore_consumers(ctl, links)
        warnings += w
        _unlink_complex(links[2], _redirect_map(ctl, mapping), True)
        count += len(tuples)
    if remove_templates:
        ptg = controls.parmTemplateGroup()
        for ctl in controls_of(controls):
            _drop_template(ptg, ctl.name(), tidy=False)
        _tidy_sections(ptg)
        controls.setParmTemplateGroup(ptg)
    return count, warnings


def remove_all(delete_node=True):
    """Dissolve every Controls node. Returns number of restored parameters."""
    total, warnings = 0, []
    with _Busy():
        for controls in all_controls():
            _ensure(controls)
            n, w = _dissolve(controls, remove_templates=True)
            total += n
            warnings += w
            _save_registry(controls)
            if delete_node and not _user_leftovers(controls):
                controls.destroy()
    return total, warnings


def _compatible(a_pt, b_pt):
    a, b = a_pt.parmTemplate(), b_pt.parmTemplate()
    if a.type() == _T.Ramp or b.type() == _T.Ramp:
        if not (a.type() == _T.Ramp and b.type() == _T.Ramp and a.parmType() == b.parmType()):
            return "a ramp can only be linked to a ramp of the same kind"
        return None
    if (a.type() in _STRINGISH) != (b.type() in _STRINGISH):
        return "string and numeric parameters can't be linked"
    if a.type() not in _NUMERIC | _STRINGISH or b.type() not in _NUMERIC | _STRINGISH:
        return "unsupported parameter type"
    if len(a_pt) != len(b_pt):
        return "the control has %d component(s), the copied parameter %d" % (len(a_pt), len(b_pt))
    return None


def link_to(ctl_pt, target_pt, takeover=False):
    """Retarget: the control drives target_pt; parms it drove so far keep their current state.
    Returns warnings."""
    if not is_control(ctl_pt):
        raise ControlsError("'%s' is not a control." % ctl_pt.name())
    if is_controls_node(target_pt.node()):
        raise ControlsError("The copied parameter is on a Controls node.")
    check_addable(target_pt)
    other = linked_control(target_pt)
    if other is not None and _pt_path(other) == _pt_path(ctl_pt):
        return ["already linked"]
    if other is not None and not takeover:
        raise ControlsError("'%s' is already driven by control '%s'." % (target_pt.name(), other.name()))
    why = _compatible(ctl_pt, target_pt)
    if why:
        raise ControlsError("Can't link: " + why + ".")
    controls = ctl_pt.node()
    warnings = []
    with _Busy():
        _ensure(controls)
        ctl_pt = controls.parmTuple(ctl_pt.name())
        name = ctl_pt.name()
        before = _values(ctl_pt)
        links = consumers(ctl_pt)
        mapping, _tuples, w = _restore_consumers(ctl_pt, links)
        warnings += w
        takes = _takes_including(ctl_pt)
        snap, w = _snapshot(ctl_pt, controls)
        take_snaps = {}
        for take in takes:
            take_snaps[take.name()] = _in_take(take, lambda: _snapshot(ctl_pt, controls)[0])

        old_t = ctl_pt.parmTemplate()
        old_tags = old_t.tags()
        new_t, w = _make_template(target_pt, name, in_section=bool(old_tags.get(TAG_SECTION)))
        warnings += w
        tags = dict(new_t.tags())
        for k in (TAG_ID, TAG_SECTION, TAG_AUTOLABEL, TAG_AUTONAME):
            if k in old_tags:
                tags[k] = old_tags[k]
        new_t.setTags(tags)
        if old_tags.get(TAG_AUTOLABEL) == "0":
            new_t.setLabel(old_t.label())
        ptg = controls.parmTemplateGroup()
        old_name = name
        if any((controls.parm(c) is not None or controls.parmTuple(c) is not None)
               and not _owned_by(controls.parm(c) or controls.parmTuple(c), old_name)
               for c in _component_names(new_t, name)):
            # e.g. a color (r, g, b) on control 'p' would make 'pr', the name of another control
            name = _unique_name(controls, ptg, _auto_name(target_pt), ignore=old_name)
            new_t.setName(name)
        ptg.replace(old_name, new_t)
        controls.setParmTemplateGroup(ptg)
        ctl_pt = controls.parmTuple(name)
        _restore(ctl_pt, snap)
        for take in takes:
            def per_take(tn=take.name()):
                t = hou.takes.findTake(tn)
                if not t.hasParmTuple(ctl_pt):
                    t.addParmTuple(ctl_pt)
                _restore(ctl_pt, take_snaps[tn])
            _in_take(take, per_take)
        _link(target_pt, ctl_pt)
        for take in _takes_including(target_pt):
            _in_take(take, lambda: take.removeParmTuple(target_pt))
        # other expressions that used the control keep using it (it still exists)
        if old_tags.get(TAG_AUTONAME, "1") == "1":
            desired = _unique_name(controls, controls.parmTemplateGroup(), _auto_name(target_pt), ignore=name)
            if desired != name:
                _rename_internal(ctl_pt, desired, keep_auto=True)
        _after_change(controls)
        ctl_pt = controls.parmTuple(_current_ids(controls).get(old_tags.get(TAG_ID), name)) or ctl_pt
        after = _values(target_pt)
        if not _same(before, after):
            warnings.append("%s evaluates differently: %s -> %s" % (_pt_path(target_pt), _fmt(before), _fmt(after)))
    return warnings


def _fresh(parms_by_path):
    """Parms again from their paths: a hou.Parm points at an index, which shifts when
    setParmTemplateGroup adds or removes parms before it."""
    return [p for p in (hou.parm(path) for path in parms_by_path) if p is not None]


def _rename_internal(ctl_pt, new_name, keep_auto=False):
    """Rename a control and move every reference over. The control is made under the new name
    next to the old one, references move, the old one goes last: a reference is never left
    dangling. (A dangling ramp count rebuilds the source ramp's points; and Undo, which runs
    backwards, would bring the old expressions back before their parms, so Houdini would not
    see them as references any more.)"""
    controls = ctl_pt.node()
    old = ctl_pt.name()
    ptg = controls.parmTemplateGroup()
    t = ptg.find(old)
    if any(controls.parm(c) is not None or controls.parmTuple(c) is not None
           for c in _component_names(t, new_name)):
        # the new name collides with the control's own parms (t -> tx): go through a free name
        tmp = _unique_name(controls, ptg, "tmp_" + new_name)
        return _rename_internal(_rename_internal(ctl_pt, tmp, keep_auto), new_name, keep_auto)
    leaves = _leaves(ctl_pt)
    old_paths = [p.path() for p in leaves]
    refs = {}
    for c, _p in _referrers(ctl_pt).values():
        if c.node().path() != controls.path() or not c.name().startswith(old):
            refs[c.path()] = c
    snap, _w = _snapshot(ctl_pt, controls)
    takes = _takes_including(ctl_pt)
    take_snaps = {tk.name(): _in_take(tk, lambda: _snapshot(ctl_pt, controls)[0]) for tk in takes}
    t.setName(new_name)
    if not keep_auto:
        tags = dict(t.tags())
        tags[TAG_AUTONAME] = "0"
        t.setTags(tags)
    ptg.insertAfter(old, t)
    controls.setParmTemplateGroup(ptg)
    new_pt = controls.parmTuple(new_name)
    _restore(new_pt, snap)
    for tn, s in take_snaps.items():
        def per_take(tn=tn, s=s):
            tk = hou.takes.findTake(tn)
            if not tk.hasParmTuple(new_pt):
                tk.addParmTuple(new_pt)
            _restore(new_pt, s)
        _in_take(hou.takes.findTake(tn), per_take)
    base = controls.path() + "/"
    mapping = dict(zip(old_paths, [p.path() for p in _leaves(new_pt)]))   # same order, same count
    mapping[base + old] = base + new_name
    _rewrite_refs(_fresh(refs), lambda ab: mapping.get(ab))
    ptg = controls.parmTemplateGroup()
    ptg.remove(old)
    controls.setParmTemplateGroup(ptg)
    return controls.parmTuple(new_name)


def rename(pt, label=None, name=None):
    """Rename a control (label and/or internal name, references are rewritten)
    or the label of any spare parm."""
    node = pt.node()
    if not is_control(pt):
        if name:
            raise ControlsError("Only controls can change their internal name.")
        ptg = node.parmTemplateGroup()
        t = ptg.find(pt.name())
        if t is None or not pt[0].isSpare():
            raise ControlsError("Only controls / spare parameters can be renamed.")
        t.setLabel(label)
        ptg.replace(pt.name(), t)
        node.setParmTemplateGroup(ptg)
        return pt
    with _Busy():
        _ensure(node)
        pt = node.parmTuple(pt.name())
        if name and name != pt.name():
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
                raise ControlsError("'%s' is not a valid parameter name." % name)
            if _name_taken(node, node.parmTemplateGroup(), name, ignore=pt.name()):
                raise ControlsError("'%s' is already used on %s." % (name, node.path()))
            pt = _rename_internal(pt, name)
        if label is not None and label != pt.parmTemplate().label():
            ptg = node.parmTemplateGroup()
            t = ptg.find(pt.name())
            t.setLabel(label)
            tags = dict(t.tags())
            tags[TAG_AUTOLABEL] = "0"
            t.setTags(tags)
            ptg.replace(pt.name(), t)
            node.setParmTemplateGroup(ptg)
        _after_change(node)
    return node.parmTuple(pt.name())


def source_nodes(ctl_pt):
    ramps, parms, complex_ = consumers(ctl_pt)
    nodes = {}
    for x in ramps:
        nodes[x.node().path()] = x.node()
    for c, _ in parms:
        nodes[c.node().path()] = c.node()
    for c in complex_:
        nodes.setdefault(c.node().path(), c.node())
    return list(nodes.values())


def source_parm(ctl_pt, node):
    for pt in _consumer_tuples(consumers(ctl_pt)):
        if pt.node().path() == node.path():
            return pt
    return None


def reconcile(controls, write=True):
    """Repair links broken by renaming controls outside the tool; report controls removed there."""
    current = _current_ids(controls)
    stored = _registry(controls)
    renamed = {stored[i]: current[i] for i in current if i in stored and stored[i] != current[i]}
    removed = {i: stored[i] for i in stored if i not in current}
    result = {"repaired": 0, "lost": [], "renamed": renamed, "removed": removed}
    if not renamed and not removed:
        if stored != current and write:
            _save_registry(controls)
        return result
    refs = _references_to(controls)
    broken = [(p, ab) for p, ab, ok in refs if not ok]
    if renamed and broken and write:
        cpath = controls.path()

        def fn(ab):
            if ab.rsplit("/", 1)[0] != cpath:
                return None
            seg = ab.rsplit("/", 1)[1]
            if controls.parm(seg) is not None or controls.parmTuple(seg) is not None:
                return None
            for old in sorted(renamed, key=len, reverse=True):
                if seg.startswith(old):
                    new = renamed[old]
                    key = _point_key(old, seg)
                    for cand in [new + seg[len(old):]] + ([_point_name(new, key)] if key else []):
                        if controls.parm(cand) is not None or controls.parmTuple(cand) is not None:
                            return cpath + "/" + cand
            return None
        with hou.undos.group("IK Controls: repair links"):          # one Ctrl+Z, not one per parm
            result["repaired"] = _rewrite_refs(list({p.path(): p for p, _ in broken}.values()), fn)
        refs = _references_to(controls)
        broken = [(p, ab) for p, ab, ok in refs if not ok]
    if removed:
        names = list(removed.values())
        result["lost"] = [p for p, ab in broken if any(ab.rsplit("/", 1)[1].startswith(n) for n in names)]
    if write:
        _save_registry(controls)
    return result


def orphans(controls):
    return [pt for pt in controls_of(controls)
            if not any(consumers(pt))]


def broken_links():
    """[(parm, missing_path)] across all Controls nodes."""
    out = []
    for c in all_controls():
        out += [(p, ab) for p, ab, ok in _references_to(c) if not ok]
    return out


def _merge_into(primary, extra):
    """Move tool controls from `extra` to `primary`, rewriting every reference."""
    moved = 0
    group = group_by_node()
    for ctl_name in [pt.name() for pt in controls_of(extra)]:
        ctl = extra.parmTuple(ctl_name)
        if ctl is None:
            continue
        links = consumers(ctl)
        prim = _primary(ctl, links)
        refs = {c.path(): c for c, _p in _referrers(ctl).values() if c.node().path() != extra.path()}
        snap, _w = _snapshot(ctl, extra)
        t = ctl.parmTemplate()
        tags = dict(t.tags())
        ptg = primary.parmTemplateGroup()
        base = _auto_name(prim) if (prim is not None and tags.get(TAG_AUTONAME, "1") == "1") else ctl.name()
        name = _unique_name(primary, ptg, base)
        t.setName(name)
        tags.pop(TAG_SECTION, None)
        if tags.get(TAG_ID) in _current_ids(primary):
            tags[TAG_ID] = _new_id()
        t.setTags(tags)
        if prim is not None and tags.get(TAG_AUTOLABEL, "1") == "1":
            t.setLabel(_auto_label(prim, group))
        _place(ptg, t, None, prim.node() if prim is not None else extra, group and prim is not None)
        primary.setParmTemplateGroup(ptg)
        new_pt = primary.parmTuple(name)
        _restore(new_pt, snap)
        old_base, new_base = _pt_path(ctl), _pt_path(new_pt)
        mapping = dict(zip([p.path() for p in _leaves(ctl)], [p.path() for p in _leaves(new_pt)]))
        mapping[old_base] = new_base
        _rewrite_refs(_fresh(refs), lambda ab: mapping.get(ab))
        eptg = extra.parmTemplateGroup()
        _drop_template(eptg, ctl.name())
        extra.setParmTemplateGroup(eptg)
        moved += 1
    return moved


def sync_names(controls):
    """Refresh auto labels and auto internal names after nodes were renamed."""
    renamed = 0
    for pt_name in [pt.name() for pt in controls_of(controls)]:
        pt = controls.parmTuple(pt_name)
        if pt is None or pt.parmTemplate().tags().get(TAG_AUTONAME, "1") != "1":
            continue
        prim = _primary(pt)
        if prim is None:
            continue
        base = _auto_name(prim)
        name = pt.name()
        if name == base or re.match(re.escape(base) + r"_\d+$", name):
            continue
        desired = _unique_name(controls, controls.parmTemplateGroup(), base, ignore=name)
        if desired != name:
            _rename_internal(pt, desired, keep_auto=True)
            renamed += 1
    _after_change(controls)
    return renamed


def cleanup_plan():
    primary = primary_controls(False)
    plan = {"orphans": [], "broken": [], "extras": [], "renamed": {}}
    for c in all_controls():
        plan["orphans"] += [(c.path(), pt.name(), pt.parmTemplate().label()) for pt in orphans(c)]
        r = reconcile(c, write=False)
        plan["renamed"].update({"%s/%s" % (c.path(), k): v for k, v in r["renamed"].items()})
        if primary is not None and c.path() != primary.path():
            plan["extras"].append(c.path())
    plan["broken"] = [(p.path(), ab) for p, ab in broken_links()]
    return plan


def cleanup_apply(plan):
    result = {"orphans": 0, "repaired": 0, "merged": 0, "renamed": 0}
    with _Busy():
        for c in all_controls():
            _ensure(c)
            result["repaired"] += reconcile(c, write=True)["repaired"]
            for pt in controls_of(c):
                if _is_ramp(pt):
                    sync_ramp(pt)
        wanted = {(c, n) for c, n, _l in plan["orphans"]}
        for c in all_controls():
            ptg = c.parmTemplateGroup()
            dropped = False
            for pt in orphans(c):
                if (c.path(), pt.name()) in wanted:
                    _drop_template(ptg, pt.name(), tidy=False)
                    result["orphans"] += 1
                    dropped = True
            if dropped:
                _tidy_sections(ptg)
                c.setParmTemplateGroup(ptg)
        primary = primary_controls(False)
        for path in plan["extras"]:
            extra = hou.node(path)
            if extra is None or primary is None or extra.path() == primary.path():
                continue
            result["merged"] += _merge_into(primary, extra)
            if not _user_leftovers(extra):
                extra.destroy()
        for c in all_controls():
            result["renamed"] += sync_names(c)
    return result


def _batch_ok(pt):
    """pt is visible, can be promoted and is not linked yet: what the batch adds take.
    Raises ControlsError like check_addable."""
    t = pt.parmTemplate()
    if t.type() in _UNSUPPORTED or t.isHidden():
        return False
    if _ramp_of(pt) is not None and not _is_ramp(pt):
        return False
    if linked_control(pt) is not None:
        return False
    check_addable(pt)
    return True


def batch_candidates(node, mode):
    """Parm tuples of `node` worth promoting: mode 'animated' or 'changed'."""
    out = []
    if is_controls_node(node):
        return out
    for pt in node.parmTuples():
        try:
            if not _batch_ok(pt):
                continue
            leaves = _leaves(pt)
            if mode == "animated":
                ok = any(len(p.keyframes()) > 1 or (p.keyframes() and p.isTimeDependent()) for p in leaves)
            else:
                ok = any(not p.isAtDefault() for p in leaves)
            if ok:
                out.append(pt)
        except (ControlsError, hou.Error):
            continue
    return out


_TAB_TYPES = (hou.folderType.Tabs, hou.folderType.RadioButtons)


def tab_of(pt):
    """The innermost tab (folder template) that holds pt, or None outside tabs."""
    ptg = pt.node().parmTemplateGroup()
    f = _containing(ptg, pt.parmTemplate().name())
    while f is not None and f.folderType() not in _TAB_TYPES:
        f = _containing(ptg, f.name())
    return f


def _outside_tabs(templates):
    for t in templates:
        if t.type() != _T.Folder:
            yield t
        elif t.folderType() not in _TAB_TYPES:
            yield from _outside_tabs(t.parmTemplates())


def page_candidates(pt):
    """Parm tuples on pt's page worth promoting, in the parameter editor's order. The page
    is pt's innermost tab with everything nested in it or, for a parm outside tabs, all
    that is outside tabs. Multiparm instances are left out: their number changes."""
    node = pt.node()
    if is_controls_node(node):
        return []
    tab = tab_of(pt)
    if tab is not None:
        names = {t.name() for t in _iter_templates(tab)}
    else:
        names = {t.name() for t in _outside_tabs(node.parmTemplateGroup().entries())}
    out = []
    for p in node.parmTuples():
        try:
            if p.parmTemplate().name() in names and not p.isMultiParmInstance() and _batch_ok(p):
                out.append(p)
        except (ControlsError, hou.Error):
            continue
    return out


def _section(ptg, pt):
    """'Section / ' of the folders between pt's page and pt, '' when pt sits on the page itself."""
    labels = []
    f = _containing(ptg, pt.parmTemplate().name())
    while f is not None and f.folderType() not in _TAB_TYPES:
        if f.label():
            labels.insert(0, f.label())
        f = _containing(ptg, f.name())
    return "".join(x + " / " for x in labels)


def new_folder(controls, label):
    ptg = controls.parmTemplateGroup()
    name = _unique_name(controls, ptg, "controls_folder_" + label.lower())
    f = hou.FolderParmTemplate(name, label, folder_type=hou.folderType.Tabs)
    tabs = [t for t, _l in _folders(controls) if _containing(ptg, t.name()) is None]
    ptg.insertAfter(tabs[-1].name() if tabs else MAIN_FOLDER, f)
    controls.setParmTemplateGroup(ptg)
    # Houdini renames folders that share a tab set (controls_folder_1, ...): return the real name,
    # the new folder is the last visible top-level tab
    nptg = controls.parmTemplateGroup()
    tabs = [t for t, _l in _folders(controls) if _containing(nptg, t.name()) is None]
    if tabs and tabs[-1].label() == label:
        return tabs[-1].name()
    return name


def _set_ptg_preserving(controls, ptg):
    """setParmTemplateGroup, then put back any control value / animation Houdini dropped."""
    snaps = {}
    for pt in controls_of(controls):
        snaps[pt.name()] = (_snapshot(pt, controls)[0], _values(pt), [len(p.keyframes()) for p in _leaves(pt)])
    controls.setParmTemplateGroup(ptg)
    for name, (snap, vals, nkeys) in snaps.items():
        pt = controls.parmTuple(name)
        if pt is not None and (not _same(vals, _values(pt)) or
                               nkeys != [len(p.keyframes()) for p in _leaves(pt)]):
            _restore(pt, snap)


def folder_of(ctl_pt):
    return _containing(ctl_pt.node().parmTemplateGroup(), ctl_pt.name())


def rename_folder(controls, folder_name, label):
    with _Busy():
        ptg = controls.parmTemplateGroup()
        f = ptg.find(folder_name)
        if f is None or f.type() != _T.Folder:
            raise ControlsError("Folder '%s' not found." % folder_name)
        f.setLabel(label)
        ptg.replace(folder_name, f)
        _set_ptg_preserving(controls, ptg)


def move_to_folder(ctl_pt, folder_name, group=None):
    """Move a control to another folder (into its node's section there when grouping)."""
    controls = ctl_pt.node()
    group = group_by_node() if group is None else group
    name = ctl_pt.name()
    with _Busy():
        _ensure(controls)
        ptg = controls.parmTemplateGroup()
        if ptg.find(folder_name) is None:
            raise ControlsError("Folder '%s' not found." % folder_name)
        cur = _containing(ptg, name)
        if cur is not None and cur.name() == folder_name:
            return controls.parmTuple(name)
        prim = _primary(controls.parmTuple(name))
        t = ptg.find(name)
        tags = dict(t.tags())
        tags.pop(TAG_SECTION, None)
        t.setTags(tags)
        ptg.remove(name)
        _place(ptg, t, folder_name, prim.node() if prim is not None else controls, group and prim is not None)
        _tidy_sections(ptg)
        _set_ptg_preserving(controls, ptg)
        _after_change(controls)
    return controls.parmTuple(name)


def regroup(controls, on):
    """Group existing controls into per-node sections (on) or flatten them (off): one rebuild
    of the layout (set_layout), the order of the tab is kept. Grouping puts a node's section
    where its first control was and joins sections of one node in a tab."""
    with _Busy():
        _ensure(controls)
        lay = layout(controls)
        for f in lay:
            entries, by_node = [], {}
            for e in f[2]:
                if not on:
                    entries += [["control", n] for n in e[4]] if e[0] == "section" else [e]
                elif e[0] == "section":
                    if e[2] in by_node:
                        by_node[e[2]][4].extend(e[4])
                    else:
                        by_node[e[2]] = e
                        entries.append(e)
                elif e[0] == "control":
                    pt = controls.parmTuple(e[1])
                    prim = _primary(pt) if pt is not None else None
                    if prim is None:
                        entries.append(e)                 # an orphan stays outside groups
                        continue
                    path = prim.node().path()
                    if path not in by_node:
                        by_node[path] = ["section", _new_id(), path, prim.node().name(), []]
                        entries.append(by_node[path])
                    by_node[path][4].append(e[1])
                else:
                    entries.append(e)
            f[2] = entries
        set_layout(controls, lay)


# --------------------------------------------------------------------------- #
#  Arrange: the order of node groups and controls (the panel's Arrange view)
# --------------------------------------------------------------------------- #

def layout(controls):
    """How the controls are laid out, tab by tab: [[folder name, label, entries]]; entries in order
    ["section", sid, node path, node label, [control names]] | ["control", name] | ["other", name]
    ("other": a user's own parm or folder in the tab). Folders inside tabs are not listed."""
    ptg = controls.parmTemplateGroup()
    out = []
    for f, _label in _folders(controls):
        if _containing(ptg, f.name()) is not None:
            continue
        entries, sections = [], {}
        for t in f.parmTemplates():
            tags = t.tags()
            head = tags.get(TAG_HEADER)
            sid = tags.get(TAG_SECTION)
            if head == "sep":
                continue
            if head == "label":
                sections[sid] = ["section", sid, tags.get(TAG_SECTION_NODE, ""), t.label(), []]
                entries.append(sections[sid])
            elif _is_tool_template(t) and sid:
                if sid not in sections:                   # a control whose header went missing
                    src = tags.get(TAG_SOURCE, "").rsplit("/", 1)[0]
                    sections[sid] = ["section", sid, src, src.rsplit("/", 1)[-1], []]
                    entries.append(sections[sid])
                sections[sid][4].append(t.name())
            elif _is_tool_template(t):
                entries.append(["control", t.name()])
            else:
                entries.append(["other", t.name()])
        out.append([f.name(), f.label(), entries])
    return out


def _layout_names(folders):
    """Every control and user parm of a layout, sorted (each must stay exactly once)."""
    return sorted(n for _f, _l, entries in folders for e in entries
                  for n in (e[4] if e[0] == "section" else [e[1]]))


def arrange_move(folders, item, target, where="below"):
    """`folders` (as layout() gives it) with `item` moved the way Arrange allows.
    item   ["section", sid] or ["control", name]
    target ["folder", name] | ["section", sid] | ["control", name];  where "above" | "below" | "on"
    A node group moves within its tab or to another one (into the node's group there, if it has
    one). A grouped control stays with its node: it moves within the group, or to another tab,
    into its node's group there (made if needed). A control outside groups moves among the tab's
    entries. Returns a new layout."""
    folders = json.loads(json.dumps(folders))
    item, target = list(item), list(target)
    if item == target:
        return folders

    def find(kind, key):
        """(folder index, entry index, index in the group) of an item."""
        for fi, (fname, _l, entries) in enumerate(folders):
            if kind == "folder" and fname == key:
                return fi, None, None
            for ei, e in enumerate(entries):
                if kind == "section" and e[0] == "section" and e[1] == key:
                    return fi, ei, None
                if kind == "control" and e[0] == "control" and e[1] == key:
                    return fi, ei, None
                if kind == "control" and e[0] == "section" and key in e[4]:
                    return fi, ei, e[4].index(key)
        raise ControlsError("'%s' is not in the layout." % key)

    def slot():
        """Where an entry of the tab goes: (folder index, entry index) next to the target."""
        fi, ei, gi = find(*target)
        if ei is None:
            return fi, len(folders[fi][2])
        if where == "above" and not gi:
            return fi, ei
        return fi, ei + 1                                 # below, or after the group of a control

    kind, key = item
    if kind == "section":
        fi, ei, _gi = find("section", key)
        if target[0] == "control" and find(*target)[1] == ei and find(*target)[0] == fi:
            return folders                                # onto one of its own controls
        entry = folders[fi][2].pop(ei)
        dfi, di = slot()
        same = [e for e in folders[dfi][2] if e[0] == "section" and e[2] == entry[2]]
        if same:
            same[0][4].extend(entry[4])                   # the node has a group there: join it
        else:
            folders[dfi][2].insert(di, entry)
        return folders

    fi, ei, gi = find("control", key)
    src = folders[fi][2][ei]
    if gi is None:                                        # a control outside groups
        folders[fi][2].pop(ei)
        dfi, di = slot()
        folders[dfi][2].insert(di, ["control", key])
        return folders
    node = src[2]
    if target == ["section", src[1]] and len(src[4]) == 1:
        return folders
    src[4].remove(key)
    if not src[4]:
        folders[fi][2].remove(src)
    tfi, tei, tgi = find(*target)
    tentry = folders[tfi][2][tei] if tei is not None else None
    if target[0] == "control" and tgi is not None and tentry[2] == node:
        tentry[4].insert(tgi if where == "above" else tgi + 1, key)
    elif target[0] == "section" and tentry[2] == node:
        if where == "above":
            tentry[4].insert(0, key)
        else:
            tentry[4].append(key)
    else:
        same = [e for e in folders[tfi][2] if e[0] == "section" and e[2] == node]
        if same:
            same[0][4].append(key)
        else:
            dfi, di = slot()
            folders[dfi][2].insert(di, ["section", _new_id(), node, src[3], [key]])
    return folders


def set_layout(controls, folders):
    """Lay the controls out as `folders` says (same form as layout()). Every control must be in it
    exactly once and every tab must stay. One template change; values and animation stay."""
    with _Busy():
        _ensure(controls)
        current = layout(controls)
        if _layout_names(folders) != _layout_names(current) or \
                sorted(f[0] for f in folders) != sorted(f[0] for f in current):
            raise ControlsError("The new layout does not match the controls on %s." % controls.path())
        ptg = controls.parmTemplateGroup()
        heads, seps, items = {}, {}, {}
        for t in _iter_templates(ptg):
            tags = t.tags()
            if tags.get(TAG_HEADER) == "label":
                heads[tags.get(TAG_SECTION)] = t
            elif tags.get(TAG_HEADER) == "sep":
                seps[tags.get(TAG_SECTION)] = t
        for _f, _l, entries in current:
            for e in entries:
                for name in (e[4] if e[0] == "section" else [e[1]]):
                    items[name] = ptg.find(name)
        # a tab emptied for a moment would be dropped from the group: hold each with a placeholder
        for fname, _l, _e in folders:
            ptg.appendToFolder(ptg.find(fname), hou.SeparatorParmTemplate("ikc_hold_" + fname))
        for t in list(items.values()) + list(heads.values()) + list(seps.values()):
            if ptg.find(t.name()) is not None:
                ptg.remove(t.name())
        for fname, _l, entries in folders:
            new = []
            for e in entries:
                if e[0] == "section":
                    _k, sid, node_path, label, names = e
                    if not names:
                        continue
                    if new:
                        sep = seps.get(sid) or hou.SeparatorParmTemplate("ctlsep_" + sid)
                        sep.setTags({TAG_SECTION: sid, TAG_HEADER: "sep"})
                        new.append(sep)
                    hdr = heads.get(sid) or hou.LabelParmTemplate("ctlhdr_" + sid, label, column_labels=("",))
                    hdr.setTags({TAG_SECTION: sid, TAG_HEADER: "label", TAG_SECTION_NODE: node_path})
                    new.append(hdr)
                    for name in names:
                        t = items[name]
                        tags = dict(t.tags())
                        tags[TAG_SECTION] = sid
                        t.setTags(tags)
                        new.append(t)
                else:
                    t = items[e[1]]
                    if e[0] == "control":
                        tags = dict(t.tags())
                        tags.pop(TAG_SECTION, None)
                        t.setTags(tags)
                    new.append(t)
            for t in new:
                ptg.appendToFolder(ptg.find(fname), t)    # re-find: templates from find() are copies
            ptg.remove("ikc_hold_" + fname)
        _set_ptg_preserving(controls, ptg)
        _after_change(controls)


def remove_controls(controls, names):
    """Remove many controls of one Controls node (the panel's Remove): every linked parm gets the
    control's value and animation back. One template change, one whole-node pass."""
    total, warnings, dropped = 0, [], []
    with _Busy():
        _ensure(controls)
        for name in names:
            ctl = controls.parmTuple(name)
            if ctl is None or not is_control(ctl):
                continue
            n, w = _unlink_control(ctl)
            total += n
            warnings += w
            dropped.append(name)
        if dropped:
            ptg = controls.parmTemplateGroup()
            for name in dropped:
                _drop_template(ptg, name, tidy=False)
            _tidy_sections(ptg)
            controls.setParmTemplateGroup(ptg)
        _after_change(controls)
    return total, warnings


def node_controls(node):
    """Controls that drive at least one parameter of `node`."""
    out = []
    if node is None:
        return out
    path = node.path()
    for controls in all_controls():
        for ctl in controls_of(controls):
            links = consumers(ctl)
            if any(t.node().path() == path for t in _consumer_tuples(links)) or \
                    any(c.node().path() == path for c in links[2]):
                out.append(ctl)
    return out


def remove_node(node):
    """Give every parameter of `node` its value back and unlink it; controls that drove
    only this node are deleted, shared ones stay for the other nodes."""
    total, warnings = 0, []
    path = node.path()
    with _Busy():
        for controls in all_controls():
            _ensure(controls)
            dropped = []
            for name in [pt.name() for pt in controls_of(controls)]:
                ctl = controls.parmTuple(name)
                if ctl is None:
                    continue
                ramps, pairs, cx = consumers(ctl)
                mine = ([r for r in ramps if r.node().path() == path],
                        [(c, p) for c, p in pairs if c.node().path() == path],
                        [c for c in cx if c.node().path() == path])
                if not any(mine):
                    continue
                if sum(map(len, mine)) == len(ramps) + len(pairs) + len(cx):
                    n, w = _unlink_control(ctl)
                    dropped.append(name)
                else:
                    mapping, tuples, w = _restore_consumers(ctl, mine)
                    _unlink_complex(mine[2], _redirect_map(ctl, mapping), True)
                    n = len(tuples)
                total += n
                warnings += w
            if dropped:
                ptg = controls.parmTemplateGroup()
                for name in dropped:
                    _drop_template(ptg, name, tidy=False)
                _tidy_sections(ptg)
                controls.setParmTemplateGroup(ptg)
            _after_change(controls)
    return total, warnings


# --------------------------------------------------------------------------- #
#  Transactions
# --------------------------------------------------------------------------- #

def _transaction(label, fn):
    """Run fn in one undo group; if it fails, roll the partial changes back."""
    tag = "IK Controls: " + label
    before = hou.undos.undoLabels() if hou.undos.areEnabled() else None
    with _Busy():
        try:
            with hou.undos.group(tag):
                with _RootTake():
                    return fn()
        except Exception:
            if before is not None:
                after = hou.undos.undoLabels()
                if after and after[0] == tag and after != before:
                    hou.undos.performUndo()
            raise


# --------------------------------------------------------------------------- #
#  UI helpers
# --------------------------------------------------------------------------- #

def _tuples(kwargs):
    return _unique_tuples(kwargs.get("parms") or ())


def _control_for(pt):
    if is_control(pt):
        return pt
    return linked_control(pt)


def _msg(text, severity=None, title="IK Controls", details=None):
    if hou.isUIAvailable():
        kw = {"severity": severity or hou.severityType.Message, "title": title}
        if details:
            kw["details"] = details
        hou.ui.displayMessage(text, **kw)
    else:
        print(text)


def _status(text):
    if hou.isUIAvailable():
        hou.ui.setStatusMessage(text, hou.severityType.Message)


def _run(label, fn):
    try:
        return _transaction(label, fn)
    except ControlsError as e:
        _msg(str(e), hou.severityType.Warning)
    except Exception as e:
        traceback.print_exc()
        _msg("'%s' failed, the scene was rolled back.\n\n%s" % (label, e), hou.severityType.Error,
             details=traceback.format_exc())
    return None


def _open_tabs(node, pt):
    """Switch folder tabs so that pt is visible."""
    try:
        ptg = node.parmTemplateGroup()
        chain = []
        f = _containing(ptg, pt.name())
        while f is not None:
            chain.insert(0, f)
            f = _containing(ptg, f.name())
    except hou.Error:
        return
    sets = [p for p in node.parms() if p.parmTemplate().type() == _T.FolderSet]
    with hou.undos.disabler():
        for f in chain:
            for p in sets:
                try:
                    labels = p.parmTemplate().folderNames()
                except AttributeError:
                    continue
                if f.label() in labels:
                    try:
                        if p.eval() != labels.index(f.label()):
                            p.set(labels.index(f.label()))
                    except hou.Error:
                        pass
                    break


def _panel_open():
    """An IK Controls panel is open (it shows the controls itself)."""
    panel = sys.modules.get("ik_controls_panel")
    return bool(panel is not None and getattr(panel, "_panels", None))


def _reveal(pt, select=True, navigate=True):
    """Select the parm's node and scroll the parameter dialogs to the parm.
    navigate: also move the network editor to the node (explicit 'Go to').
    After adding (navigate=False) with an IK Controls panel open, only turn the Controls tabs to
    the control: the panel shows it, the selection stays the user's."""
    node = pt.node()
    if not navigate and _panel_open():
        try:
            _open_tabs(node, pt)
        except Exception:
            traceback.print_exc()
        return
    if select:
        node.setCurrent(True, clear_all_selected=True)
    if not hou.isUIAvailable():
        return
    try:
        _reveal_ui(node, pt, select, navigate)
    except Exception:
        traceback.print_exc()          # never let a UI nicety break a finished operation


def _reveal_ui(node, pt, select, navigate):
    _open_tabs(node, pt)
    ne = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
    if ne is not None and select and not navigate:
        try:
            if ne.pwd().path() == node.parent().path():
                ne.setCurrentNode(node)
        except hou.Error:
            pass
    if ne is not None and select and navigate:
        try:
            if ne.pwd().path() != node.parent().path():
                ne.setPwd(node.parent())
            ne.setCurrentNode(node)
            ne.homeToSelection()
        except hou.Error:
            pass
    for pane in hou.ui.paneTabs():
        try:
            if pane.type() == hou.paneTabType.Parm:
                cur = pane.currentNode()
                if cur is not None and cur.path() == node.path():
                    pane.scrollTo(pt, hou.scrollPosition.Center)
            elif pane.type() == hou.paneTabType.NetworkEditor:
                cur = pane.currentNode()
                if cur is not None and cur.path() == node.path():
                    pane.parmScrollTo(pt, hou.scrollPosition.Center)
        except Exception:
            pass


def _pinned_on(node):
    if not hou.isUIAvailable():
        return False
    for pane in hou.ui.paneTabs():
        try:
            if pane.type() == hou.paneTabType.Parm and pane.isPin() and pane.currentNode() is not None \
                    and pane.currentNode().path() == node.path():
                return True
        except Exception:
            pass
    return False


def _show_warnings(title, warnings):
    if warnings:
        _msg(title, hou.severityType.Warning, details="\n".join(warnings))


# --------------------------------------------------------------------------- #
#  Context expressions (must be fast and read-only)
# --------------------------------------------------------------------------- #

def ctx_add(kwargs):
    try:
        pts = _tuples(kwargs)
        return bool(pts) and all(not is_controls_node(p.node()) and _addable_type(p.parmTemplate()) for p in pts)
    except Exception:
        return False


def ctx_add_tab(kwargs):
    try:
        pts = _tuples(kwargs)
        return bool(pts) and not is_controls_node(pts[0].node()) and tab_of(pts[0]) is not None
    except Exception:
        return False


def ctx_remove(kwargs):
    try:
        return any(_control_for(p) is not None for p in _tuples(kwargs))
    except Exception:
        return False


def ctx_rename(kwargs):
    try:
        pts = _tuples(kwargs)
        return len(pts) == 1 and (_control_for(pts[0]) is not None or pts[0][0].isSpare())
    except Exception:
        return False


def ctx_link_copied(kwargs):
    try:
        pts = _tuples(kwargs)
        return len(pts) == 1 and is_control(pts[0])
    except Exception:
        return False


def ctx_goto_source(kwargs):
    return ctx_link_copied(kwargs)


def ctx_goto_control(kwargs):
    try:
        pts = _tuples(kwargs)
        return len(pts) == 1 and linked_control(pts[0]) is not None
    except Exception:
        return False


def ctx_has_controls(kwargs=None):
    try:
        return bool(all_controls())
    except Exception:
        return False


def ctx_group_on(kwargs=None):
    return not group_by_node()


def ctx_group_off(kwargs=None):
    return group_by_node()


def ctx_folder(kwargs):
    """Move to Folder / Rename Folder: on a control or a parameter linked to one."""
    try:
        return any(_control_for(p) is not None for p in _tuples(kwargs))
    except Exception:
        return False


def ctx_node_remove(kwargs):
    try:
        n = kwargs.get("node")
        return n is not None and (is_controls_node(n) or bool(node_controls(n)))
    except Exception:
        return False


def ctx_node_batch(kwargs):
    try:
        n = kwargs.get("node")
        return n is not None and not is_controls_node(n) and bool(n.parmTuples())
    except Exception:
        return False


def ctx_node_controls(kwargs):
    try:
        return is_controls_node(kwargs.get("node"))
    except Exception:
        return False


# --------------------------------------------------------------------------- #
#  Menu actions
# --------------------------------------------------------------------------- #

def menu_add(kwargs, folder=None):
    pts = _tuples(kwargs)
    plans, errors, existing = [], [], []
    for pt in pts:
        ctl = linked_control(pt)
        if ctl is not None:
            nodes = _consumer_nodes(ctl)
            if len(nodes) > 1 and hou.isUIAvailable():
                others = [n for n in nodes if n != pt.node().path()]
                choice = hou.ui.displayMessage(
                    "'%s' shares the control '%s' with:\n%s\n\nKeep the shared control or give "
                    "this node its own?" % (pt.description(), ctl.parmTemplate().label(), "\n".join(others)),
                    buttons=("Go to Control", "Make Separate Control", "Cancel"),
                    default_choice=0, close_choice=2, title="IK Controls")
                if choice == 1:
                    plans.append(("split", pt, False))
                elif choice == 0:
                    existing.append(ctl)
                continue
            existing.append(ctl)
            continue
        try:
            check_addable(pt)
        except ControlsError as e:
            errors.append(str(e))
            continue
        bake = False
        links = foreign_links(pt)
        if links and hou.isUIAvailable():
            txt = "\n".join("%s  ->  %s" % (p.name(), r.path()) for p, r in links)
            choice = hou.ui.displayMessage(
                "'%s' is already linked:\n%s\n\nMove the link into the control "
                "(keeps it working) or bake the current value?" % (pt.description(), txt),
                buttons=("Move link", "Bake value", "Cancel"),
                default_choice=0, close_choice=2, title="IK Controls")
            if choice == 2:
                continue
            bake = choice == 1
        plans.append(("add", pt, bake))

    done, warnings = [], []

    def work():
        for kind, pt, bake in plans:
            if kind == "split":
                ctl, _c, w = split(pt, folder=folder)
            else:
                ctl, _c, w = add(pt, bake_foreign_links=bake, folder=folder)
            done.append(ctl)
            warnings.extend("%s: %s" % (pt.description(), x) for x in w)
        return True

    if plans and _run("add", work) is None:
        done = []
    if done:
        c = done[-1].node()
        _reveal(c.parmTuple(done[-1].name()) or done[-1], navigate=False)
    elif existing:
        _reveal(existing[-1], select=not _pinned_on(existing[-1].node()))
    parts = []
    if done:
        parts.append("Added: " + ", ".join(c.parmTemplate().label() for c in done))
    if existing:
        parts.append("Already in Controls: " + ", ".join(c.parmTemplate().label() for c in existing))
    if parts:
        _status("  |  ".join(parts))
    if errors:
        _msg("\n".join(errors), hou.severityType.Warning)
    _show_warnings("Added, but check these:", warnings)


def folder_menu(kwargs=None):
    """Items of the 'Add to Folder' submenu."""
    items = []
    try:
        c = primary_controls(False)
        if c is not None:
            for t, label in _folders(c):
                items += [t.name(), label]
    except Exception:
        pass
    if not items:
        items = [MAIN_FOLDER, FOLDER_LABEL]
    return items + ["__new__", "New Folder..."]


def _ask_new_folder(controls=None):
    btn, text = hou.ui.readInput("Folder name:", buttons=("OK", "Cancel"), default_choice=0,
                                 close_choice=1, title="New Folder")
    if btn != 0 or not text.strip():
        return None
    holder = {}

    def work():
        c = controls or primary_controls(create=True)
        holder["name"] = new_folder(c, text.strip())
        return True
    _run("new folder", work)
    return holder.get("name")


def menu_add_to_folder(kwargs):
    token = kwargs.get("selectedtoken") or MAIN_FOLDER
    if not kwargs.get("parms"):
        _msg("No parameter in the menu context.", hou.severityType.Warning)
        return
    if token == "__new__":
        token = _ask_new_folder()
        if not token:
            return
    menu_add(kwargs, folder=token)


def _add_many(pts, label, where=""):
    """Add pts in one undo step and report it. Returns the new controls."""
    added, warnings = [], []

    def work():
        for pt, ctl, w in add_many(pts):
            added.append((ctl.node(), ctl.name()))
            warnings.extend("%s: %s" % (pt.description(), x) for x in w)
        return True
    if not _run(label, work):
        added = []
    added = [t for t in (n.parmTuple(name) for n, name in added) if t is not None]
    if added:
        _reveal(added[-1], navigate=False)
        _status("IK Controls: added %d parameter(s)%s" % (len(added), where))
    _show_warnings("Added, but check these:", warnings)
    return added


def _page_name(pt):
    tab = tab_of(pt)
    return tab.label() if tab is not None else pt.node().name()


def menu_add_from_list(kwargs):
    """Add Parameters...: pick parms of the clicked one's page from a list."""
    pts = _tuples(kwargs)
    if not pts:
        _msg("No parameter in the menu context.", hou.severityType.Warning)
        return
    page = _page_name(pts[0])
    cands = page_candidates(pts[0])
    if not cands:
        _msg("Nothing to add on '%s': its parameters are already in Controls or can't be added." % page)
        return
    ptg = pts[0].node().parmTemplateGroup()
    clicked = {p.name() for p in pts}
    sel = hou.ui.selectFromList(["%s%s  (%s)" % (_section(ptg, p), p.description(), p.name()) for p in cands],
                                default_choices=[i for i, p in enumerate(cands) if p.name() in clicked],
                                exclusive=False, title="Add Parameters", message="Add to Controls from '%s':" % page,
                                column_header="Parameter", num_visible_rows=min(25, len(cands)))
    if sel:
        _add_many([cands[i] for i in sel], "add parameters", " from '%s'" % page)


def menu_add_tab(kwargs):
    """Add Whole Tab: every parm of the clicked one's tab."""
    pts = _tuples(kwargs)
    tab = tab_of(pts[0]) if pts else None
    if tab is None:
        _msg("This parameter is not on a tab.", hou.severityType.Warning)
        return
    cands = page_candidates(pts[0])
    if not cands:
        _msg("Nothing to add from the tab '%s': its parameters are already in Controls or can't be added."
             % tab.label())
        return
    _add_many(cands, "add tab " + tab.label(), " from '%s'" % tab.label())


def drop_parms(paths):
    """Parameters dropped on the IK Controls panel (paths of parms or parm tuples): add them in
    one undo step. Nothing gets selected, the panel already shows the new controls.
    Returns the labels of the new controls."""
    parms = []
    for path in paths:
        p = hou.parm(path)
        pt = p.tuple() if p is not None else hou.parmTuple(path)
        if pt is not None:
            parms.append(pt[0])
    pts = [pt for pt in _unique_tuples(parms) if not is_controls_node(pt.node())]
    ok, already, errors = [], [], []
    for pt in pts:
        if linked_control(pt) is not None:
            already.append(pt.description())
            continue
        try:
            check_addable(pt)
            ok.append(pt)
        except ControlsError as e:
            errors.append(str(e))
    added, warnings = [], []

    def work():
        for pt, ctl, w in add_many(ok):
            added.append(ctl.parmTemplate().label())
            warnings.extend("%s: %s" % (pt.description(), x) for x in w)
        return True
    if ok and not _run("add", work):
        added = []
    parts = []
    if added:
        parts.append("Added: " + ", ".join(added))
    if already:
        parts.append("Already in Controls: " + ", ".join(already))
    if parts:
        _status("IK Controls: " + "  |  ".join(parts))
    if errors:
        _msg("\n".join(errors), hou.severityType.Warning)
    _show_warnings("Added, but check these:", warnings)
    return added


def menu_move_to_folder(kwargs):
    token = kwargs.get("selectedtoken")
    ctls = []
    for pt in _tuples(kwargs):
        c = _control_for(pt)
        if c is not None and (c.node().path(), c.name()) not in ctls:
            ctls.append((c.node().path(), c.name()))
    if not ctls or not token:
        return
    if token == "__new__":
        token = _ask_new_folder(hou.node(ctls[0][0]))
        if not token:
            return
    moved = []

    def work():
        for path, name in ctls:
            c = hou.node(path)
            if c.parmTemplateGroup().find(token) is None:
                raise ControlsError("Folder '%s' is not on %s." % (token, path))
            moved.append(move_to_folder(c.parmTuple(name), token))
        return True
    if _run("move to folder", work) and moved:
        f = folder_of(moved[-1])
        _reveal(moved[-1], navigate=False)
        _status("IK Controls: moved to '%s'" % (f.label() if f is not None else token))


def menu_rename_folder(kwargs):
    pts = _tuples(kwargs)
    ctl = next((c for c in (_control_for(p) for p in pts) if c is not None), None)
    if ctl is None:
        return
    f = folder_of(ctl)
    if f is None:
        _msg("This control is not inside a folder.", hou.severityType.Warning)
        return
    rename_folder_dialog(ctl.node(), f.name())


def rename_folder_dialog(controls, fname):
    """Ask for a new folder name and rename it (Rename Folder... here and in the panel)."""
    f = controls.parmTemplateGroup().find(fname)
    if f is None:
        return
    btn, text = hou.ui.readInput("New name for the folder '%s':" % f.label(), buttons=("OK", "Cancel"),
                                 default_choice=0, close_choice=1, title="Rename Folder",
                                 initial_contents=f.label())
    if btn != 0 or not text.strip() or text.strip() == f.label():
        return
    if _run("rename folder", lambda: rename_folder(controls, fname, text.strip()) or True):
        _status("IK Controls: folder renamed to '%s'" % text.strip())


def menu_remove(kwargs):
    ctls = []                                    # (node path, name): ParmTuple objects go stale
    for pt in _tuples(kwargs):
        c = _control_for(pt)
        if c is not None and (c.node().path(), c.name()) not in ctls:
            ctls.append((c.node().path(), c.name()))
    if not ctls:
        return
    names, warnings = [], []

    def work():
        for path, name in ctls:
            c = hou.node(path).parmTuple(name)
            names.append(c.parmTemplate().label())
            _n, w = remove(c)
            warnings.extend(w)
        return True
    if _run("remove", work):
        _status("Removed from Controls: " + ", ".join(names))
    _show_warnings("Removed, but check these:", warnings)


def _clipboard_tuples():
    try:
        contents = hou.parmClipboardContents()
    except Exception:
        return []
    parms = [hou.parm(d.get("path", "")) for d in contents]
    return _unique_tuples([p for p in parms if p is not None])


def menu_link_copied(kwargs):
    pts = _tuples(kwargs)
    if len(pts) != 1 or not is_control(pts[0]):
        return
    ctl = pts[0]
    targets = _clipboard_tuples()
    if not targets:
        _msg("Copy the target parameter first:\nRMB on it -> Copy Parameter.", hou.severityType.Warning)
        return
    if len(targets) > 1:
        _msg("Copy exactly one parameter (RMB -> Copy Parameter).", hou.severityType.Warning)
        return
    tgt = targets[0]
    other = linked_control(tgt)
    if other is not None and _pt_path(other) == _pt_path(ctl):
        _status("Already linked to this control")
        return
    old = ", ".join(_pt_path(p) for p in _consumer_tuples(consumers(ctl))) or "nothing"
    text = "Link '%s' to %s?\n\nIt drives now: %s\nThose parameters keep the current value and animation." % (
        ctl.parmTemplate().label(), _pt_path(tgt), old)
    if other is not None:
        text += "\n\n%s is currently driven by '%s' - it will be moved here." % (
            _pt_path(tgt), other.parmTemplate().label())
    if any(p.keyframes() for p in _leaves(tgt)):
        text += "\n\nThe copied parameter's own animation / expression will be replaced by the control."
    if hou.ui.displayMessage(text, buttons=("Link", "Cancel"), default_choice=0, close_choice=1,
                             title="IK Controls") != 0:
        return
    warnings = []
    ident = ctl.parmTemplate().tags().get(TAG_ID)
    node = ctl.node()

    def work():
        warnings.extend(link_to(ctl, tgt, takeover=other is not None))
        return True
    if _run("link to copied parameter", work) is not None:
        name = _current_ids(node).get(ident)
        new = node.parmTuple(name) if name else None
        if new is not None:
            _reveal(new)
        _status("IK Controls: now drives " + _pt_path(tgt))
    _show_warnings("Linked, but check these:", [w for w in warnings if w != "already linked"])


def menu_rename(kwargs):
    pts = _tuples(kwargs)
    if len(pts) != 1:
        return
    pt = _control_for(pts[0]) or pts[0]
    t = pt.parmTemplate()
    if is_control(pt):
        btn, values = hou.ui.readMultiInput(
            "Rename control", ("Label", "Name"), buttons=("OK", "Cancel"), default_choice=0,
            close_choice=1, title="Rename", initial_contents=(t.label(), pt.name()))
        if btn != 0:
            return
        label, name = values[0].strip(), values[1].strip()
        if not label:
            return
        node = pt.node()
        new = _run("rename", lambda: rename(node.parmTuple(pt.name()), label=label, name=name or None))
        if new is not None:
            _status("IK Controls: renamed to %s (%s)" % (new.parmTemplate().label(), new.name()))
        return
    btn, text = hou.ui.readInput("New label for '%s':" % pt.name(), buttons=("OK", "Cancel"),
                                 default_choice=0, close_choice=1, title="Rename",
                                 initial_contents=t.label())
    if btn != 0 or not text.strip():
        return
    _run("rename", lambda: rename(pt, label=text.strip()))


def menu_goto_source(kwargs):
    pts = _tuples(kwargs)
    if len(pts) != 1:
        return
    nodes = source_nodes(pts[0])
    if not nodes:
        _msg("Nothing is linked to this control (Clean Unused removes such controls).", hou.severityType.Warning)
        return
    if len(nodes) > 1 and hou.isUIAvailable():
        sel = hou.ui.selectFromList([n.path() for n in nodes], exclusive=True,
                                    title="IK Controls", message="Go to node:")
        if not sel:
            return
        nodes = [nodes[sel[0]]]
    src = source_parm(pts[0], nodes[0])
    if src is not None:
        _reveal(src)
    else:
        nodes[0].setCurrent(True, clear_all_selected=True)


def menu_goto_control(kwargs):
    pts = _tuples(kwargs)
    if len(pts) != 1:
        return
    ctl = linked_control(pts[0])
    if ctl is not None:
        _reveal(ctl, select=not _pinned_on(ctl.node()))
        _status("Control: " + ctl.parmTemplate().label())


def menu_cleanup(kwargs=None):
    plan = cleanup_plan()
    lines, details = [], []
    if plan["orphans"]:
        lines.append("Delete %d orphan control(s) (nothing is linked to them)" % len(plan["orphans"]))
        details += ["orphan:  %s/%s  (%s)" % o for o in plan["orphans"]]
    if plan["renamed"]:
        lines.append("Repair links of %d control(s) renamed outside the tool" % len(plan["renamed"]))
    if plan["extras"]:
        lines.append("Merge %s into the main Controls node" % ", ".join(plan["extras"]))
    if plan["broken"]:
        lines.append("%d link(s) point to missing controls - listed below, fix with Undo "
                     "or re-add the parameter" % len(plan["broken"]))
        details += ["broken:  %s -> %s" % b for b in plan["broken"]]
    if not lines:
        res = _run("clean unused", lambda: cleanup_apply(plan))
        if res is not None:
            _status("IK Controls: nothing unused (%d name(s) refreshed)" % res["renamed"])
        return
    lines.append("Refresh labels and names after node renames")
    choice = hou.ui.displayMessage("Clean Unused will:\n\n- " + "\n- ".join(lines), buttons=("Clean", "Cancel"),
                                   default_choice=0, close_choice=1, title="IK Controls",
                                   details="\n".join(details) if details else None)
    if choice != 0:
        return
    res = _run("clean unused", lambda: cleanup_apply(plan))
    if res:
        _status("IK Controls: %d unused control(s) deleted, %d link(s) repaired, %d merged, %d renamed"
                % (res["orphans"], res["repaired"], res["merged"], res["renamed"]))


def menu_sync_names(kwargs=None):
    def work():
        n = 0
        for c in all_controls():
            _ensure(c)
            n += sync_names(c)
        return n
    res = _run("sync names", work)
    if res is not None:
        _status("IK Controls: names refreshed (%d renamed)" % res)


def _context_node(kwargs):
    """The source node a 'Remove All' was invoked for (None: only 'All' makes sense)."""
    node = kwargs.get("node")
    if node is not None and not kwargs.get("parms"):
        return None if is_controls_node(node) else node
    pts = _tuples(kwargs)
    if not pts:
        return None
    pt = pts[0]
    if is_control(pt):
        prim = _primary(pt)
        return prim.node() if prim is not None else None
    return None if is_controls_node(pt.node()) else pt.node()


def menu_remove_all(kwargs=None):
    total = sum(len(controls_of(c)) for c in all_controls())
    if not total:
        return
    node = _context_node(kwargs or {})
    mine = node_controls(node) if node is not None else []
    tail = "\n\nLinked parameters get the current value and animation back."
    if mine:
        choice = hou.ui.displayMessage(
            "Remove from Controls:\n\nNode  -  the %d control(s) of '%s'\nAll  -  all %d control(s)%s"
            % (len(mine), node.name(), total, tail),
            buttons=("Node", "All", "Cancel"), default_choice=0, close_choice=2,
            severity=hou.severityType.Warning, title="IK Controls")
        if choice == 2:
            return
        scope = "node" if choice == 0 else "all"
    else:
        if hou.ui.displayMessage("Remove all %d control(s)?%s" % (total, tail), buttons=("All", "Cancel"),
                                 default_choice=1, close_choice=1, severity=hou.severityType.Warning,
                                 title="IK Controls") != 0:
            return
        scope = "all"
    if scope == "node":
        res = _run("remove controls of %s" % node.name(), lambda: remove_node(node))
    else:
        res = _run("remove all", lambda: remove_all(delete_node=True))
    if res:
        _status("IK Controls: %d parameter(s) got their values back" % res[0])
        _show_warnings("Removed, but check these:", res[1])


def menu_group(kwargs=None, on=True):
    set_setting("group_by_node", bool(on))

    def work():
        for c in all_controls():
            regroup(c, bool(on))
        return True
    if _run("group by node" if on else "ungroup", work):
        _status("IK Controls: grouped by node" if on else "IK Controls: ungrouped")


def _batch_nodes(kwargs):
    node = kwargs.get("node")
    sel = hou.selectedNodes()
    nodes = sel if node is not None and any(n.path() == node.path() for n in sel) else [node]
    return [n for n in nodes if n is not None and not is_controls_node(n)]


def menu_batch(kwargs, mode):
    nodes = _batch_nodes(kwargs)
    cands = [pt for n in nodes for pt in batch_candidates(n, mode)]
    what = "animated" if mode == "animated" else "changed"
    if not cands:
        _msg("No %s parameters on %s." % (what, ", ".join(n.name() for n in nodes)))
        return
    labels = ["%s   %s  (%s)" % (pt.node().name(), pt.description(), pt.name()) for pt in cands]
    sel = hou.ui.selectFromList(labels, default_choices=range(len(labels)), exclusive=False,
                                title="Add %s parameters" % what, message="Add to Controls:",
                                column_header="Parameter", num_visible_rows=min(20, len(labels)))
    if sel:
        _add_many([cands[i] for i in sel], "add %s parameters" % what)
