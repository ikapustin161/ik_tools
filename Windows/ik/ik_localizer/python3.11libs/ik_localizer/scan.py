"""Scene scan for IK Localizer.

scan_assets(): every file the scene reads or writes, plus HDA libraries.
scan_refs():   node paths inside parameters, expressions and VEX / Python code.

Rows are plain objects; the UI shows them, actions.py changes the scene from
them. Nothing here changes the scene.
"""
import glob
import os
import re

import hou

from . import core

GREEN, YELLOW, RED, GREY = "green", "yellow", "red", "grey"

ASSET_GROUPS = ("Geometry", "Materials", "Lights", "USD", "Images", "HDA",
                "Other", "Outputs")
REF_GROUPS = ("Node paths", "Expressions", "Code")

STATUS = {
    # key: (level, label, tooltip)
    "ok": (GREEN, "OK", "Inside the project, written relative to the project folder."),
    "embedded": (GREEN, "Embedded", "The asset definition is saved inside the .hip file."),
    "relative": (GREEN, "Relative", "Relative node path."),
    "global": (GREEN, "OK", "Absolute path into another context (/obj -> /mat, /out -> /obj). "
                            "Kept absolute on purpose: it survives moving the node into a subnet."),
    "anchored": (GREEN, "OK", "This parameter resolves paths from a fixed network (/obj or /), not from the node."),
    "absolute": (YELLOW, "Absolute", "Works, but the path is absolute: it breaks when the project moves."),
    "external": (YELLOW, "External", "Works, but the file is outside the project folder."),
    "variable": (YELLOW, "Variable", "Works through a custom variable: it must exist on every machine."),
    "manual": (YELLOW, "Manual", "Absolute, but cannot be rewritten automatically. Fix by hand."),
    "missing": (RED, "Missing", "No file on disk."),
    "broken": (RED, "Broken", "The referenced node does not exist."),
    "plugin": (GREY, "Plugin", "Plugin software (Redshift, Deadline...). Not collected."),
    "empty": (GREY, "Not written", "A cache or output that has not been written yet."),
    "unused": (GREY, "Unused", "Switched off on its node (a toggle or a menu turns it off), and "
                               "the file is not on disk: nothing reads it now."),
    "output": (GREY, "Output", "A render or cache output (ROP). Shown for reference: Locate All "
                               "leaves outputs as they are (Settings can change that)."),
}

_TEMP_VARS = ("$HOUDINI_TEMP_DIR", "${HOUDINI_TEMP_DIR}")
_LIGHT_RX = re.compile(r"light|^envlight|skydome|portal|^rsies", re.I)
# ROP script parms (pre/post render...) are typed as files but are not outputs
_SCRIPT_PARM = re.compile(r"^l?(pre|post)(render|frame|write)$|script", re.I)

_COND_GROUP = re.compile(r"\{([^{}]*)\}")
_COND_TERM = re.compile(r"\s*([A-Za-z_]\w*)\s*(==|!=|<=|>=|<|>|=~|!~)\s*(\"[^\"]*\"|'[^']*'|[^\s\"']+)\s*")
# a file parm switched off by a sibling toggle: explicitcache -> explicitcachename
_TOGGLE_SUFFIXES = ("name", "file", "path", "filename", "_file", "_path", "_name", "map")
_CODE_RX = re.compile(r"[\s;()=]")


def _cond_holds(node, text):
    """True when a Houdini disable/hide-when text holds: one {...} group whose
    terms are all true. Unknown syntax never switches a parm off."""
    for group in _COND_GROUP.findall(text):
        terms = _COND_TERM.findall(group)
        if not terms or sum(len(m.group(0)) for m in _COND_TERM.finditer(group)) < len(group.strip()):
            continue
        if all(_term_holds(node, name, op, value) for name, op, value in terms):
            return True
    return False


def _term_holds(node, name, op, value):
    p = node.parm(name)
    if p is None:
        return False
    if value[:1] in ("'", '"'):
        value = value[1:-1]
    try:
        cur = p.eval()
    except Exception:
        return False
    try:
        num = float(value)
        if isinstance(cur, str):
            raise ValueError
        cur = float(cur)
        return {"==": cur == num, "!=": cur != num, "<": cur < num, ">": cur > num,
                "<=": cur <= num, ">=": cur >= num}.get(op, False)
    except (TypeError, ValueError):
        text = p.evalAsString()
        if op in ("=~", "!~"):
            import fnmatch
            hit = fnmatch.fnmatchcase(text, value)
            return hit if op == "=~" else not hit
        return {"==": text == value, "!=": text != value}.get(op, False)


