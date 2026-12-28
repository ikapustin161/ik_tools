"""Scene changes for IK Localizer: Locate (collect + relink), Make Relative,
Remove, Replace Path, Ignore.

Locate runs in three steps so the UI can copy in a thread:
    plan = plan_locate(rows, ctx)        # decide, no changes
    results = core.run_copy_jobs(plan.copy_jobs())   # files only, no hou
    report = apply_plan(plan, results)   # parameter edits, one undo step
"""
import glob
import os
import re
import subprocess
import sys

import hou

from . import core, scan

ACTIONABLE = ("absolute", "external", "variable", "missing")


# ------------------------------------------------------------------ plan ---

class PlanItem(object):
    def __init__(self, row, action, new_raw="", jobs=None, dest="", note=""):
        self.row = row
        self.action = action        # 'relink' | 'copy' | 'hda'
        self.new_raw = new_raw
        self.jobs = jobs or []      # [(src, dst, reuse)]
        self.dest = dest            # folder the files end up in
        self.note = note
        self.error = ""


class Plan(object):
    def __init__(self):
        self.items = []
        self.skipped = []           # [(row, reason)]

    def subset(self, items):
        """The same plan with only `items` kept (the rows left checked in the dialog)."""
        sub = Plan()
        sub.items = list(items)
        sub.skipped = self.skipped
        return sub

    def copy_jobs(self):
        seen, out = set(), []
        for it in self.items:
            for src, dst, reuse in it.jobs:
                if reuse or (src, dst) in seen:
                    continue
                seen.add((src, dst))
                out.append((src, dst))
        return out

    def copy_bytes(self):
        total = 0
        for src, _dst in self.copy_jobs():
            try:
                total += os.path.getsize(src) if os.path.isfile(src) else 0
            except OSError:
                pass
        return total

    def reused(self):
        return len({dst for it in self.items for _s, dst, reuse in it.jobs if reuse})

    def summary_lines(self):
        lines = []
        for it in self.items:
            r = it.row
            what = {"relink": "relink", "copy": "copy + relink", "hda": "copy + install"}[it.action]
            lines.append("{}  {}  [{}]".format(r.node_path, r.parm_name, what))
            lines.append("    {}".format(r.edit_raw or r.display))
            lines.append("    -> {}".format(it.new_raw))
            if it.note:
                lines.append("    ({})".format(it.note))
        if self.skipped:
            lines.append("")
            lines.append("--- not changed ---")
            for r, why in self.skipped:
                lines.append("{}  {}: {}".format(r.node_path, r.parm_name, why))
        return lines


def _dest_kind(row, sample):
    if row.is_hda:
        return "hda"
    kind = core.kind_of(sample)
    if row.is_output:
        return "geo" if kind == "geo" else "render"
    if kind == "misc" or row.is_dir:
        if row.group in ("Geometry", "USD"):
            return "geo"
        if row.group in ("Materials", "Lights", "Images"):
            return "tex"
        if row.is_dir and kind == "misc":
            return "misc"
    return kind


def replace_prefix(raw, prefix_raw, new_prefix):
    if prefix_raw == "":
        return new_prefix + "/" + core.file_path(raw)
    if not raw.startswith(prefix_raw):
        raise ValueError("value changed since the scan")
    tail = raw[len(prefix_raw):]
    # Keep embedded expressions byte-for-byte, including escaped quotes.
    return new_prefix + "`".join(part if i % 2 else core.file_path(part)
                                    for i, part in enumerate(tail.split("`")))


def _expand_rels(src_base, files):
    """Relative paths of every file to copy (a folder becomes its files)."""
    rels = []
    for f in files:
        if os.path.isdir(f):
            for dp, dn, fns in os.walk(f):
                dn[:] = [d for d in dn if not d.startswith(".")]
                for fn in fns:
                    if fn.startswith(".") or fn.endswith(".ik_tmp"):
                        continue
                    rels.append(os.path.relpath(os.path.join(dp, fn), src_base))
        else:
            rels.append(os.path.relpath(f, src_base))
    if any(r.startswith("..") for r in rels):
        return None
    return rels


