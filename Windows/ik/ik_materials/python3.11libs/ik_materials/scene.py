"""Houdini side of ik_materials: everything that reads or changes the scene.

A "material" here is a Redshift Material Builder (redshift_vopnet) that is a direct child of /mat.
The list order and the folders live in the hip file, as user data on the material nodes and on
/mat; a color label is the node's own color."""
import json
import os
import re
import uuid

import hou

MAT_ROOT = "/mat"
BUILDER_TYPE = "redshift_vopnet"
OUTPUT_TYPE = "redshift_material"
DEFAULT_NAME = "RS_Material"
ORDER_KEY = "ik_materials_order"

# "New Material" submenu: (menu label, shader node wired into Surface, name of the new material).
# One line = one template.
TEMPLATES = [
    ("OpenPBR", "redshift::OpenPBRMaterial", "RS_Material"),
    ("Incandescent", "redshift::Incandescent", "RS_Incandescent"),
]

# New materials are laid out in /mat as a grid: this many per row, this far apart. A builder
# node is 1.77 x 0.53; in /mat its type and name are written above it (about 0.8 high, the name a
# little wider than the node), so rows need more room than the node itself.
GRID_COLUMNS = 5
GRID_STEP = (2.75, 1.6)

# parameters whose text is searched for material paths (assignments through attributes)
SNIPPET_PARMS = ("snippet", "python")


def root():
    return hou.node(MAT_ROOT)


def alive(node):
    try:
        node.path()
        return True
    except (hou.ObjectWasDeleted, AttributeError):
        return False


def is_material(node):
    try:
        return node.type().name() == BUILDER_TYPE
    except (hou.ObjectWasDeleted, AttributeError):
        return False


# ------------------------------------------------------------------ list and order

def _order_key(node):
    try:
        return float(node.userData(ORDER_KEY))
    except (TypeError, ValueError):
        return None


def _created(node):
    try:
        return node.creationTime().timestamp()
    except Exception:
        return 0.0


def materials():
    """The materials, top of the list first.

    Materials the user has never moved carry no order key: they go on top, newest first. The
    others follow, highest key first. A copy made outside the panel shares its original's key and
    lands right above it."""
    r = root()
    if r is None:
        return []
    nodes = [c for c in r.children() if c.type().name() == BUILDER_TYPE]
    nodes.sort(key=_list_key)
    return nodes


def _list_key(node):
    k = _order_key(node)
    return (0 if k is None else 1, -(k or 0.0), -_created(node), -node.sessionId())


# Writing user data sends no node event (only its undo and redo do), so a change of the order or
# of the folders is told to the open panels this way.
_listeners = []


def add_listener(fn):
    """fn() is called after the order or the folders change (a panel: "rebuild soon")."""
    if fn not in _listeners:
        _listeners.append(fn)


def remove_listener(fn):
    while fn in _listeners:
        _listeners.remove(fn)


def _changed():
    for fn in list(_listeners):
        try:
            fn()
        except Exception:
            remove_listener(fn)


def set_order(nodes, undo_label=None):
    """Store the order (top first). Dragging rows around is list state, not scene work, and makes
    no undo step; with undo_label the change is one (user data changes can be undone)."""
    count = len(nodes)
    with (hou.undos.group(undo_label) if undo_label else hou.undos.disabler()):
        for i, node in enumerate(nodes):
            want = str(count - i)
            if node.userData(ORDER_KEY) != want:
                node.setUserData(ORDER_KEY, want)
    _changed()