def switched_off(node, parm, tags):
    """The parm is not used: its disable/hide-when holds, or a sibling toggle
    named like its prefix (explicitcache for explicitcachename) is off.
    (hou.Parm.isDisabled() does not evaluate these conditions.)"""
    for text in tags.get("__off_when") or ():
        if _cond_holds(node, text):
            return True
    name = parm.name()
    for suffix in _TOGGLE_SUFFIXES:
        if name.endswith(suffix) and len(name) - len(suffix) >= 4:
            toggle = node.parm(name[:-len(suffix)])
            if toggle is not None and toggle.parmTemplate().type() == hou.parmTemplateType.Toggle:
                return not toggle.eval()
    return False


_CHS_RX = re.compile(r"^`?\s*chs(?:raw)?\(\s*[\"']([^\"']+)[\"']\s*\)\s*`?$")


class Context(object):
    """What the scan needs to know about the session, read once per scan."""

    def __init__(self, settings):
        self.settings = settings
        self.hip = hou.text.expandString("$HIP")
        self.untitled = hou.hipFile.isNewFile()
        root_var = settings.get("root_var") or "HIP"
        root = hou.text.expandString("$" + root_var)
        self.root_warning = ""
        if root_var != "HIP" and (not root or root.startswith("$") or not os.path.isdir(root)):
            self.root_warning = "${} is not set, using $HIP".format(root_var)
            root_var, root = "HIP", self.hip
        self.root_var, self.root = root_var, root
        self.hfs = hou.text.expandString("$HFS")
        self.temp = hou.text.expandString("$HOUDINI_TEMP_DIR")
        self.node_roots = {c.name() for c in hou.node("/").children()}
        try:
            self.f0 = float(hou.hscriptExpression("$FSTART"))
        except Exception:
            self.f0 = 1.0
        self.ignored = load_ignored()
        core.clear_caches()

    def root_raw(self, abs_path):
        """'/proj/tex/a.png' -> '$HIP/tex/a.png' (forward slashes)."""
        rel = os.path.relpath(abs_path, self.root).replace("\\", "/")
        return "$" + self.root_var + ("" if rel == "." else "/" + rel)


# ------------------------------------------------------------ ignore list ---

IGNORE_KEY = "ik_localizer_ignore"


def load_ignored():
    try:
        raw = hou.node("/").userData(IGNORE_KEY)
        return set(raw.split("\n")) if raw else set()
    except Exception:
        return set()


def save_ignored(keys):
    root = hou.node("/")
    keys = sorted(k for k in keys if k)
    if keys:
        root.setUserData(IGNORE_KEY, "\n".join(keys))
    else:
        try:
            root.destroyUserData(IGNORE_KEY)
        except Exception:
            pass


# -------------------------------------------------------------------- rows ---

class AssetRow(object):
    def __init__(self, **kw):
        self.key = ""            # stable id (parm path, 'hda:<lib>')
        self.group = "Other"
        self.node_path = ""
        self.parm_name = ""
        self.display = ""        # Path column: the value as written
        self.resolved = ""       # evaluated path at the start frame
        self.files = []          # existing files
        self.regex = ""          # full-match regex for the file set
        self.status = "ok"
        self.note = ""
        self.size = 0
        self.frames = ""
        self.gaps = 0
        self.is_output = False
        self.is_hda = False
        self.hda_types = []
        self.hda_lib = ""
        # relink data
        self.edit_parm = ""      # parm path that a relink writes
        self.edit_raw = ""       # its raw value
        self.prefix_raw = None   # leading part of edit_raw that a relink swaps
        self.prefix_exp = ""     # that prefix, expanded
        self.rel_regex = ""      # regex of the part after the prefix
        self.rel_display = ""    # that part as a template, for the search
        self.rel_a = ""          # that part evaluated at the start frame
        self.rel_b = ""          # ... and one frame later
        self.cache_tree = False  # File Cache: keep the tree under the prefix
        self.is_dir = False      # the parm names a folder (image sequence folder...)
        self.locked = False
        self.ignored = False
        self.__dict__.update(kw)

    @property
    def level(self):
        return GREY if self.ignored else STATUS[self.status][0]

    @property
    def label(self):
        return "Ignored" if self.ignored else STATUS[self.status][1]

    @property
    def editable(self):
        return bool(self.edit_parm) and self.prefix_raw is not None and not self.locked