def _usd_extra(path, src_base):
    """Nested layers / assets of a USD file that live under src_base (relative paths)."""
    try:
        from pxr import UsdUtils
        layers, assets, _unresolved = UsdUtils.ComputeAllDependencies(path)
    except Exception:
        return [], 0
    rels, outside = [], 0
    for item in list(layers) + list(assets):
        p = getattr(item, "realPath", None) or str(item)
        if not p or not os.path.isfile(p) or core.norm(p) == core.norm(path):
            continue
        if core.is_inside(p, src_base):
            rels.append(os.path.relpath(p, src_base))
        else:
            outside += 1
    return rels, outside


def _search_roots(ctx):
    """Project root, $JOB and the user's search folders; never Houdini's own
    install (the Steam build sets $JOB to it) nor a folder holding it."""
    roots = [ctx.root]
    job = hou.text.expandString("$JOB")
    if job and not job.startswith("$") and os.path.isdir(job) and not core.is_inside(job, ctx.root):
        roots.append(job)
    for p in ctx.settings.get("search_paths") or []:
        p = hou.text.expandString(p)
        if os.path.isdir(p):
            roots.append(p)
    home = os.path.expanduser("~")
    return [r for r in roots
            if not core.is_inside(r, ctx.hfs) and not core.is_inside(ctx.hfs, r)
            and core.norm(r) not in (core.norm(home), core.norm("/"))]


def _find_missing(row, ctx, index=None):
    """New prefix folder holding the missing files, or None. Newest wins."""
    if not row.rel_a:
        return None, []
    name_a = row.rel_a.replace("\\", "/").rsplit("/", 1)[-1]
    name_b = (row.rel_b or row.rel_a).replace("\\", "/").rsplit("/", 1)[-1]
    name_rx, _g, _s = core.pattern_from_evals(name_a, name_b)
    depth = row.rel_a.replace("\\", "/").count("/")
    if index is not None:
        if "index" not in index:      # one walk per Locate, built on the first missing file
            index["index"] = core.FileIndex(_search_roots(ctx), ctx.settings.get("skip_dirs") or ())
        found = index["index"].find(name_rx)
    else:
        found = core.search_files(name_rx, _search_roots(ctx), ctx.settings.get("skip_dirs") or ())
    # the folder must end with the same sub folders as the original
    sub = row.rel_a.replace("\\", "/").rsplit("/", 1)[0] if depth else ""
    good = {}
    for d, files in found.items():
        dd = d.replace("\\", "/")
        if sub and not core.fold(dd).endswith(core.fold("/" + sub)):
            continue
        good[d] = files
    best = core.newest_dir(good)
    if best is None:
        return None, []
    prefix = best
    for _ in range(depth):
        prefix = os.path.dirname(prefix)
    rx, gl, _s = core.pattern_from_evals(row.rel_a, row.rel_b)
    full_rx = re.escape(core.nfc(core.file_path(prefix).rstrip("/")) + "/") + rx
    full_gl = glob.escape(prefix.rstrip("/\\") + os.sep) + gl
    files = core.match_files(full_rx, full_gl)
    return prefix, files


def _output_prefix(raw):
    """Literal folder at the start of an output path."""
    cut = len(raw)
    for ch in ("$", "`"):
        i = raw.find(ch)
        if i >= 0:
            cut = min(cut, i)
    head = raw[:cut]
    slash = core.file_path(head).rfind("/")
    if slash <= 0:
        return None
    return raw[:slash]


def plan_locate(rows, ctx, include_outputs=False):
    plan = Plan()
    planner = core.CopyPlanner()
    folders = ctx.settings.get("folders") or core.DEFAULT_SETTINGS["folders"]
    done = set()
    index = {}            # the file index for missing files, built once on first need
    for row in rows:
        if row.ignored or row.status not in ACTIONABLE:
            continue
        if row.is_output and not include_outputs:
            plan.skipped.append((row, "outputs are left as they are (settings)"))
            continue
        if not row.editable:
            plan.skipped.append((row, row.note or "the path is built by an expression: fix by hand"))
            continue
        key = row.hda_lib if row.is_hda else row.edit_parm
        if key in done:
            continue
        try:
            item = _plan_row(row, ctx, planner, folders, index)
        except Exception as exc:
            plan.skipped.append((row, str(exc)))
            continue
        if isinstance(item, str):
            plan.skipped.append((row, item))
            continue
        done.add(key)
        plan.items.append(item)
    return plan