def _natural(name):
    """Sort key: letters without case, runs of digits as numbers (m_2 before m_10)."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def sort_by_name():
    """Put the list in name order, A to Z: the folders first, then the materials outside them, and
    in each folder its materials. One undo step. Returns the materials in the new order."""
    entries = layout()
    boxes = sorted([e for e in entries if e[0] == "folder"], key=lambda e: _natural(e[1]["name"]))
    for entry in boxes:
        entry[2].sort(key=lambda n: _natural(n.name()))
    loose = sorted([e for e in entries if e[0] == "material"], key=lambda e: _natural(e[1].name()))
    set_layout(boxes + loose, "ik_materials: Sort by Name")
    return listed(boxes + loose)


# ------------------------------------------------------------------ material groups ("folders" here)
#
# The list can hold material groups, one level deep: a row (Material Group 01) with its materials
# under it, open or folded. In the menus they are groups; in this code they are folders, because
# "group" here already means a primitive group (Materials from Groups).
# A material's folder is user data on the material (the folder's id); the folders themselves -
# name, place in the list, open or folded - are user data on /mat, as JSON. The order keys count
# within a folder for its materials, and on the top level for the rest, where the folders take
# their places with keys of their own. A material whose folder is gone stands on the top level.

FOLDER_KEY = "ik_materials_folder"
FOLDERS_KEY = "ik_materials_folders"
FOLDER_NAME = "Material Group"


def folders():
    """The folders: dicts {"id", "name", "order", "open"}, in no particular order."""
    r = root()
    if r is None:
        return []
    try:
        data = json.loads(r.userData(FOLDERS_KEY) or "[]")
    except (ValueError, TypeError):
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        try:
            out.append({"id": str(item["id"]), "name": str(item.get("name") or FOLDER_NAME),
                        "order": float(item.get("order") or 0.0), "open": bool(item.get("open", True))})
        except (KeyError, TypeError, ValueError, AttributeError):
            pass
    return out


def _write_folders(items):
    r = root()
    if r is None:
        return
    text = json.dumps([{"id": f["id"], "name": f["name"], "order": f["order"], "open": f["open"]}
                       for f in sorted(items, key=lambda f: -f["order"])])
    if not items:
        if FOLDERS_KEY in r.userDataDict():
            r.destroyUserData(FOLDERS_KEY)
    elif r.userData(FOLDERS_KEY) != text:
        r.setUserData(FOLDERS_KEY, text)


def folder_of(node):
    """The id of the folder the material is in (None: the top level). The folder may be gone."""
    try:
        return node.userData(FOLDER_KEY) or None
    except (hou.Error, AttributeError):
        return None


def layout():
    """The list as it is shown, top first: ["folder", folder, [its materials]] and
    ["material", node] entries."""
    boxes = folders()
    members = dict((f["id"], []) for f in boxes)
    loose = []
    for node in materials():                # in key order, which is also the order within a folder
        fid = folder_of(node)
        if fid in members:
            members[fid].append(node)
        else:
            loose.append(node)
    entries = [(_list_key(n), ["material", n]) for n in loose]
    entries += [((1, -f["order"], 0.0, 0), ["folder", f, members[f["id"]]]) for f in boxes]
    entries.sort(key=lambda e: e[0])
    return [e[1] for e in entries]


def listed(entries=None):
    """The materials in the order the list shows them, folders opened."""
    out = []
    for entry in layout() if entries is None else entries:
        out.extend(entry[2] if entry[0] == "folder" else [entry[1]])
    return out


def _set_user(node, key, value):
    if value is None:
        if key in node.userDataDict():
            node.destroyUserData(key)
    elif node.userData(key) != value:
        node.setUserData(key, value)


def _write_layout(entries):
    boxes = dict((f["id"], f) for f in folders())
    count = len(entries)
    for i, entry in enumerate(entries):
        key = count - i
        if entry[0] == "folder":
            fid = entry[1]["id"] if isinstance(entry[1], dict) else entry[1]
            if fid not in boxes:
                continue
            boxes[fid]["order"] = float(key)
            size = len(entry[2])
            for j, node in enumerate(entry[2]):
                _set_user(node, ORDER_KEY, str(size - j))
                _set_user(node, FOLDER_KEY, fid)
        else:
            _set_user(entry[1], ORDER_KEY, str(key))
            _set_user(entry[1], FOLDER_KEY, None)
    _write_folders(list(boxes.values()))


def set_layout(entries, undo_label=None):
    """Store the list as given (layout() form; a folder may be given by its id): order keys, the
    folder of each material, the place of each folder. Like dragging rows, no undo step; with
    undo_label one."""
    with (hou.undos.group(undo_label) if undo_label else hou.undos.disabler()):
        _write_layout(entries)
    _changed()


def _without(entries, nodes):
    """The entries with these materials taken out (from the top level and from the folders)."""
    ids = set(n.sessionId() for n in nodes)
    out = []
    for entry in entries:
        if entry[0] == "folder":
            out.append(["folder", entry[1], [m for m in entry[2] if m.sessionId() not in ids]])
        elif entry[1].sessionId() not in ids:
            out.append(entry)
    return out


def _on_top(nodes):
    """Put the materials at the top of where they belong: of their folder, or of the list."""
    entries = _without(layout(), nodes)
    by_folder = dict((e[1]["id"], e) for e in entries if e[0] == "folder")
    for node in reversed(nodes):
        entry = by_folder.get(folder_of(node))
        if entry is not None:
            entry[2].insert(0, node)
        else:
            entries.insert(0, ["material", node])
    _write_layout(entries)


def _free_folder_name(taken):
    """Material Group 01, 02... (the first one free)."""
    i = 1
    while "%s %02d" % (FOLDER_NAME, i) in taken:
        i += 1
    return "%s %02d" % (FOLDER_NAME, i)


def new_folder(nodes=(), name=None):
    """A new folder, holding these materials (taken out of where they were), in the list order.
    It takes the place of the first of them, or goes to the top of the list. One undo step.
    Returns the folder's id."""
    nodes = [n for n in nodes if alive(n) and is_material(n)]
    order = dict((n.sessionId(), i) for i, n in enumerate(listed()))
    nodes.sort(key=lambda n: order.get(n.sessionId(), -1))
    entries = layout()
    at = 0
    if nodes:
        first = nodes[0].sessionId()
        for i, entry in enumerate(entries):
            inside = entry[2] if entry[0] == "folder" else [entry[1]]
            if any(m.sessionId() == first for m in inside):
                at = i if entry[0] == "material" else i + 1
                break
    entries = _without(entries, nodes)     # the first one's own place is now the folder's
    folder = {"id": uuid.uuid4().hex[:12], "name": (name or "").strip()
              or _free_folder_name(set(f["name"] for f in folders())), "order": 0.0, "open": True}
    entries.insert(at, ["folder", folder, nodes])
    with hou.undos.group("ik_materials: New Group"):
        _write_folders(folders() + [folder])
        _write_layout(entries)
    _changed()
    return folder["id"]


def rename_folder(fid, name):
    """Rename a folder (any text; blank keeps the old name). One undo step. Returns the name."""
    name = (name or "").strip()
    boxes = folders()
    for folder in boxes:
        if folder["id"] == fid:
            if name and name != folder["name"]:
                with hou.undos.group("ik_materials: Rename Group"):
                    folder["name"] = name
                    _write_folders(boxes)
                _changed()
            return folder["name"]
    return None


def set_folders_open(fids, is_open):
    """Open or fold folders (None: all of them). Not an undo step: it is how the list looks."""
    boxes = folders()
    for folder in boxes:
        if fids is None or folder["id"] in fids:
            folder["open"] = bool(is_open)
    with hou.undos.disabler():
        _write_folders(boxes)
    _changed()


def delete_folders(fids):
    """Take the folders away. Their materials stay, on the top level where the folder was. One
    undo step."""
    fids = set(fids)
    entries = []
    for entry in layout():
        if entry[0] == "folder" and entry[1]["id"] in fids:
            entries.extend(["material", m] for m in entry[2])
        else:
            entries.append(entry)
    with hou.undos.group("ik_materials: Delete Group"):
        _write_layout(entries)
        _write_folders([f for f in folders() if f["id"] not in fids])
    _changed()


def move_to_folder(nodes, fid):
    """Put the materials into a folder, on its top; with fid None out of their folders, onto the
    top level right below the folder each one was in. Like a drag, no undo step."""
    nodes = [n for n in nodes if alive(n) and is_material(n)]
    order = dict((n.sessionId(), i) for i, n in enumerate(listed()))
    nodes.sort(key=lambda n: order.get(n.sessionId(), -1))
    before = layout()
    entries = _without(before, nodes)
    if fid is not None:
        for entry in entries:
            if entry[0] == "folder" and entry[1]["id"] == fid:
                entry[2][0:0] = nodes
                break
        else:
            raise hou.OperationFailed("there is no such group")
    else:
        was_in = dict((m.sessionId(), e[1]["id"]) for e in before if e[0] == "folder" for m in e[2])
        moving = [n for n in nodes if n.sessionId() in was_in]     # the others are out already
        if not moving:
            return
        entries = _without(before, moving)
        for node in reversed(moving):
            home = was_in[node.sessionId()]
            at = next(i for i, e in enumerate(entries) if e[0] == "folder" and e[1]["id"] == home)
            entries.insert(at + 1, ["material", node])
    set_layout(entries)


# ------------------------------------------------------------------ names