class RefRow(object):
    def __init__(self, **kw):
        self.key = ""
        self.group = "Node paths"
        self.node_path = ""
        self.parm_name = ""
        self.kind = ""           # Node path / op: / HScript / Python / VEX / Code
        self.where = "value"     # 'value' | 'expr'
        self.literal = ""        # the path as found ("/obj/geo1/OUT", "op:/obj/x")
        self.target = ""         # absolute node (or node/parm) path it points to
        self.suggestion = ""     # relative replacement for `literal`
        self.text = ""           # the whole expression / value, for the table
        self.language = ""       # for expressions: 'hscript' | 'python'
        self.status = "relative"
        self.note = ""
        self.ignored = False
        self.__dict__.update(kw)

    @property
    def level(self):
        return GREY if self.ignored else STATUS[self.status][0]

    @property
    def label(self):
        return "Ignored" if self.ignored else STATUS[self.status][1]

    @property
    def fixable(self):
        return self.status == "absolute" and bool(self.suggestion)


# --------------------------------------------------------------- helpers ---

def iter_nodes():
    """Every editable node: locked asset contents are skipped."""
    return hou.node("/").allSubChildren(top_down=True, recurse_in_locked_nodes=False)


_PT_CACHE = {}


def parm_info(parm, tkey):
    """(kind, tags) for a parm, cached per node type + parm name.

    kind: 'file' | 'noderef' | 'code' | 'string' | 'other'.
    """
    # Spare parms are cached by name too: on one node type a spare parm of a given
    # name is the same template (render properties on every geo object...).
    key = (tkey, parm.name())
    info = _PT_CACHE.get(key)
    if info is None:
        pt = parm.parmTemplate()
        tags = {}
        kind = "other"
        if pt.type() == hou.parmTemplateType.String:
            tags = pt.tags()
            st = pt.stringType()
            if tags.get("editor") == "1" or tags.get("editorlang"):
                kind = "code"
            elif st == hou.stringParmType.FileReference:
                kind = "file"
                tags = dict(tags)
                conds = []
                try:
                    for ctype, text in pt.conditionals().items():
                        if ctype in (hou.parmCondType.DisableWhen, hou.parmCondType.HideWhen) and text:
                            conds.append(text)
                except Exception:
                    pass
                tags["__off_when"] = conds
            elif st in (hou.stringParmType.NodeReference, hou.stringParmType.NodeReferenceList):
                kind = "noderef"
            else:
                kind = "string"
        info = (kind, tags)
        _PT_CACHE[key] = info
    return info


def has_keys(parm):
    """True when a STRING parm holds an expression or keys. keyframes() is cheap on
    string parms (they are hardly ever animated); never use it on every number parm:
    on baked animation it builds one object per key."""
    try:
        return bool(parm.keyframes())
    except Exception:
        return False


def safe_raw(parm):
    try:
        return parm.unexpandedString()
    except Exception:
        try:
            return parm.rawValue()
        except Exception:
            return ""


def eval_at(parm, frame):
    try:
        value = core.file_path(parm.evalAtFrame(frame))
        # A backslash before a frame variable escapes the dollar sign.
        # Recover only a plain absolute path containing an unresolved token.
        if isinstance(value, str) and "$" in value and core.SEQ_TOKEN.search(value):
            raw = safe_raw(parm)
            if (core.looks_absolute(raw) and "\\$" in raw and "`" not in raw
                    and not has_keys(parm) and not os.path.exists(value)):
                return hou.text.expandStringAtFrame(core.file_path(raw), frame)
        return value
    except Exception:
        return None


def is_light(node):
    return bool(_LIGHT_RX.search(node.type().name().split("::")[0]))


def in_material_context(node):
    cat = node.type().category().name()
    if cat in ("Vop", "Shop"):
        return True
    path = node.path()
    return path.startswith("/mat/") or path.startswith("/shop/")


def follow_source(parm):
    """The parm whose text really holds the path (follows chs() links).

    Returns (parm, note). A note means the path is not editable here.
    """
    seen = set()
    cur = parm
    for _ in range(8):
        if cur.path() in seen:
            break
        seen.add(cur.path())
        ref = cur.getReferencedParm()
        if ref is not None and ref.path() != cur.path():
            cur = ref
            continue
        if has_keys(cur):
            return cur, "path comes from an expression"
        raw = safe_raw(cur)
        m = _CHS_RX.match(raw)
        if m:
            nxt = cur.node().parm(m.group(1))
            if nxt is not None and nxt.path() != cur.path():
                cur = nxt
                continue
        break
    return cur, ""