def _plan_row(row, ctx, planner, folders, index=None):
    root = ctx.root
    if row.is_output:
        lit = _output_prefix(row.edit_raw)
        if lit and core.looks_absolute(lit):
            prefix_raw, prefix_exp = lit, lit
        else:
            prefix_raw, prefix_exp = row.prefix_raw, row.prefix_exp
        if prefix_raw is None:
            return "the output path is built by an expression"
        if row.status == "absolute" or core.is_inside(prefix_exp, root):
            new_prefix = ctx.root_raw(prefix_exp)
        else:
            sample = row.rel_display or row.resolved
            new_prefix = ctx.root_raw(os.path.join(root, folders[_dest_kind(row, sample)]))
        return PlanItem(row, "relink", replace_prefix(row.edit_raw, prefix_raw, new_prefix))

    src_base, files = row.prefix_exp, list(row.files)
    note = ""
    if row.status == "missing":
        found_prefix, found_files = _find_missing(row, ctx, index)
        if not found_prefix or not found_files:
            return "not found on disk (searched the project and the search folders)"
        src_base, files = found_prefix, found_files
        note = "found in {}".format(found_prefix)

    if not files:
        return "no files on disk"

    if row.is_hda:
        rels = _expand_rels(src_base, files)
        dest = os.path.join(root, folders["hda"])
        if core.is_inside(files[0], root):
            return PlanItem(row, "hda", ctx.root_raw(files[0]), [], os.path.dirname(files[0]), note)
        chosen = planner.choose(src_base, rels, dest, os.path.basename(src_base))
        if chosen is None:
            return "a different file with this name is already in the project"
        jobs = planner.jobs(src_base, rels, chosen)
        return PlanItem(row, "hda", ctx.root_raw(os.path.join(chosen, os.path.basename(files[0]))),
                        jobs, chosen, note)

    # inside the project already: only the text of the path changes
    if core.is_inside(src_base, root) or (src_base == "" and row.status != "missing"):
        base = src_base or ctx.hip
        new_prefix = ctx.root_raw(base)
        return PlanItem(row, "relink", replace_prefix(row.edit_raw, row.prefix_raw, new_prefix),
                        [], base, note)

    rels = _expand_rels(src_base, files)
    if rels is None:
        return "files lie outside the folder the path names"
    sample = row.rel_display or files[0]
    if core.ext_of(sample) in core.USD_EXT and not row.is_dir:
        extra, outside = _usd_extra(files[0], src_base)
        rels += [r for r in extra if r not in rels]
        if outside:
            note = (note + "; " if note else "") + \
                "{} nested USD file(s) outside its folder not collected".format(outside)
    kind = _dest_kind(row, sample)
    dest = os.path.join(root, folders.get(kind, kind))
    if kind == "geo" and len(files) > 1 and not row.cache_tree:
        dest = os.path.join(dest, core.sequence_stem(os.path.basename(row.rel_display or sample)))
    chosen = planner.choose(src_base, rels, dest, os.path.basename(src_base.rstrip("/\\")))
    if chosen is None:
        return "a different file with this name is already in the project"
    jobs = planner.jobs(src_base, rels, chosen)
    new_raw = replace_prefix(row.edit_raw, row.prefix_raw, ctx.root_raw(chosen))
    return PlanItem(row, "copy", new_raw, jobs, chosen, note)


# ------------------------------------------------------- plan, as a table ---

FOLDER_ORDER = ("geo", "tex", "hda", "misc", "render")
ACTION_RANK = {"install": 3, "copy": 2, "reuse": 1, "relink": 0}