def unique_name(base, taken=None):
    """base, or base_01, base_02... (a trailing _NN of base is replaced, not stacked)."""
    if taken is None:
        r = root()
        taken = set(c.name() for c in r.children()) if r is not None else set()
    if base not in taken:
        return base
    stem = re.sub(r"_\d+$", "", base)
    i = 1
    while True:
        name = "%s_%02d" % (stem, i)
        if name not in taken:
            return name
        i += 1


def rename(node, text):
    """Rename to what was typed, made into a legal and free node name. Returns the new name."""
    text = (text or "").strip()
    if not text or text == node.name():
        return node.name()
    name = re.sub(r"\s+", "_", text)
    taken = set(c.name() for c in node.parent().children() if c != node)
    with hou.undos.group("ik_materials: Rename"):
        try:
            node.setName(unique_name(name, taken), unique_name=False)
        except hou.OperationFailed:
            name = re.sub(r"[^A-Za-z0-9_]", "_", name)
            if name[0].isdigit():
                name = "_" + name
            node.setName(unique_name(name, taken), unique_name=True)
    return node.name()


# ------------------------------------------------------------------ where the nodes sit in /mat

def _free_cells(parent, ignore=()):
    """Grid positions, in reading order, that no node of parent sits on or next to."""
    ignore = set(n.sessionId() for n in ignore)
    step_x, step_y = GRID_STEP
    near_x, near_y = step_x * 0.95, step_y * 0.8
    # the nodes by the grid cell they are closest to: a cell is only compared with its neighbours
    taken = {}
    for item in parent.children():
        if item.sessionId() not in ignore:
            # by index: unpacking a hou.Vector2 ends in an exception inside HOM and costs 100 times more
            position = item.position()
            x, y = position[0], position[1]
            taken.setdefault((int(round(x / step_x)), int(round(y / step_y))), []).append((x, y))
    index = 0
    while True:
        column, row = index % GRID_COLUMNS, -(index // GRID_COLUMNS)
        index += 1
        x, y = column * step_x, row * step_y
        free = True
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for px, py in taken.get((column + dx, row + dy), ()):
                    if abs(px - x) < near_x and abs(py - y) < near_y:
                        free = False
        if free:
            taken.setdefault((column, row), []).append((x, y))
            yield hou.Vector2(x, y)


def place_on_grid(node):
    """Put a new node on the first free cell of the grid (instead of Houdini's staircase)."""
    node.setPosition(next(_free_cells(node.parent(), ignore=[node])))


def arrange_grid(nodes=None):
    """Lay the materials out as a grid, in list order. Other nodes of /mat stay where they are and
    the grid goes around them. One undo step."""
    nodes = listed() if nodes is None else [n for n in nodes if alive(n)]
    if not nodes:
        return 0
    cells = _free_cells(nodes[0].parent(), ignore=nodes)
    with hou.undos.group("ik_materials: Arrange Nodes"):
        for node in nodes:
            node.setPosition(next(cells))
    return len(nodes)


# ------------------------------------------------------------------ create / duplicate / delete

def _set_shader(builder, shader_type):
    """Make shader_type the node wired into the output's Surface."""
    out = next((c for c in builder.children() if c.type().name() == OUTPUT_TYPE), None)
    if out is None:
        out = builder.createNode(OUTPUT_TYPE)
    current = out.input(0)
    if current is not None and current.type().name() == shader_type:
        return current
    pos = current.position() if current is not None else out.position() + hou.Vector2(-3.0, 0.0)
    for child in builder.children():
        if child != out:
            child.destroy()
    shader = builder.createNode(shader_type)
    shader.setPosition(pos)
    out.setInput(0, shader, 0)
    return shader


def create(shader_type, name=DEFAULT_NAME):
    """A new Redshift Material Builder in /mat with shader_type inside."""
    r = root()
    if r is None:
        raise hou.OperationFailed("%s does not exist in this scene" % MAT_ROOT)
    with hou.undos.group("ik_materials: New Material"):
        node = r.createNode(BUILDER_TYPE, unique_name(name))
        _set_shader(node, shader_type)
        place_on_grid(node)
    return node


def duplicate(nodes):
    """Copies of the materials; they go to the top of the list (of their folder, for a material
    in a folder) in the same relative order."""
    r = root()
    nodes = [n for n in nodes if alive(n)]
    if not nodes:
        return []
    with hou.undos.group("ik_materials: Duplicate"):
        # all in one call: copying them one by one takes ten times longer in a full /mat
        copies = list(hou.copyNodesTo(nodes, r))
        for i, copy in enumerate(copies):       # out of the way: a final name may be one Houdini gave to another copy
            copy.setName("ik_materials_copy_%d" % i, unique_name=True)
        taken = set(c.name() for c in r.children()) - set(c.name() for c in copies)
        for node, copy in zip(nodes, copies):
            name = unique_name(node.name(), taken)
            copy.setName(name)
            taken.add(name)
        cells = _free_cells(r, ignore=copies)
        for copy in copies:
            copy.setPosition(next(cells))
        _on_top(copies)                     # a copy stays in its original's folder
    _changed()
    return copies


def delete(nodes):
    with hou.undos.group("ik_materials: Delete"):
        for node in nodes:
            if alive(node):
                node.destroy()


# ------------------------------------------------------------------ where a material is used

def _inside(node, ancestor_path):
    path = node.path()
    return path == ancestor_path or path.startswith(ancestor_path + "/")


def parm_users(material):
    """Nodes with a parameter that points at the material (objects, Material SOPs, ...)."""
    mpath = material.path()
    found = {}
    for parm in material.parmsReferencingThis():
        node = parm.node()
        if not _inside(node, mpath):
            found[node.path()] = node
    return list(found.values())


def _is_dynamic(parm):
    """Is the parameter's value computed (an expression, keyframes, backticks, a variable)?"""
    try:
        if parm.keyframes():
            return True
        raw = parm.unexpandedString()
    except hou.Error:
        return True
    return "`" in raw or "$" in raw


def _raw_text(parm):
    """What is written in a parameter, without evaluating it: its string, or its expression."""
    try:
        return parm.unexpandedString()
    except hou.Error:
        pass
    try:
        return parm.expression()
    except hou.Error:
        return ""


def _material_parms(node, evaluate=True):
    """The node's material path parameters: shop_materialpath, and shop_materialpath1..N of a
    Material SOP. With evaluate off nothing is evaluated: the slots are counted as they stand."""
    parm = node.parm("shop_materialpath")
    if parm is not None:
        yield parm
    count = node.parm("num_materials")
    if count is not None:
        try:
            n = count.eval() if evaluate else count.multiParmInstancesCount()
        except (hou.Error, AttributeError):
            n = 0
        for i in range(1, n + 1):
            parm = node.parm("shop_materialpath%d" % i)
            if parm is not None:
                yield parm


def hidden_users(mats, evaluate=True):
    """Uses that Houdini does not record as parameter references, found in one walk of the scene.

    Returns (snippets, dynamic):
      snippets  {material path: nodes whose VEX / Python snippet mentions that path}
                - assignments made through attributes (s@shop_materialpath = "/mat/x" in a
                wrangle). Only absolute paths written out in full are found.
      dynamic   {material path: material path parameters whose expression evaluates to it}
                - they can be seen but not rewritten.

    evaluate=False is for the check that runs by itself in the background: it must not evaluate
    anything, because an expression can cook whatever it refers to. A computed material path
    then counts only if the material's full path is written in the expression."""
    snippets = dict((m.path(), []) for m in mats)
    dynamic = dict((m.path(), []) for m in mats)
    if not snippets:
        return snippets, dynamic
    alternatives = "|".join(re.escape(p) for p in sorted(snippets, key=len, reverse=True))
    rx = _material_pattern(alternatives)
    for node in hou.node("/").allSubChildren(recurse_in_locked_nodes=False):
        for pname in SNIPPET_PARMS:
            parm = node.parm(pname)
            if parm is None:
                continue
            try:
                text = parm.unexpandedString()
            except hou.Error:
                continue
            if "/" not in text:
                continue
            for path in set(rx.findall(text)):
                snippets[path].append(node)
        for parm in _material_parms(node, evaluate):
            if not _is_dynamic(parm):
                continue            # a plain path is a recorded reference: parm_users has it
            if not evaluate:
                for path in set(rx.findall(_raw_text(parm))):
                    dynamic[path].append(parm)
                continue
            try:
                target = parm.evalAsNode()
            except hou.Error:
                target = None
            if target is not None and target.path() in dynamic:
                dynamic[target.path()].append(parm)
    return snippets, dynamic


def _material_pattern(alternatives):
    """Match complete absolute node names, including dotted and dashed names."""
    return re.compile(r"(?<![\w./-])(%s)(?![\w.-])" % alternatives)


def snippet_users(mats):
    return hidden_users(mats)[0]


def users(mats):
    """All nodes that use any of the materials, each once."""
    snippets, dynamic = hidden_users(mats)
    found = {}
    for m in mats:
        path = m.path()
        for node in parm_users(m) + snippets[path] + [p.node() for p in dynamic[path]]:
            found[node.path()] = node
    return list(found.values())


def select_users(mats):
    """Select the nodes the materials are assigned on. Returns them."""
    nodes = users(mats)
    hou.clearAllSelected()
    for node in nodes:
        node.setSelected(True)
    return nodes


def replace(old, new):
    """`new` takes the place of `old`: everything that used `old` uses `new`, then `old` is
    deleted. One undo step.

    Rewritten: parameters that point at `old` (absolute paths, and relative ones, which stay
    relative) and its full path in VEX / Python snippets. A material path that comes out of an
    expression cannot be rewritten; if there is one, it is counted in 'skipped' and `old` is
    kept, so nothing ends up pointing nowhere.
    Returns {'parms', 'snippets', 'skipped', 'deleted'}."""
    result = {"parms": 0, "snippets": 0, "skipped": 0, "deleted": False}
    if old == new:
        return result
    old_path, new_path = old.path(), new.path()
    rx = _material_pattern(re.escape(old_path))
    parms = [p for p in old.parmsReferencingThis() if not _inside(p.node(), old_path)]
    snippets, dynamic = hidden_users([old])
    snippets = snippets[old_path]
    result["skipped"] = len(dynamic[old_path])
    # Stop before modifying any assignments if a destination is locked.
    targets = list(parms)
    for node in snippets:
        for name in SNIPPET_PARMS:
            p = node.parm(name)
            if p is not None and rx.search(_raw_text(p)):
                targets.append(p)
    locked = sum(p.isLocked() for p in targets)
    if locked:
        result["skipped"] += locked
        return result
    with hou.undos.group("ik_materials: Replace Material"):
        for parm in parms:
            if _is_dynamic(parm):
                result["skipped"] += 1
                continue
            raw = parm.unexpandedString()
            if rx.search(raw):
                parm.set(rx.sub(lambda m: new_path, raw))
                result["parms"] += 1
            elif parm.evalAsNode() == old:
                parm.set(parm.node().relativePathTo(new))
                result["parms"] += 1
            else:
                result["skipped"] += 1
        for node in snippets:
            for pname in SNIPPET_PARMS:
                parm = node.parm(pname)
                if parm is None:
                    continue
                try:
                    text = parm.unexpandedString()
                except hou.Error:
                    continue
                if rx.search(text):
                    parm.set(rx.sub(lambda m: new_path, text))
                    result["snippets"] += 1
        if not result["skipped"]:
            old.destroy()
            result["deleted"] = True
    return result


def unused(evaluate=True):
    """Materials nothing points at, in list order. evaluate: see hidden_users."""
    # the cheap question first: the walk over the scene is only for those no parameter points at
    candidates = [m for m in materials() if not parm_users(m)]
    if not candidates:
        return []
    snippets, dynamic = hidden_users(candidates, evaluate)
    return [m for m in candidates if not snippets[m.path()] and not dynamic[m.path()]]


# ------------------------------------------------------------------ Material SOPs

_DEFAULT_SOP_NAME = re.compile(r"^material\d*$")
LAYERED_NAME = "Layered_Material"       # a Material SOP that holds more than one material


def _is_material_sop(node):
    return node is not None and node.type().category() == hou.sopNodeTypeCategory() \
        and node.type().name() == "material"


def _slot_material(sop, slot=1):
    """The material a Material SOP's slot points at, or None."""
    parm = sop.parm("shop_materialpath%d" % slot)
    try:
        return parm.evalAsNode() if parm is not None else None
    except hou.Error:
        return None


def _named_after(name, base):
    return re.match(r"^%s\d*$" % re.escape(base), name) is not None


def _slot_materials(sop):
    """The materials in a Material SOP's slots, in slot order (None for an empty slot)."""
    try:
        count = sop.parm("num_materials").eval()
    except (hou.Error, AttributeError):
        return []
    return [_slot_material(sop, slot) for slot in range(1, count + 1)]


def _has_auto_name(sop):
    """Is the Material SOP's name one nobody typed: Houdini's own (material1), Layered_Material,
    or the name of a material it holds?"""
    name = sop.name()
    if _DEFAULT_SOP_NAME.match(name) or _named_after(name, LAYERED_NAME):
        return True
    return any(m is not None and _named_after(name, m.name()) for m in _slot_materials(sop))


def _name_material_sop(sop):
    """Name a Material SOP after what it assigns: the material's name (RS_Gold, and RS_Gold1 for
    a second one in the same network), or Layered_Material when it holds several materials, so
    that the network shows which nodes carry more than one. Callers rename a SOP that was there
    before only while _has_auto_name: a name somebody typed is kept."""
    if sop.parm("num_materials").eval() > 1:
        want = LAYERED_NAME
    else:
        material = _slot_material(sop)
        if material is None:
            return
        want = material.name()
    if _named_after(sop.name(), want):
        return
    try:
        sop.setName(want, unique_name=True)
    except hou.OperationFailed:
        pass


def _fill_material_sop(sop, paths, replace):
    """Write paths into a Material SOP: all its slots (replace) or just the first one."""
    count = sop.parm("num_materials")
    if replace or count.eval() < 1:
        count.set(len(paths) if replace else 1)
    for i, path in enumerate(paths if replace else paths[:1]):
        sop.parm("shop_materialpath%d" % (i + 1)).set(path)


def _assign_on_material_sop(sop, mats, replace):
    """Put the materials into a Material SOP that already exists; its name follows."""
    automatic = _has_auto_name(sop)         # asked before the slots change
    _fill_material_sop(sop, [m.path() for m in mats], replace)
    if automatic:
        _name_material_sop(sop)


def _new_material_sop(network, mats, group=""):
    node = network.createNode("material")
    _fill_material_sop(node, [m.path() for m in mats], replace=True)
    if group:
        node.parm("group1").set(group)
    _name_material_sop(node)
    return node


def _insert_after(sop, node):
    """Wire node in line right after sop: whatever read from sop now reads from node, and node
    takes over sop's display and render flags."""
    display, render = sop.isDisplayFlagSet(), sop.isRenderFlagSet()
    for connection in sop.outputConnections():
        connection.outputNode().setInput(connection.inputIndex(), node, 0)
    node.setInput(0, sop)
    node.setPosition(sop.position() + hou.Vector2(0.0, -1.0))
    node.moveToGoodPosition(relative_to_inputs=True, move_inputs=False, move_outputs=True,
                            move_unconnected=False)
    if display:
        node.setDisplayFlag(True)
    if render:
        node.setRenderFlag(True)


def _append_below(target, node):
    """Wire node under target as a branch of its own. At the end of the displayed chain it takes
    over the flags."""
    end_of_chain = not target.outputs()
    node.setInput(0, target)
    # one step down; if a node sits there already (an earlier branch), to the right of it
    position = target.position()
    x, y = position[0], position[1] - 1.0
    taken = [(p[0], p[1]) for p in (n.position() for n in node.parent().children() if n != node)]
    while any(abs(px - x) < 1.6 and abs(py - y) < 0.45 for px, py in taken):
        x += 2.25
    node.setPosition(hou.Vector2(x, y))
    if end_of_chain and target.isDisplayFlagSet():
        render = target.isRenderFlagSet()
        node.setDisplayFlag(True)
        if render:
            node.setRenderFlag(True)


def _material_objects(nodes):
    """Of nodes, the objects that have a material parameter."""
    obj = hou.objNodeTypeCategory()
    return [n for n in nodes if n.type().category() == obj and n.parm("shop_materialpath") is not None]


# ------------------------------------------------------------------ drop on a Scene Viewer

def viewer_prim_selection(viewer):
    """(SOP node, group string) of the primitives selected in a Scene Viewer; (None, "") when
    nothing or something other than primitives is selected."""
    try:
        selection = viewer.currentGeometrySelection()
        if selection is None or selection.geometryType() != hou.geometryType.Primitives:
            return None, ""
        nodes = selection.nodes()
        groups = selection.selectionStrings(empty_string_selects_all=False)
    except (hou.Error, AttributeError):
        return None, ""
    for node, group in zip(nodes, groups):
        if group and node.type().category() == hou.sopNodeTypeCategory():
            return node, group
    return None, ""


def viewer_display_sop(viewer):
    """The SOP a Scene Viewer that looks inside a geometry object is showing; None at any other
    level (objects, LOPs...)."""
    try:
        network = viewer.pwd()
        if network.childTypeCategory() != hou.sopNodeTypeCategory():
            return None
        display = getattr(network, "displayNode", None)     # objects and SOP subnets know theirs
        if display is not None:
            return display()
        for child in network.children():
            if child.isDisplayFlagSet():
                return child
    except (hou.Error, AttributeError):
        pass
    return None


def viewer_takes_drop(viewer):
    """Does a drop from the list on this Scene Viewer belong to us (it is at SOP level)? At object
    level the drop is Houdini's own: it assigns to the object under the cursor."""
    return viewer_prim_selection(viewer)[0] is not None or viewer_display_sop(viewer) is not None


def drop_on_viewer(viewer, mats):
    """Materials dropped from the list onto a Scene Viewer at SOP level.

      primitives selected -> a Material SOP limited to them goes in right after the SOP they
                             were selected on
      nothing selected    -> a Material SOP for the whole geometry goes in after the displayed
                             SOP; if that one is a plain Material SOP already, it just gets the
                             material

    Returns a status text, or None when the viewer is not at SOP level (the drop is Houdini's)."""
    mats = [m for m in mats if alive(m)]
    sop, group = viewer_prim_selection(viewer)
    if sop is None:
        sop, group = viewer_display_sop(viewer), ""
    if not mats or sop is None:
        return None
    material = mats[0]
    with hou.undos.group("ik_materials: Assign Material"):
        if not group and _is_material_sop(sop) and sop.parm("num_materials").eval() <= 1 \
                and not sop.parm("group1").eval():
            _assign_on_material_sop(sop, [material], replace=False)
            return "%s: %s" % (sop.path(), material.path())
        node = _new_material_sop(sop.parent(), [material], group)
        _insert_after(sop, node)
        node.setCurrent(True, clear_all_selected=True)
    if group:
        # The selection is used up: cleared, so that the next drop is for the whole geometry again.
        # Houdini 21.0 keeps it on the node it was made on even after the display flag moves on.
        try:
            kind = hou.geometryType.Primitives
            viewer.setCurrentGeometrySelection(kind, (node,), (hou.Selection(kind),))
        except (hou.Error, TypeError, AttributeError):
            pass
        return "%s: %s on primitives %s" % (node.path(), material.path(), group)
    return "%s: %s" % (node.path(), material.path())


# ------------------------------------------------------------------ drop on a Network Editor

def _node_under_cursor(editor):
    try:
        pos = editor.posToScreen(editor.cursorPosition())
        items = editor.networkItemsInBox(pos, pos, for_select=True)
    except hou.Error:
        return None
    for item, _part, _index in items:
        if isinstance(item, hou.Node):
            return item
    return None


def _count(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def drop_on_network(editor, mats):
    """Materials dropped from the list onto a Network Editor. Returns a status text, or None when
    the drop means nothing there.

      on a Material SOP      -> its material path(s) are set
      on an object           -> the object's material is set; if the object is one of several
                                selected ones, all of them get it
      on another SOP         -> a Material SOP is created below it and wired to it
      on empty SOP network   -> a free Material SOP is created under the cursor"""
    mats = [m for m in mats if alive(m)]
    if not mats:
        return None
    paths = [m.path() for m in mats]
    network = editor.pwd()
    target = _node_under_cursor(editor)
    sop = hou.sopNodeTypeCategory()
    in_sops = network.childTypeCategory() == sop
    with hou.undos.group("ik_materials: Assign Material"):
        if _is_material_sop(target):
            _assign_on_material_sop(target, mats, replace=len(mats) > 1)
            return "%s: %s" % (target.path(), ", ".join(paths))
        if target is not None and _material_objects([target]):
            targets = [target]
            if target.isSelected():
                targets = _material_objects(hou.selectedNodes()) or targets
            for node in targets:
                node.parm("shop_materialpath").set(paths[0])
            if len(targets) > 1:
                return "%s: %s" % (_count(len(targets), "object"), paths[0])
            return "%s: %s" % (target.path(), paths[0])
        if not in_sops:
            return None
        node = _new_material_sop(network, mats)
        if target is not None and target.type().category() == sop:
            _append_below(target, node)
        else:
            node.setPosition(editor.cursorPosition() - hou.Vector2(0.5, 0.15))
        node.setCurrent(True, clear_all_selected=True)
        return "%s: %s" % (node.path(), ", ".join(paths))


# ------------------------------------------------------------------ the selection

def selected_object_materials():
    """{object path: its material parameter, as written} for the selected objects; empty unless
    two or more are selected. Taken before a drag starts, for spread_to_selection."""
    try:
        objects = _material_objects(hou.selectedNodes())
    except hou.Error:
        return {}
    if len(objects) < 2:
        return {}
    return dict((n.path(), n.parm("shop_materialpath").unexpandedString()) for n in objects)


def spread_to_selection(paths, before):
    """A material was dragged out of the list and Houdini itself assigned it to the object under
    the cursor (a drop in the viewport at object level). If that object is one of several
    selected ones, the others get the material too.

    paths: the dragged materials; before: selected_object_materials() from before the drag.
    Returns a status text, or None when no selected object has just received one of the materials."""
    paths = set(paths)
    hit = None
    others = []
    for path, was in before.items():
        node = hou.node(path)
        parm = node.parm("shop_materialpath") if node is not None else None
        if parm is None:
            continue
        try:
            raw, target = parm.unexpandedString(), parm.evalAsNode()
        except hou.Error:
            continue
        if hit is None and raw != was and target is not None and target.path() in paths:
            hit = target
        else:
            others.append(parm)
    if hit is None or not others:
        return None
    with hou.undos.group("ik_materials: Assign Material"):
        for parm in others:
            try:
                parm.set(hit.path())
            except hou.Error:
                pass
    return "%s: %s" % (_count(len(others) + 1, "object"), hit.path())


def apply_to_selection(mats):
    """Assign the material to what is selected in Houdini. One undo step.

      primitives selected in a viewport -> a Material SOP limited to them
      selected objects                  -> their material parameter
      selected Material SOPs            -> their material
      other selected SOPs               -> a Material SOP below each

    Returns a status text; raises hou.OperationFailed when nothing fitting is selected."""
    mats = [m for m in mats if alive(m)]
    if not mats:
        return None
    material = mats[0]
    try:
        viewers = [t for t in hou.ui.paneTabs() if t.type() == hou.paneTabType.SceneViewer and t.isCurrentTab()]
    except hou.Error:
        viewers = []
    for viewer in viewers:
        if viewer_prim_selection(viewer)[0] is not None:
            return drop_on_viewer(viewer, [material])
    sop = hou.sopNodeTypeCategory()
    done, created = [], []
    with hou.undos.group("ik_materials: Apply to Selection"):
        for node in list(hou.selectedNodes()):
            if _material_objects([node]):
                node.parm("shop_materialpath").set(material.path())
                done.append(node)
            elif _is_material_sop(node):
                _assign_on_material_sop(node, [material], replace=False)
                done.append(node)
            elif node.type().category() == sop:
                new = _new_material_sop(node.parent(), [material])
                _append_below(node, new)
                done.append(new)
                created.append(new)
        if created:
            hou.clearAllSelected()
            for node in created:
                node.setSelected(True)
            created[-1].setCurrent(True, clear_all_selected=False)
    if not done:
        raise hou.OperationFailed("nothing to assign to: select objects, SOPs or primitives first")
    if len(done) == 1:
        return "%s: %s" % (done[0].path(), material.path())
    return "%s: %s" % (_count(len(done), "node"), material.path())


# ------------------------------------------------------------------ materials from groups

def prim_groups(sop):
    """Names of the primitive groups on a SOP's geometry (it is cooked for that)."""
    try:
        geometry = sop.geometry()
    except hou.Error:
        geometry = None
    if geometry is None:
        return []
    return [group.name() for group in geometry.primGroups()]


def _container_name(sop):
    """Name of the geometry object a SOP lives in (also when it sits in a subnet inside it)."""
    node = sop.parent()
    while node is not None and node.parent() is not None and node.type().category() == hou.sopNodeTypeCategory():
        node = node.parent()
    return node.name() if node is not None else sop.name()


def group_materials(sop, groups, choices=None):
    """What "Materials from Groups" will do, as [(group, material name, existing material or None)].

    A group's material is named <geometry object>_<group> (cubeSetup_faces). choices[group]:
      "reuse"           the material of that name if /mat has it (the default), else a new one
      "new"             a new one; if the name is taken, with the next free _01, _02...
      a material node   that material
      ("preset", name)  a new one made from the preset (named as "new" would be)"""
    choices = choices or {}
    r = root()
    taken = set(c.name() for c in r.children()) if r is not None else set()
    base = _container_name(sop)
    plan = []
    for group in groups:
        choice = choices.get(group, "reuse")
        if isinstance(choice, hou.Node):
            if not alive(choice) or not is_material(choice):
                raise hou.OperationFailed("not a material: %s" % choice.path())
            plan.append((group, choice.name(), choice))
            continue
        name = template_name("%s_%s" % (base, group))
        existing = r.node(name) if r is not None else None
        if existing is not None and not is_material(existing):
            existing = None
        if existing is not None and choice == "reuse":
            plan.append((group, name, existing))
        else:
            name = unique_name(name, taken)
            taken.add(name)
            plan.append((group, name, None))
    return plan


def group_conflicts(sop, groups):
    """The groups whose material exists already: [(group, its name, the name a new one would get)]."""
    reuse = group_materials(sop, groups)
    fresh = group_materials(sop, groups, dict((g, "new") for g in groups))
    return [(group, name, new_name)
            for (group, name, existing), (_group, new_name, _none) in zip(reuse, fresh) if existing is not None]


def _create_many(names, shader_type=None):
    """New materials with these names (free ones: the caller saw to that). In the list they stand
    in this order, on the grid too."""
    r = root()
    shader_type = shader_type or TEMPLATES[0][1]
    nodes = []
    for name in reversed(names):            # the first one is created last = ends up on top
        node = r.createNode(BUILDER_TYPE, name)
        _set_shader(node, shader_type)
        nodes.insert(0, node)
    cells = _free_cells(r, ignore=nodes)
    for node in nodes:
        node.setPosition(next(cells))
    return nodes


def materials_from_groups(sop, groups, choices=None):
    """A material for each of the primitive groups, all assigned by one Material SOP below sop:
    a slot per group. choices: see group_materials. One undo step.
    Returns (the Material SOP, the materials in group order)."""
    if root() is None:
        raise hou.OperationFailed("%s does not exist in this scene" % MAT_ROOT)
    plan = group_materials(sop, groups, choices)
    if not plan:
        raise hou.OperationFailed("no groups chosen")
    presets = dict((group, choice[1]) for group, choice in (choices or {}).items()
                   if isinstance(choice, tuple) and choice[0] == "preset")
    with hou.undos.group("ik_materials: Materials from Groups"):
        names = [name for group, name, existing in plan if existing is None and group not in presets]
        created = dict(zip(names, _create_many(names)))
        for group, name, existing in plan:
            if existing is None and group in presets:
                node = create_from_template(presets[group])
                if node.name() != name:
                    node.setName(name)
                created[name] = node
        mats = [existing if existing is not None else created[name] for _group, name, existing in plan]
        node = sop.parent().createNode("material")
        node.parm("num_materials").set(len(plan))
        for slot, ((group, _name, _existing), material) in enumerate(zip(plan, mats), 1):
            node.parm("group%d" % slot).set(group)
            node.parm("shop_materialpath%d" % slot).set(material.path())
        _name_material_sop(node)
        _append_below(sop, node)
        node.setCurrent(True, clear_all_selected=True)
    return node, mats


# ------------------------------------------------------------------ one Material SOP into several

SEPARATE_STEP = 1.0         # how far apart the separated nodes are put, top to bottom


def can_separate(node):
    """Is this a Material SOP that holds more than one material?"""
    try:
        return _is_material_sop(node) and node.parm("num_materials").eval() > 1
    except hou.Error:
        return False


_MULTIPARM_FOLDERS = None


def _copy_parms(source, target, templates, src_index=(), dst_index=(), only_slot=None):
    """Copy parameters from one Material SOP to another, with their expressions and keyframes,
    walking the parameter templates. Multiparm blocks are followed into; `#` in a template's name
    stands for the instance numbers, filled in left to right. only_slot: of the material tabs,
    take this one alone and make it tab 1 of the target."""
    global _MULTIPARM_FOLDERS
    if _MULTIPARM_FOLDERS is None:
        _MULTIPARM_FOLDERS = (hou.folderType.MultiparmBlock, hou.folderType.ScrollingMultiparmBlock,
                              hou.folderType.TabbedMultiparmBlock)

    def named(template, indices):
        name = template.name()
        for index in indices:
            name = name.replace("#", str(index), 1)
        return name

    for template in templates:
        s_name, d_name = named(template, src_index), named(template, dst_index)
        if template.type() == hou.parmTemplateType.Folder:
            children = template.parmTemplates()
            if template.folderType() not in _MULTIPARM_FOLDERS:
                _copy_parms(source, target, children, src_index, dst_index, only_slot)
                continue
            s_count, d_count = source.parm(s_name), target.parm(d_name)
            if s_count is None or d_count is None:
                continue
            if only_slot is not None and not src_index:
                d_count.set(1)
                _copy_parms(source, target, children, (only_slot,), (1,))
                continue
            count = s_count.eval()
            d_count.set(count)
            for i in range(1, count + 1):
                _copy_parms(source, target, children, src_index + (i,), dst_index + (i,))
        else:
            s_tuple, d_tuple = source.parmTuple(s_name), target.parmTuple(d_name)
            if s_tuple is None or d_tuple is None:
                continue
            for s_parm, d_parm in zip(s_tuple, d_tuple):
                d_parm.setFromParm(s_parm)


def separate_material_sop(sop):
    """Replace a Material SOP that has several slots by a chain of Material SOPs with one slot
    each, in slot order (a later slot still wins where groups overlap). Every node keeps its
    slot's group and overrides and is named after its material; the chain takes the place of the
    node: its input, its outputs, its flags. One undo step. Returns the new nodes, first to last."""
    if not can_separate(sop):
        raise hou.OperationFailed("%s is not a Material SOP with several materials" % sop.path())
    count = sop.parm("num_materials").eval()
    with hou.undos.group("ik_materials: Separate Material SOPs"):
        parent, position = sop.parent(), sop.position()
        display, render = sop.isDisplayFlagSet(), sop.isRenderFlagSet()
        source = sop.inputConnections()
        outputs = [(c.outputNode(), c.inputIndex()) for c in sop.outputConnections()]
        below, queue = {}, list(sop.outputs())
        while queue:                        # everything downstream moves down to make room
            node = queue.pop()
            if node.sessionId() not in below:
                below[node.sessionId()] = node
                queue.extend(node.outputs())
        # New nodes that are given one tab each. Not copies of sop with the other tabs removed:
        # redoing "remove a multiparm instance" on a node made in the same undo step crashes
        # Houdini 21.0 (OP_Parameters::removeMultiParmItem).
        templates = sop.parmTemplateGroup().entries()
        chain = []
        for slot in range(1, count + 1):
            node = parent.createNode("material")
            _copy_parms(sop, node, templates, only_slot=slot)
            node.setColor(sop.color())
            if sop.isBypassed():
                node.bypass(True)
            chain.append(node)
        for node, index in outputs:
            node.setInput(index, chain[-1], 0)
        sop.destroy()
        for node in below.values():
            node.setPosition(node.position() + hou.Vector2(0.0, -SEPARATE_STEP * (count - 1)))
        for i, node in enumerate(chain):
            if i:
                node.setInput(0, chain[i - 1], 0)
            elif source:
                node.setInput(0, source[0].inputNode(), source[0].outputIndex())
            node.setPosition(position + hou.Vector2(0.0, -SEPARATE_STEP * i))
            material = _slot_material(node)
            try:
                node.setName(material.name() if material is not None else "material", unique_name=True)
            except hou.OperationFailed:
                pass
        if display:
            chain[-1].setDisplayFlag(True)
        if render:
            chain[-1].setRenderFlag(True)
        hou.clearAllSelected()
        for node in chain:
            node.setSelected(True)
        chain[-1].setCurrent(True, clear_all_selected=False)
    return chain


# ------------------------------------------------------------------ copy / paste

def copy(mats):
    """Put the materials on Houdini's node clipboard (the one Cmd+C in a Network Editor uses; it
    is a file, so it carries over to another Houdini and another hip file)."""
    mats = [m for m in mats if alive(m)]
    if mats:
        hou.copyNodesToClipboard(mats)
    return len(mats)


def paste():
    """Paste the materials that are on Houdini's node clipboard into /mat. They go to the top of
    the list, in the order they had; a name that is taken gets _01, _02... One undo step.
    Returns the new materials (none: the clipboard holds no Redshift material)."""
    r = root()
    if r is None:
        raise hou.OperationFailed("%s does not exist in this scene" % MAT_ROOT)
    with hou.undos.group("ik_materials: Paste"):
        # Pasted into a box of their own first: there the nodes keep the names they were copied
        # with (in /mat Houdini would rename the clashing ones its own way) and anything that is
        # not a material is left behind.
        box = r.createNode("subnet", "ik_materials_paste")
        try:
            try:
                hou.pasteNodesFromClipboard(box)
            except hou.Error:
                return []
            pasted = [c for c in box.children() if is_material(c)]
            if not pasted:
                return []
            # the order they had in the list they were copied from: never moved ones first
            pasted.sort(key=lambda n: (0 if _order_key(n) is None else 1, -(_order_key(n) or 0.0),
                                       _natural(n.name())))
            taken = set(c.name() for c in r.children())
            for node in pasted:
                name = unique_name(node.name(), taken)
                if name != node.name():
                    node.setName(name)
                taken.add(name)
            # Copied out of the box, not moved: undoing a move makes Houdini rewrite the path in
            # every parameter that points at the moved node, and a path that had been waiting for
            # a material of this name would be left pointing into the box (tests/hou_stress.py).
            pasted = list(hou.copyNodesTo(pasted, r))
        finally:
            box.destroy()
        for node in pasted:
            place_on_grid(node)
            _set_user(node, FOLDER_KEY, None)   # a folder of the scene they came from means nothing here
        _on_top(pasted)
    _changed()
    return pasted


# ------------------------------------------------------------------ color labels

# (menu label, node color). The label is the material node's own color: it shows in the Network
# Editor too, and a node colored there shows its color in the list.
LABEL_COLORS = [
    ("Red", (0.86, 0.27, 0.24)),
    ("Orange", (0.95, 0.55, 0.16)),
    ("Yellow", (0.93, 0.80, 0.22)),
    ("Green", (0.36, 0.72, 0.36)),
    ("Blue", (0.26, 0.56, 0.92)),
]


def label_color(node):
    """(r, g, b) of a node that was given a color; None while it has its type's default one."""
    try:
        color, default = node.color().rgb(), node.type().defaultColor().rgb()
    except hou.Error:
        return None
    if max(abs(a - b) for a, b in zip(color, default)) < 0.004:
        return None
    return tuple(color)


def set_label_color(nodes, rgb):
    """Color the material nodes; rgb None takes the color off (back to the type's default)."""
    with hou.undos.group("ik_materials: Color"):
        for node in nodes:
            if alive(node):
                node.setColor(hou.Color(rgb) if rgb is not None else node.type().defaultColor())


# ------------------------------------------------------------------ templates of your own

TEMPLATE_EXT = ".cpio"


def templates_dir():
    """Allow an explicit template folder and keep the default outside the package."""
    return hou.getenv("IK_MATERIALS_TEMPLATES") or os.path.join(
        hou.homeHoudiniDirectory(), "ik_data", "materials", "templates")


def template_name(text):
    """What was typed, made into a name that is legal for a node and for a file ("" if nothing is left)."""
    name = re.sub(r"[^A-Za-z0-9_]", "_", re.sub(r"\s+", "_", (text or "").strip()))
    if name and name[0].isdigit():
        name = "_" + name
    return name


def template_path(name):
    return os.path.join(templates_dir(), name + TEMPLATE_EXT)


def user_templates():
    """Names of the saved templates, in name order."""
    try:
        files = os.listdir(templates_dir())
    except OSError:
        return []
    names = [f[:-len(TEMPLATE_EXT)] for f in files if f.endswith(TEMPLATE_EXT) and not f.startswith(".")]
    return sorted(names, key=_natural)


def save_template(node, name):
    """Save a material as a template: the whole builder, with everything inside. Returns the file."""
    path = template_path(name)
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    node.parent().saveItemsToFile([node], path)
    return path


def delete_template(name):
    os.remove(template_path(name))


def create_from_template(name):
    """A new material in /mat from a saved template, named after the template."""
    r = root()
    if r is None:
        raise hou.OperationFailed("%s does not exist in this scene" % MAT_ROOT)
    path = template_path(name)
    if not os.path.isfile(path):
        raise hou.OperationFailed("template file is missing: %s" % path)
    with hou.undos.group("ik_materials: New Material"):
        before = set(c.sessionId() for c in r.children())
        r.loadItemsFromFile(path)
        new = [c for c in r.children() if c.sessionId() not in before]
        node = next((c for c in new if is_material(c)), None)
        for extra in new:
            if extra != node:
                extra.destroy()
        if node is None:
            raise hou.OperationFailed("no Redshift material in template %s" % name)
        taken = set(c.name() for c in r.children() if c != node)
        want = unique_name(name, taken)
        if node.name() != want:
            node.setName(want)
        for key in (ORDER_KEY, FOLDER_KEY):
            if key in node.userDataDict():
                node.destroyUserData(key)
        place_on_grid(node)
    return node