def _strip_components(path, k):
    for _ in range(k):
        path = path.rsplit("/", 1)[0] if "/" in path else ""
    return path


def _components_after(raw_rest):
    """Number of '/' in raw text outside backticks."""
    depth, n = False, 0
    for ch in core.file_path(raw_rest):
        if ch == "`":
            depth = not depth
        elif ch == "/" and not depth:
            n += 1
    return n


# ------------------------------------------------------------ asset scan ---

def _classify_input(row, ctx, raw_for_status):
    if not row.files:
        return "missing"
    if core.is_inside(row.files[0], ctx.root):
        if core.uses_root_var(raw_for_status):
            return "ok"
        if raw_for_status.strip().startswith("$"):
            return "variable"
        return "absolute"
    return "external"


def _fill_files(row, a, b):
    rx, gl, _seq = core.pattern_from_evals(a, b)
    row.regex = rx
    if core.looks_absolute(a):
        row.files = core.match_files(rx, gl)
    elif a and "`" not in a:
        base = hou.text.expandString("$HIP")
        row.files = core.match_files(re.escape(core.nfc(core.file_path(base)) + "/") + rx,
                                     glob.escape(base + os.sep) + gl)
    if len(row.files) == 1 and os.path.isdir(row.files[0]):
        row.is_dir = True
        row.size = _tree_size(row.files[0])
        row.frames = "folder"
        return
    row.size = sum(core.file_size(f) for f in row.files)
    row.frames, row.gaps = core.frame_text(row.files, rx)


def _set_prefix(row, ctx, src_parm, raw, a, b, whole_value):
    """Fill the relink fields: which part of `raw` a relink swaps."""
    if whole_value:
        if not core.is_plain_dir_value(raw):
            return
        prefix_raw = raw.rstrip("/\\")
        prefix_exp = (eval_at(src_parm, ctx.f0) or "").rstrip("/")
        rel_a = a[len(prefix_exp) + 1:] if a.startswith(prefix_exp + "/") else None
        rel_b = b[len(prefix_exp) + 1:] if b and b.startswith(prefix_exp + "/") else rel_a
    else:
        prefix_raw = core.editable_prefix(raw)
        if prefix_raw is None:
            if raw and not core.looks_absolute(raw) and not raw.startswith("$") and "`" not in raw:
                # bare relative path: Houdini reads it from the working dir
                row.note = "relative path without $HIP"
                row.prefix_raw = ""
                row.prefix_exp = ""
                row.rel_a, row.rel_b = a, b
                row.rel_regex, _, _ = core.pattern_from_evals(a, b)
                row.rel_display = core.template_from_evals(a, b)
            return
        k = _components_after(raw[len(prefix_raw):])
        prefix_exp = _strip_components(a, k)
        rel_a = a[len(prefix_exp) + 1:] if prefix_exp and a.startswith(prefix_exp + "/") else None
        rel_b = (b[len(prefix_exp) + 1:] if b and prefix_exp and b.startswith(prefix_exp + "/")
                 else rel_a)
    if rel_a is None or not prefix_exp:
        return
    row.prefix_raw = prefix_raw
    row.prefix_exp = prefix_exp
    row.rel_a, row.rel_b = rel_a, rel_b
    row.rel_regex, _, _ = core.pattern_from_evals(rel_a, rel_b)
    row.rel_display = core.template_from_evals(rel_a, rel_b)


def _asset_group(node, path, is_output):
    if is_output:
        return "Outputs"
    if is_light(node):
        return "Lights"
    ext = core.ext_of(path)
    if ext in core.USD_EXT or node.type().category().name() == "Lop" and core.kind_of(path) == "geo":
        return "USD"
    if in_material_context(node):
        return "Materials"
    kind = core.kind_of(path)
    if kind == "geo":
        return "Geometry"
    if kind == "tex":
        return "Images"
    if node.type().category().name() in ("Sop", "Dop"):
        return "Geometry"
    return "Other"