def _short(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def _size(path):
    return core.file_size(path)


def plan_view(plan, ctx):
    """The plan regrouped for the dialog: one entry per file (or sequence) under
    the project folder it lands in, with every parameter that uses it.

    Returns [(folder, [entry])]; entry: action ('copy' | 'install' | 'reuse' |
    'relink'), name, source, parms, items (the PlanItem of each parm), files, size.
    """
    folders = {}
    for it in plan.items:
        r = it.row
        parm = "{}  {}".format(r.node_path, r.parm_name)
        if it.jobs:
            dest_rel = os.path.relpath(it.dest, ctx.root).replace("\\", "/")
            top, _, sub = dest_rel.partition("/")
            if len(it.jobs) == 1:
                name = os.path.basename(it.jobs[0][1])
            elif r.cache_tree and r.rel_display:
                name = r.rel_display
            else:
                name = os.path.basename(r.rel_display or "") or "{} files".format(len(it.jobs))
            if sub:
                name = sub + "/" + name
            copying = any(not reuse for _s, _d, reuse in it.jobs)
            action = ("install" if it.action == "hda" else "copy") if copying else \
                ("install" if it.action == "hda" else "reuse")
            source = _short(os.path.dirname(it.jobs[0][0]))
            files = len(it.jobs)
            size = sum(_size(src) for src, _d, _r in it.jobs)
        else:
            m = re.match(r"^\$\{?(?:HIP|JOB)\}?/(.*)$", it.new_raw)
            rest = m.group(1) if m else it.new_raw
            top, _, name = rest.partition("/")
            if not name:
                top, name = "", top
            action = "install" if it.action == "hda" else "relink"
            old = (r.edit_raw or r.display).replace("\\", "/")
            source = _short(old.rsplit("/", 1)[0]) if "/" in old else old
            files = len(r.files)
            size = r.size
        entries = folders.setdefault(top, {})
        e = entries.get(name)
        if e is None:
            e = entries[name] = {"action": action, "name": name, "source": source,
                                 "parms": [], "items": [], "files": files, "size": size}
        elif ACTION_RANK[action] > ACTION_RANK[e["action"]]:
            e["action"] = action
        e["parms"].append(parm)
        e["items"].append(it)

    def order(top):
        return (FOLDER_ORDER.index(top) if top in FOLDER_ORDER else len(FOLDER_ORDER), top)

    return [(top, sorted(folders[top].values(), key=lambda e: e["name"].lower()))
            for top in sorted(folders, key=order)]


# ----------------------------------------------------------------- apply ---

class Report(object):
    def __init__(self):
        self.relinked = 0
        self.copied = 0
        self.reused = 0
        self.installed = 0
        self.errors = []            # [(where, text)]
        self.skipped = 0

    def text(self):
        parts = []
        if self.copied:
            parts.append("copied {} file{}".format(self.copied, "s" if self.copied != 1 else ""))
        if self.reused:
            parts.append("reused {}".format(self.reused))
        if self.relinked:
            parts.append("relinked {}".format(self.relinked))
        if self.installed:
            parts.append("installed {} HDA".format(self.installed))
        if self.skipped:
            parts.append("{} left as is".format(self.skipped))
        if self.errors:
            parts.append("{} error{}".format(len(self.errors), "s" if len(self.errors) != 1 else ""))
        return ", ".join(parts) or "nothing to do"


def apply_plan(plan, results, ctx):
    """Edit parms / install HDAs for every plan item whose files all arrived."""
    report = Report()
    report.skipped = len(plan.skipped)
    report.copied = sum(1 for v in results.values() if v is None)
    report.reused = plan.reused()
    with hou.undos.group("IK Localizer: Locate"):
        for it in plan.items:
            failed = [results.get((s, d)) for s, d, reuse in it.jobs
                      if not reuse and results.get((s, d)) is not None]
            if failed:
                it.error = failed[0]
                report.errors.append((it.row.node_path, "copy failed: " + it.error))
                continue
            try:
                if it.action == "hda":
                    _install_hda(it)
                    report.installed += 1
                else:
                    _relink(it, ctx)
                    report.relinked += 1
            except Exception as exc:
                it.error = str(exc)
                report.errors.append((it.row.node_path + " " + it.row.parm_name, it.error))
    return report


def _relink(it, ctx):
    row = it.row
    parm = hou.parm(row.edit_parm)
    if parm is None:
        raise ValueError("parameter is gone")
    if parm.isLocked() or parm.node().isInsideLockedHDA():
        raise ValueError("parameter is locked")
    if scan.has_keys(parm):
        raise ValueError("parameter is animated or has an expression")
    current = scan.safe_raw(parm)
    if current != row.edit_raw:
        raise ValueError("value changed since the scan")
    lost = [d for _s, d, _r in it.jobs if not os.path.exists(d)]
    if lost:
        raise ValueError("not in the project after the copy: " + lost[0])
    parm.set(it.new_raw, follow_parm_reference=False)
    # check: the parm the row shows must now read inside the project
    if row.files or row.status == "missing":
        shown = hou.parm(row.key) if not row.cache_tree else None
        probe = shown if shown is not None else parm
        try:
            value = probe.evalAtFrame(ctx.f0)
        except Exception:
            value = ""
        if row.cache_tree:
            value = os.path.join(hou.text.expandString(it.new_raw), row.rel_a or "")
        if value and core.looks_absolute(value) and not row.is_output:
            if not core.is_inside(value, ctx.root):
                parm.set(current, follow_parm_reference=False)
                raise ValueError("after relink the path still points outside the project: " + value)


def _install_hda(it):
    path = it.new_raw
    expanded = hou.text.expandString(path)
    if not os.path.exists(expanded):
        raise ValueError("copied library is missing: " + expanded)
    # The same call the collector uses (verified on a reopen): install for this
    # session from the $HIP path and make its definitions the current ones.
    hou.hda.installFile(path, oplibraries_file=None, change_oplibraries_file=False,
                        force_use_assets=True)
    for d in hou.hda.definitionsInFile(expanded):
        try:
            d.setIsPreferred(True)
        except Exception:
            pass
    bad = []
    for tkey in it.row.hda_types:
        cat, _, name = tkey.partition("/")
        t = hou.nodeType(cat + "/" + name) if cat else None
        d = t.definition() if t is not None else None
        if d is None:
            continue
        lib = hou.text.expandString(d.libraryFilePath())
        if core.norm(lib) != core.norm(expanded):
            bad.append(name)
    if bad:
        raise ValueError("still loaded from the old library: " + ", ".join(bad))


# ---------------------------------------------------------- make relative ---

def make_relative(rows):
    """Rewrite absolute node paths as relative ones. Returns (done, errors)."""
    by_parm = {}
    for r in rows:
        if r.ignored or not r.fixable:
            continue
        path = r.key.split("|", 1)[0]
        style = "token" if r.kind == "Node" else ("op" if r.kind == "op:" else "quoted")
        by_parm.setdefault((path, r.where, style), []).append(r)
    done, errors = 0, []
    with hou.undos.group("IK Localizer: Make Relative"):
        for (path, _where, _style), items in by_parm.items():
            parm = hou.parm(path)
            if parm is None:
                errors.append((path, "parameter is gone"))
                continue
            node = parm.node()
            good = []
            for r in items:
                if not _resolves_same(node, r):
                    errors.append((path, "{} would not point to {}".format(r.suggestion, r.target)))
                else:
                    good.append(r)
            if not good:
                continue
            try:
                done += _rewrite(parm, good)
            except Exception as exc:
                errors.append((path, str(exc)))
    return done, errors


def _resolves_same(node, r):
    if r.kind.endswith("file"):
        return True
    path = r.suggestion[3:] if r.suggestion.startswith("op:") else r.suggestion
    target, tail = scan.resolve_literal(node, path)
    if target is None:
        return False
    return target.path() + ("/" + tail if tail else "") == r.target


def _swap_quoted(text, items):
    for r in items:
        rx = re.compile(r"([\"'])" + re.escape(r.literal) + r"\1")
        text = rx.sub(lambda m: m.group(1) + r.suggestion + m.group(1), text)
    return text


def _rewrite(parm, items):
    keys = parm.keyframes()
    if items[0].where == "expr":
        if not keys:
            raise ValueError("the expression is gone")
        before = _eval(parm)
        changed = 0
        for kf in keys:
            try:
                expr, lang = kf.expression(), kf.expressionLanguage()
            except Exception:
                continue
            new = _swap_quoted(expr, items)
            if new != expr:
                kf.setExpression(new, lang)
                parm.setKeyframe(kf)
                changed += 1
        after = _eval(parm)
        if not _same_value(before, after):
            raise ValueError("value changed after the rewrite ({} -> {}); undo with Cmd+Z".format(before, after))
        return len(items) if changed else 0
    if keys:
        raise ValueError("parameter is animated")
    raw = scan.safe_raw(parm)
    kind = items[0].kind
    if kind == "Node":
        lits = {r.literal: r.suggestion for r in items}
        new = " ".join(lits.get(tok, tok) for tok in raw.split(" "))
    elif kind == "op:":
        new = raw
        for r in items:
            new = re.sub(re.escape(r.literal) + r"(?![\w./\-])", lambda m: r.suggestion, new)
    else:
        new = _swap_quoted(raw, items)
    if new == raw:
        return 0
    parm.set(new, follow_parm_reference=False)
    return len(items)


def _eval(parm):
    try:
        return parm.eval()
    except Exception as exc:
        return "error: {}".format(exc)


def _same_value(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= 1e-6 * max(1.0, abs(a))
    return a == b


# ------------------------------------------------------- small row actions ---

def remove(rows):
    """Clear the path of file rows (one undo step). Returns (done, errors)."""
    done, errors = 0, []
    with hou.undos.group("IK Localizer: Remove"):
        for r in rows:
            if r.is_hda or r.cache_tree:
                errors.append((r.node_path, "not removable here"))
                continue
            parm = hou.parm(r.key)
            if parm is None or parm.isLocked() or parm.node().isInsideLockedHDA():
                errors.append((r.node_path, "parameter is locked or gone"))
                continue
            try:
                if parm.keyframes():
                    parm.deleteAllKeyframes()
                parm.set("", follow_parm_reference=False)
                done += 1
            except Exception as exc:
                errors.append((r.node_path, str(exc)))
    return done, errors


def replace_path(row, picked, ctx):
    """Point a row at a file the user picked. Keeps the original frame token
    when the picked file belongs to the same kind of sequence."""
    parm = hou.parm(row.edit_parm or row.key)
    if parm is None:
        raise ValueError("parameter is gone")
    value = picked.strip()
    exp = hou.text.expandString(value)
    if core.looks_absolute(exp) and core.is_inside(exp, ctx.root):
        value = ctx.root_raw(exp) if "$" not in value else value
    with hou.undos.group("IK Localizer: Replace Path"):
        if parm.keyframes():
            parm.deleteAllKeyframes()
        if row.cache_tree:
            parm.set(value.rstrip("/"), follow_parm_reference=False)
        else:
            parm.set(value, follow_parm_reference=False)


def set_ignored(rows, ignored):
    keys = scan.load_ignored()
    for r in rows:
        if ignored:
            keys.add(r.key)
        else:
            keys.discard(r.key)
    with hou.undos.group("IK Localizer: Ignore"):
        scan.save_ignored(keys)


def go_to_node(path):
    node = hou.node(path) if path else None
    if node is None:
        return False
    try:
        node.setSelected(True, clear_all_selected=True)
        node.setCurrent(True, clear_all_selected=False)
    except hou.Error:
        pass
    try:
        pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
        if pane is not None:
            pane.setCurrentNode(node)
            pane.homeToSelection()
    except Exception:
        pass
    return True


def reveal(path):
    """Show a file in Finder / Explorer (its folder when the file is missing)."""
    target = path
    while target and not os.path.exists(target):
        parent = os.path.dirname(target)
        if parent == target:
            return False
        target = parent
    if not target:
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", target])
        elif os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(target)])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(target) or target])
        return True
    except OSError:
        return False