def _file_row(ctx, node, parm, tags, show_parm=None):
    """One row for a file parm, or None when it is not a dependency."""
    mode = tags.get("filechooser_mode", "")
    cat = node.type().category().name()
    raw = safe_raw(parm)
    if core.is_internal(raw):
        return None
    script = bool(_SCRIPT_PARM.search(parm.name()))
    if script and _CODE_RX.search(raw.strip()):
        return None          # pre/post-render code, not a file
    is_output = mode == "write" or (cat == "Driver" and not script)
    try:
        at_default = parm.isAtDefault()
    except Exception:
        at_default = False
    if is_output and at_default:
        return None
    if any(raw.startswith(t) for t in _TEMP_VARS):
        return None
    a = eval_at(parm, ctx.f0)
    if not a or core.is_internal(a):
        return None
    if not core.looks_absolute(a) and "/" not in a and "\\" not in a:
        # a bare name: Houdini looks it up on HOUDINI_PATH (defcam.bgeo...), or it is
        # not a file at all (COP option strings, render scripts)
        if not core.known_ext(a) or not os.path.exists(os.path.join(ctx.hip, a)):
            return None
    b = eval_at(parm, ctx.f0 + 1)

    src, src_note = follow_source(parm)
    src_raw = safe_raw(src)
    row = AssetRow(key=parm.path(), node_path=node.path(),
                   parm_name=(show_parm or parm.name()), is_output=is_output,
                   resolved=a, display=raw if not has_keys(parm)
                   else core.template_from_evals(a, b))
    row.group = _asset_group(node, a, is_output)
    row.edit_parm = src.path()
    row.edit_raw = src_raw
    row.locked = src.node().isInsideLockedHDA() or src.isLocked()
    if src.path() != parm.path():
        row.note = "path set on {}".format(src.path())
    if src_note:
        row.note = src_note
        row.edit_parm = ""
    if row.locked:
        row.note = "inside a locked asset: read only"

    if is_output:
        if ctx.temp and core.is_inside(a, ctx.temp):
            return None
        if not ctx.settings.get("relink_outputs"):
            row.status = "output"
        elif core.is_inside(a, ctx.root):
            row.status = "ok" if core.uses_root_var(src_raw) else "absolute"
        else:
            row.status = "external"
        row.regex, _, _ = core.pattern_from_evals(a, b)
        if row.edit_parm and not row.locked:
            _set_prefix(row, ctx, src, src_raw, a, b, whole_value=False)
        return row

    _fill_files(row, a, b)
    if raw.startswith(("$HFS/", "${HFS}/")) and core.is_inside(a, ctx.hfs):
        return None
    if row.files and all(core.is_inside(f, ctx.hfs) for f in row.files[:1]):
        return None  # Houdini's own resources
    if not row.files and at_default:
        return None  # an unused default slot
    status = _classify_input(row, ctx, src_raw)
    if status is None:
        return None
    row.status = status
    if status == "missing" and switched_off(node, parm, tags):
        # a texture slot behind an off toggle, a cache name with caching off: no
        # alarm for a file nobody reads. A slot that is off but whose file exists
        # stays a normal row, so Locate still collects it for the day it is on.
        row.status = "unused"
        row.note = "switched off on the node, and the file is not on disk"
        return row
    if row.gaps:
        row.note = (row.note + "; " if row.note else "") + "{} frame(s) missing in the sequence".format(row.gaps)
    if row.edit_parm and not row.locked:
        _set_prefix(row, ctx, src, src_raw, a, b, whole_value=False)
    return row


def _filecache_row(ctx, node):
    """File Cache SOP: one row for the cache itself, relinked through basedir."""
    method = node.parm("filemethod")
    constructed = method is not None and method.eval() == 0 and node.parm("basedir") is not None
    out = node.parm("sopoutput") if constructed else node.parm("file")
    if out is None:
        return None
    a = eval_at(out, ctx.f0)
    if not a:
        return None
    b = eval_at(out, ctx.f0 + 1)
    edit = node.parm("basedir") if constructed else out
    src, src_note = follow_source(edit)
    raw = safe_raw(src)
    row = AssetRow(key=node.path() + "/" + edit.name(), node_path=node.path(),
                   parm_name=edit.name(), group="Geometry", resolved=a,
                   display=core.template_from_evals(a, b), edit_parm=src.path(), edit_raw=raw,
                   cache_tree=constructed)
    row.locked = src.node().isInsideLockedHDA() or src.isLocked()
    if src_note:
        row.note, row.edit_parm = src_note, ""
    _fill_files(row, a, b)
    if not row.files:
        row.status = "empty"
        load = node.parm("loadfromdisk")
        if load is not None and load.eval():
            row.status = "missing"
            row.note = "Load from Disk is on, but the cache is not on disk"
    else:
        row.status = _classify_input(row, ctx, raw) or "ok"
        if row.gaps:
            row.note = "{} frame(s) missing in the sequence".format(row.gaps)
    if row.edit_parm and not row.locked:
        _set_prefix(row, ctx, src, raw, a, b, whole_value=constructed)
    return row


def _hda_rows(ctx):
    libs = {}
    seen_types = {}
    for node in hou.node("/").allSubChildren(recurse_in_locked_nodes=True):
        t = node.type()
        tkey = t.nameWithCategory()
        lib = seen_types.get(tkey)
        if lib is None:
            d = t.definition()
            lib = d.libraryFilePath() if d is not None else ""
            seen_types[tkey] = lib
        if not lib:
            continue
        e = libs.setdefault(lib, {"types": {}, "first": None})
        e["types"].setdefault(tkey, 0)
        if not node.isInsideLockedHDA():
            e["types"][tkey] += 1
            if e["first"] is None:
                e["first"] = node.path()
    rows = []
    plugin = ctx.settings.get("plugin_patterns") or []
    for lib, e in libs.items():
        exp = hou.text.expandString(lib) if lib != "Embedded" else lib
        if lib != "Embedded" and core.is_inside(exp, ctx.hfs):
            continue
        used = {k: v for k, v in e["types"].items() if v}
        nested_only = not used
        names = sorted(used or e["types"])
        label = ", ".join(n.split("/", 1)[-1] for n in names[:3])
        if len(names) > 3:
            label += " +{}".format(len(names) - 3)
        count = sum(used.values())
        row = AssetRow(key="hda:" + exp, group="HDA", is_hda=True, hda_lib=exp,
                       hda_types=sorted(e["types"]), node_path=e["first"] or "",
                       parm_name=label, display=lib, resolved=exp,
                       frames=("{} node{}".format(count, "s" if count != 1 else "")
                               if count else "nested"))
        if nested_only:
            row.note = "used inside other assets"
        if lib == "Embedded":
            row.status = "embedded"
        elif core.matches_any(exp, plugin):
            row.status = "plugin"
        elif not os.path.exists(exp):
            row.status = "missing"
        elif core.is_inside(exp, ctx.root):
            row.status = "ok"
        else:
            row.status = "external"
        if lib != "Embedded":
            # also for a library that is gone: Locate then searches for it by name
            name = os.path.basename(exp.rstrip("/"))
            row.edit_parm = "hda"
            row.prefix_raw = os.path.dirname(exp.rstrip("/"))
            row.prefix_exp = row.prefix_raw
            row.rel_a = row.rel_b = row.rel_display = name
            row.rel_regex = re.escape(name)
            if os.path.exists(exp):
                row.files = [exp]
                row.size = _tree_size(exp)
        rows.append(row)
    return rows


def _tree_size(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for dp, _dn, fns in os.walk(path):
        for f in fns:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


def scan_assets(ctx):
    rows = []
    for node in iter_nodes():
        tname = node.type().name()
        if tname.startswith("filecache"):
            row = _filecache_row(ctx, node)
            if row is not None:
                rows.append(row)
            continue
        tkey = node.type().nameWithCategory()
        for parm in node.parms():
            kind, tags = parm_info(parm, tkey)
            if kind != "file":
                continue
            try:
                row = _file_row(ctx, node, parm, tags)
            except Exception as exc:  # never let one odd parm stop the scan
                row = AssetRow(key=parm.path(), node_path=node.path(), parm_name=parm.name(),
                               status="missing", note="scan error: {}".format(exc))
            if row is not None:
                rows.append(row)
    _link_duplicates(rows)
    rows.extend(_hda_rows(ctx))
    for r in rows:
        r.ignored = r.key in ctx.ignored
    return rows


def _link_duplicates(rows):
    """Parms that read their path from another listed parm follow its row."""
    by_edit = {}
    for r in rows:
        if r.edit_parm:
            by_edit.setdefault(r.edit_parm, []).append(r)
    for edit, group in by_edit.items():
        if len(group) < 2:
            continue
        primary = next((r for r in group if r.key == edit), None)
        for r in group:
            if r is primary:
                continue
            if primary is not None:
                r.edit_parm = ""  # the primary row relinks it
                r.note = "follows {}".format(edit)


# -------------------------------------------------------------- ref scan ---

def _context_root(path):
    parts = path.split("/")
    return parts[1] if len(parts) > 1 else ""


def resolve_literal(base, path):
    """(node, tail) for a node path or node/parm path, relative or absolute."""
    if not path:
        return None, ""
    node = base.node(path) if not path.startswith("/") else hou.node(path)
    if node is not None:
        return node, ""
    head, _, tail = path.rstrip("/").rpartition("/")
    if path.startswith("/"):
        if not head:
            return None, ""
        holder = hou.node(head)
    else:
        holder = base.node(head) if head else base
    if holder is None:
        return None, ""
    if holder.parm(tail) is not None or holder.parmTuple(tail) is not None:
        return holder, tail
    return None, ""


def relative_literal(base, node, tail):
    rel = base.relativePathTo(node)
    if tail:
        return tail if rel == "." else rel + "/" + tail
    return rel


def analyze_path(ctx, base, literal, anchored=False):
    """(status, target, suggestion, note) for one node path literal."""
    is_op = literal.startswith("op:")
    path = literal[3:] if is_op else literal
    if core.has_wildcards(path):
        if path.startswith("/"):
            return "manual", "", "", "pattern or variable: fix by hand"
        return "relative", "", "", "relative pattern"
    node, tail = resolve_literal(base, path)
    if node is None:
        if path.startswith("/") and _context_root(path) not in ctx.node_roots:
            return None, "", "", ""
        return "broken", "", "", "not found: {}".format(path)
    target = node.path() + ("/" + tail if tail else "")
    if not path.startswith("/"):
        return "relative", target, "", ""
    if anchored:
        return "anchored", target, "", ""
    if node.path().count("/") <= 1:
        return "global", target, "", "a top-level network: always absolute"
    if ctx.settings.get("keep_cross_context", True) and \
            _context_root(base.path()) != _context_root(node.path()):
        return "global", target, "", "absolute into another context, kept"
    rel = relative_literal(base, node, tail)
    return "absolute", target, ("op:" if is_op else "") + rel, ""


def _excerpt(text, limit=160):
    one = " ".join(text.split())
    return one if len(one) <= limit else one[:limit - 1] + "…"


def _code_kind(tags):
    lang = (tags.get("editorlang") or "").lower()
    if lang == "vex":
        return "VEX"
    if lang == "python":
        return "Python"
    if lang:
        return lang.capitalize()
    return "Code"


def scan_refs(ctx):
    rows = []
    for node in iter_nodes():
        tkey = node.type().nameWithCategory()
        for parm in node.parms():
            try:
                rows.extend(_parm_refs(ctx, node, parm, tkey))
            except Exception as exc:
                rows.append(RefRow(key=parm.path() + "|error", node_path=node.path(),
                                   parm_name=parm.name(), status="manual", kind="?",
                                   note="scan error: {}".format(exc)))
    unique, seen = [], set()
    for r in rows:
        if r.key in seen:
            continue
        seen.add(r.key)
        r.ignored = r.key in ctx.ignored
        unique.append(r)
    return unique


def _parm_refs(ctx, node, parm, tkey):
    try:
        if parm.isAtDefault(compare_temporary_defaults=True, compare_expressions=True):
            return []
    except Exception:
        pass
    kind, tags = parm_info(parm, tkey)
    out = []
    if kind == "other":
        # number / toggle / menu parms: rawValue() is the value, or the current
        # key's expression. A value has no '/', so no '/' means nothing to look at
        # (baked animation reads 'bezier()' here and is skipped at once).
        try:
            raw = parm.rawValue()
        except Exception:
            return out
        if "/" not in raw and "\\" not in raw:
            return out
        try:
            lang = parm.expressionLanguage()
        except Exception:
            return out
        language = "python" if lang == hou.exprLanguage.Python else "hscript"
        for s_, e_, q, value, lkind in core.find_literals(raw, ctx.node_roots):
            out.extend(_literal_row(ctx, node, parm, value, lkind, raw, "Expressions",
                                    "Python" if language == "python" else "HScript", "expr", language))
        return out

    keys = parm.keyframes()          # string parms: cheap, they are rarely animated
    if keys:
        seen = set()
        for kf in keys:
            try:
                expr = kf.expression()
                lang = kf.expressionLanguage()
            except Exception:
                continue
            if not expr or expr in seen or ("/" not in expr and "\\" not in expr):
                continue
            seen.add(expr)
            language = "python" if lang == hou.exprLanguage.Python else "hscript"
            for s_, e_, q, value, lkind in core.find_literals(expr, ctx.node_roots):
                out.extend(_literal_row(ctx, node, parm, value, lkind, expr,
                                        "Expressions", "Python" if language == "python" else "HScript",
                                        "expr", language))
        return out

    raw = safe_raw(parm)
    if "/" not in raw and "\\" not in raw:
        return out
    anchor = tags.get("oprelative", ".") or "."
    anchored = anchor != "."
    base = (hou.node(anchor) or node) if anchored else node

    if kind == "noderef":
        for tok in raw.split():
            if tok.startswith("/") or tok.startswith("op:/") or tok.startswith(".") \
                    or "/" in tok:
                status, target, sug, note = analyze_path(ctx, base, tok, anchored)
                if status is None:
                    continue
                out.append(RefRow(key="{}|{}".format(parm.path(), tok), group="Node paths",
                                  node_path=node.path(), parm_name=parm.name(),
                                  kind="Node", literal=tok, target=target,
                                  suggestion=sug, text=raw, status=status, note=note))
        return out

    if kind == "code":
        code_kind = _code_kind(tags)
        for s, e, q, value, lkind in core.find_literals(raw, ctx.node_roots):
            out.extend(_literal_row(ctx, node, parm, value, lkind, raw, "Code",
                                    code_kind, "value", code_kind.lower()))
        return out

    # file / plain string parms: backtick expressions and op: paths
    for s, e, q, value, lkind in core.find_backtick_literals(raw, ctx.node_roots):
        out.extend(_literal_row(ctx, node, parm, value, lkind, raw, "Expressions",
                                "HScript", "value", "hscript"))
    outside = core.BACKTICK.sub(lambda m: " " * len(m.group(0)), raw)
    for s, e, value in core.find_op_paths(outside):
        status, target, sug, note = analyze_path(ctx, node, value, anchored)
        if status is None:
            continue
        out.append(RefRow(key="{}|{}".format(parm.path(), value), group="Node paths",
                          node_path=node.path(), parm_name=parm.name(), kind="op:",
                          literal=value, target=target, suggestion=sug, text=raw,
                          status=status, note=note))
    if kind == "string" and raw.startswith("/") and " " not in raw and "`" not in raw:
        if _context_root(raw) in ctx.node_roots and hou.node(raw) is not None:
            status, target, sug, note = analyze_path(ctx, node, raw, anchored)
            if status is not None:
                out.append(RefRow(key="{}|{}".format(parm.path(), raw), group="Node paths",
                                  node_path=node.path(), parm_name=parm.name(),
                                  kind="Node", literal=raw, target=target,
                                  suggestion=sug, text=raw, status=status, note=note))
    return out


def _literal_row(ctx, node, parm, value, lkind, text, group, kind, where, language):
    key = "{}|{}".format(parm.path(), value)
    if lkind == "file":
        status, note, sug = "manual", "absolute file path in {}".format(kind), ""
        exp = value
        if core.is_inside(exp, ctx.root):
            sug = ctx.root_raw(exp)
            if kind == "HScript":
                status, note = "absolute", "file inside the project"
            else:
                note = "file inside the project; {} does not expand ${}".format(kind, ctx.root_var)
        elif not os.path.exists(exp):
            status, note = "broken", "file not found"
        return [RefRow(key=key, group=group, node_path=node.path(), parm_name=parm.name(),
                       kind=kind + " file", literal=value, target=value, suggestion=sug,
                       text=_excerpt(text), where=where, language=language,
                       status=status, note=note)]
    status, target, sug, note = analyze_path(ctx, node, value)
    if status is None:
        return []
    if status == "absolute" and kind not in ("VEX", "Python", "HScript"):
        status, note = "manual", "{} script: fix by hand".format(kind)
    return [RefRow(key=key, group=group, node_path=node.path(), parm_name=parm.name(),
                   kind=kind, literal=value, target=target, suggestion=sug,
                   text=_excerpt(text), where=where, language=language,
                   status=status, note=note)]


# -------------------------------------------------------------- summary ---

def counts(rows):
    out = {GREEN: 0, YELLOW: 0, RED: 0, GREY: 0}
    for r in rows:
        out[r.level] += 1
    return out
