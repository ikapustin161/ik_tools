"""Pure helpers for IK Localizer: no hou, no Qt.

Everything here is plain Python 3.9+ so it can be unit-tested with the system
python3 (tests/test_core.py). The Houdini side (scan.py, actions.py) feeds it
strings and paths and turns the answers into parameter edits.
"""
import fnmatch
import glob
import hashlib
import json
import os
import re
import shutil
import sys
import unicodedata

# ------------------------------------------------------------------ files ---

IMAGE_EXT = {
    ".jpg", ".jpeg", ".png", ".exr", ".tif", ".tiff", ".tga", ".hdr", ".hdri",
    ".pic", ".rat", ".tx", ".tex", ".bmp", ".gif", ".webp", ".psd", ".dds",
    ".ies", ".sxr", ".dpx", ".cin", ".jp2", ".heic", ".avif", ".rstexbin",
    ".mov", ".mp4", ".avi", ".mkv",
}
GEO_EXT = {
    ".bgeo", ".geo", ".bgeo.sc", ".bgeo.gz", ".geo.gz", ".bgeo.lzma",
    ".obj", ".fbx", ".abc", ".vdb", ".ply", ".stl", ".gltf", ".glb", ".sc",
    ".sim", ".simdata", ".sim.sc", ".bphys", ".hclassic", ".bhclassic",
    ".rs", ".rsproxy", ".ass", ".bpoly", ".poly", ".lidar", ".las", ".laz",
    ".e57", ".pc", ".ptc", ".dae", ".3ds", ".x_t", ".step", ".stp", ".iges",
    ".usd", ".usda", ".usdc", ".usdz",
}
USD_EXT = {".usd", ".usda", ".usdc", ".usdz"}
HDA_EXT = {".hda", ".otl", ".hdanc", ".otlnc", ".hdalc", ".otllc"}
DOUBLE_EXT = (".bgeo.sc", ".bgeo.gz", ".geo.gz", ".bgeo.lzma", ".sim.sc")

# Sequence and tile tokens of Houdini file paths. `$FSTART`, `$FPS` and
# friends are excluded by the look-ahead.
SEQ_TOKEN = re.compile(
    r"\$\{(?:FF|F\d*)\}"
    r"|\$(?:FF|F\d*)(?![A-Za-z0-9_])"
    r"|<UDIM>|<udim>|%\(UDIM\)d|<UVTILE>|<uvtile>"
    r"|<U2?>|<V2?>|<u2?>|<v2?>|%\(U\)d|%\(V\)d"
)
# The part of a frame number that a token can match.
_NUM = r"-?\d+"
_FLOAT = r"-?\d+(?:\.\d+)?"

INTERNAL_PREFIXES = ("op:", "opdef:", "oplib:", "temp:")


def ext_of(path):
    """Lower-case extension, double extensions like .bgeo.sc kept whole."""
    name = os.path.basename(path).lower()
    for dbl in DOUBLE_EXT:
        if name.endswith(dbl):
            return dbl
    return os.path.splitext(name)[1]


def kind_of(path):
    """'geo' | 'tex' | 'hda' | 'misc' by file extension."""
    ext = ext_of(path)
    if ext in HDA_EXT:
        return "hda"
    if ext in IMAGE_EXT:
        return "tex"
    if ext in GEO_EXT:
        return "geo"
    return "misc"


MISC_EXT = {".py", ".json", ".txt", ".csv", ".xml", ".ocio", ".cube", ".lut",
            ".3dl", ".csp", ".spi1d", ".spi3d", ".clf", ".wav", ".mp3", ".aif",
            ".aiff", ".ogg", ".flac", ".ttf", ".otf", ".ttc", ".ai", ".eps", ".svg",
            ".pdf", ".vfl", ".vex", ".h", ".osl", ".oso", ".mtlx", ".bclip",
            ".clip", ".chan", ".bchan", ".cmd", ".hip", ".hiplc", ".hipnc", ".lop",
            ".gz", ".zip", ".mdd", ".bvh", ".fbm"}


def known_ext(path):
    ext = ext_of(path)
    return ext in IMAGE_EXT or ext in GEO_EXT or ext in HDA_EXT or ext in MISC_EXT


def is_internal(value):
    v = value.strip()
    return (not v) or v == "Embedded" or v.startswith(INTERNAL_PREFIXES)


def looks_absolute(path):
    """POSIX absolute, Windows drive or UNC path."""
    return (path.startswith("/") or path.startswith("\\\\")
            or bool(re.match(r"^[A-Za-z]:[\\/]", path)))


# macOS (APFS) and Windows ignore case and Unicode form when they look a file up:
# a parm may say "Ёлка.png" (one code point per letter) while the disk lists the
# decomposed name, or "tex" for "Tex". exists() finds
# both; every comparison and folder-listing match here must too.
CASE_INSENSITIVE = sys.platform in ("darwin", "win32")
RX_FLAGS = re.IGNORECASE if CASE_INSENSITIVE else 0


def nfc(text):
    """One Unicode form for text that comes from Houdini or from the disk."""
    if not text or text.isascii():
        return text
    return unicodedata.normalize("NFC", text)


def fold(path):
    """Comparison key of a path: one Unicode form, case folded where the file system ignores case."""
    path = nfc(path)
    return path.casefold() if CASE_INSENSITIVE else path


_REAL = {}


def clear_caches():
    """Forget cached folder facts (called at the start of every scan)."""
    _REAL.clear()
    _LISTING.clear()
    _SIZES.clear()


def norm(path):
    """realpath + normcase, with the folder part cached (scans ask about the same
    folders thousands of times)."""
    # Resolve a directory itself too. Houdini can use a short (8.3)
    # installation path, while definitions use the long directory name.
    if path in _REAL:
        return _REAL[path]
    folder, name = os.path.split(path)
    if os.path.isdir(path) or not name or os.path.islink(path):
        result = os.path.realpath(path)
    else:
        result = os.path.join(norm(folder), name) if folder and folder != path else path
    key = fold(os.path.normcase(os.path.normpath(result)))
    _REAL[path] = key
    return key


def is_inside(path, root):
    """True when `path` is `root` or lies under it (symlinks resolved)."""
    if not path or not root:
        return False
    try:
        p, r = norm(path), norm(root)
        return os.path.commonpath([p, r]) == r
    except ValueError:  # different drives on Windows
        return False


def uses_root_var(raw):
    """Raw value starts with $HIP / $JOB (the portable forms)."""
    return bool(re.match(r"^\$\{?(HIP|JOB)\}?(/|$)", file_path(raw.strip())))


def human_size(n):
    if n is None:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return ("{:.0f} {}" if unit == "B" else "{:.1f} {}").format(n, unit)
        n /= 1024.0
    return ""


# -------------------------------------------------------- path templates ---

def protect_tokens(raw):
    """Replace sequence tokens by placeholders that survive $VAR expansion.

    Returns (text, tokens). `restore_regex` turns the expanded text back into
    a regular expression, `restore_glob` into a glob pattern.
    """
    tokens = []

    def repl(m):
        tokens.append(m.group(0))
        return "@@IKT{}@@".format(len(tokens) - 1)

    return SEQ_TOKEN.sub(repl, raw), tokens


_PLACEHOLDER = re.compile(r"@@IKT(\d+)@@")


def token_regex(token):
    t = token.strip("${}")
    if token in ("<UDIM>", "<udim>", "%(UDIM)d"):
        return r"\d{4}"
    if token in ("<UVTILE>", "<uvtile>"):
        return r"u\d+_v\d+"
    if token.startswith("<") or token.startswith("%("):
        return r"\d+"
    if t == "FF":
        return _FLOAT
    if t.startswith("F"):
        pad = t[1:]
        return r"-?\d{%d,}" % int(pad) if pad else _NUM
    return _NUM


def restore_regex(expanded, tokens):
    """Expanded text with placeholders -> full-match regex (one group per token)."""
    out, pos = [], 0
    for m in _PLACEHOLDER.finditer(expanded):
        out.append(re.escape(expanded[pos:m.start()]))
        out.append("(" + token_regex(tokens[int(m.group(1))]) + ")")
        pos = m.end()
    out.append(re.escape(expanded[pos:]))
    return "".join(out)


def restore_glob(expanded):
    out, pos = [], 0
    for m in _PLACEHOLDER.finditer(expanded):
        out.append(glob.escape(expanded[pos:m.start()]))
        out.append("*")
        pos = m.end()
    out.append(glob.escape(expanded[pos:]))
    return "".join(out)


def restore_display(expanded, tokens):
    return _PLACEHOLDER.sub(lambda m: tokens[int(m.group(1))], expanded)


def diff_split(a, b):
    """Two evaluations of one path at different frames -> (prefix, suffix).

    Finds the single number that changes between the two strings, so
    expression-driven paths (backticks, padzero, chs chains, File Cache)
    still enumerate their whole sequence. None when they do not differ by
    exactly one number.
    """
    if a is None or b is None or a == b or not a or not b:
        return None
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    j = 0
    while j < n - i and a[-1 - j] == b[-1 - j]:
        j += 1
    while i > 0 and (a[i - 1].isdigit() or a[i - 1] == "-"):
        i -= 1
    while j > 0 and a[len(a) - j].isdigit():
        j -= 1
    num = re.compile(_FLOAT)
    if not (num.fullmatch(a[i:len(a) - j]) and num.fullmatch(b[i:len(b) - j])):
        return None
    return a[:i], a[len(a) - j:]


def file_path(value):
    """Use one separator for Houdini, disk paths and sequence expressions."""
    return value.replace("\\", "/") if isinstance(value, str) else value


def pattern_from_evals(a, b):
    """(regex, glob, is_sequence) for a path evaluated at frames f and f+1.

    The frame number becomes the named group 'frame'; tile tokens such as
    <UDIM> (Houdini leaves them unexpanded) become digit groups.
    """
    a = nfc(file_path(a) or "")
    b = nfc(file_path(b)) if b is not None else None
    split = diff_split(a, b)
    if split is None:
        text, toks = protect_tokens(a)
        return restore_regex(text, toks), restore_glob(text), bool(toks)
    pre, suf = split
    ptext, ptoks = protect_tokens(pre)
    stext, stoks = protect_tokens(suf)
    regex = (restore_regex(ptext, ptoks) + r"(?P<frame>-?\d+(?:\.\d+)?)"
             + restore_regex(stext, stoks))
    return regex, restore_glob(ptext) + "*" + restore_glob(stext), True


def template_from_evals(a, b):
    """Evaluated path with its frame number shown as $F / $F4 again."""
    split = diff_split(a, b)
    if split is None:
        return a or ""
    pre, suf = split
    mid = a[len(pre):len(a) - len(suf)]
    digits = mid.lstrip("-")
    pad = len(digits) if digits.startswith("0") and len(digits) > 1 else 0
    return pre + ("$F{}".format(pad) if pad else "$F") + suf


_LISTING = {}
_SIZES = {}


def file_size(path):
    """Size of a file, cached for the scan (one cache read by many nodes)."""
    size = _SIZES.get(path)
    if size is None:
        try:
            size = os.path.getsize(path) if os.path.isfile(path) else 0
        except OSError:
            size = 0
        _SIZES[path] = size
    return size


def _listing(folder):
    names = _LISTING.get(folder)
    if names is None:
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        _LISTING[folder] = names
    return names


def match_files(regex, pattern):
    """Existing files for a pattern (regex and glob from pattern_from_evals).

    No wildcard: one exists() check. Wildcards only in the file name: the folder
    is listed once per scan and the names are matched. Wildcards in folders:
    glob (in both Unicode forms), then the regex confirms. Matching ignores
    Unicode form and, on macOS / Windows, case, like the file system does; the
    paths returned are the ones on disk.
    """
    if not glob.has_magic(pattern):
        unescaped = re.sub(r"\[(.)\]", r"\1", pattern)
        return [unescaped] if os.path.exists(unescaped) else []
    rx = re.compile(regex, RX_FLAGS)
    folder, name = os.path.split(pattern)
    if not glob.has_magic(folder):
        folder = re.sub(r"\[(.)\]", r"\1", folder)
        out = [os.path.join(folder, f) for f in _listing(folder)]
        return sorted(p for p in out if rx.fullmatch(nfc(file_path(p))))
    found = set(glob.glob(pattern)) | set(glob.glob(unicodedata.normalize("NFD", pattern)))
    return sorted(p for p in found if rx.fullmatch(nfc(file_path(p))) and os.path.exists(p))


def frame_text(files, regex):
    """('1001-1240', gaps) for a sequence; ('N files', 0) for tiles."""
    if len(files) < 2:
        return "", 0
    rx = re.compile(regex, RX_FLAGS)
    nums = []
    if "frame" in rx.groupindex:
        for f in files:
            m = rx.fullmatch(nfc(file_path(f)))
            if m and m.group("frame") is not None:
                try:
                    nums.append(float(m.group("frame")))
                except ValueError:
                    pass
    if not nums:
        return "{} files".format(len(files)), 0
    nums = sorted(set(nums))
    lo, hi = nums[0], nums[-1]
    whole = all(x == int(x) for x in nums)
    fmt = (lambda x: str(int(x))) if whole else (lambda x: "{:g}".format(x))
    gaps = int(hi - lo + 1 - len(nums)) if whole else 0
    return "{}-{}".format(fmt(lo), fmt(hi)), max(gaps, 0)


def editable_prefix(raw):
    """Leading part of a raw path that can be swapped for another folder.

    It ends right before a '/', and holds no backtick and no sequence token,
    so swapping it keeps every token and expression after it untouched.
    None when the value has no such folder part.
    """
    cut = len(raw)
    m = SEQ_TOKEN.search(raw)
    if m:
        cut = min(cut, m.start())
    bt = raw.find("`")
    if bt >= 0:
        cut = min(cut, bt)
    head = raw[:cut]
    slash = max(head.rfind("/"), head.rfind("\\"))
    if slash <= 0:
        return None
    return raw[:slash]


def is_plain_dir_value(raw):
    """A directory parm value that can be swapped whole (no tokens, no backticks)."""
    return bool(raw) and "`" not in raw and not SEQ_TOKEN.search(raw)


def sequence_stem(name):
    """'sim.$F4.bgeo.sc' -> 'sim'; used as a sub folder for geo sequences."""
    stem = SEQ_TOKEN.split(name)[0]
    stem = re.sub(r"[._\-\s]+$", "", stem)
    for dbl in DOUBLE_EXT:
        if stem.lower().endswith(dbl):
            stem = stem[:-len(dbl)]
    stem = os.path.splitext(stem)[0] if "." in stem and not stem.startswith(".") else stem
    stem = re.sub(r"[^\w\-]+", "_", stem).strip("_")
    return stem or "sequence"


def safe_name(name):
    return re.sub(r"[^\w\-.]+", "_", name).strip("_") or "files"


# ---------------------------------------------------- content comparison ---

_CHUNK = 4 * 1024 * 1024


def _digest(path, size):
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        if size <= 4 * _CHUNK:
            while True:
                block = fh.read(_CHUNK)
                if not block:
                    break
                h.update(block)
        else:
            for offset in (0, size // 2, max(size - _CHUNK, 0)):
                fh.seek(offset)
                h.update(fh.read(_CHUNK))
    return h.hexdigest()


_SLICE = 256 * 1024


def _same_slices(a, b, size):
    """Compare three 256 KB slices (start, middle, end); the whole file when small."""
    with open(a, "rb") as fa, open(b, "rb") as fb:
        if size <= 3 * _SLICE:
            return fa.read() == fb.read()
        for offset in (0, size // 2, size - _SLICE):
            fa.seek(offset)
            fb.seek(offset)
            if fa.read(_SLICE) != fb.read(_SLICE):
                return False
    return True


def same_content(a, b):
    """'Is this the same file' test for the reuse rule.

    Same size and the same whole-second mtime (copy2 keeps it, so this is the
    usual "collected before" case): three 256 KB slices are compared, fast even
    for hundreds of textures. Other mtime: a full hash up to 16 MB, three 4 MB
    slices above.
    """
    try:
        sa, sb = os.stat(a), os.stat(b)
    except OSError:
        return False
    if os.path.isdir(a) or os.path.isdir(b):
        return False
    if sa.st_size != sb.st_size:
        return False
    try:
        if int(sa.st_mtime) == int(sb.st_mtime):
            return _same_slices(a, b, sa.st_size)
        return _digest(a, sa.st_size) == _digest(b, sb.st_size)
    except OSError:
        return False


# ------------------------------------------------------ copy planning ---

class CopyPlanner(object):
    """Chooses destination folders and remembers what this run will write.

    `choose(src_base, rels, dest_dir, alt)` returns the first folder among
    dest_dir, dest_dir/alt, dest_dir/alt_2... where every file either does
    not exist yet or already holds the same content (then it is reused, not
    copied). Files planned earlier in the same run count as existing.
    """

    def __init__(self):
        self.planned = {}  # fold(dest file) -> source file

    def _conflict(self, src, dst):
        key = fold(dst)
        prev = self.planned.get(key)
        if prev is not None:
            return fold(prev) != fold(src) and not same_content(prev, src)
        if os.path.exists(dst):
            return not same_content(src, dst)
        return False

    def choose(self, src_base, rels, dest_dir, alt):
        alt = safe_name(alt or "extra")
        candidates = [dest_dir, os.path.join(dest_dir, alt)]
        candidates += [os.path.join(dest_dir, "{}_{}".format(alt, i)) for i in range(2, 50)]
        for cand in candidates:
            if norm(cand) == norm(src_base):
                return cand  # already there
            if not any(self._conflict(os.path.join(src_base, r), os.path.join(cand, r)) for r in rels):
                return cand
        return None

    def jobs(self, src_base, rels, dest):
        """(src, dst, reuse) per file; registers the destinations.

        reuse means the file is already on disk in the project. A file that
        another parameter of this run also copies is NOT reuse: every item keeps
        its own copy job (Plan.copy_jobs merges the duplicates), so leaving one
        parameter out never drops the copy the others need.
        """
        out = []
        for r in rels:
            src, dst = os.path.join(src_base, r), os.path.join(dest, r)
            reuse = norm(src) == norm(dst) or (os.path.exists(dst) and same_content(src, dst))
            self.planned.setdefault(fold(dst), src)
            out.append((src, dst, reuse))
        return out


_CLONE = None


def _clonefile():
    """macOS clonefile(2): an APFS copy-on-write clone, instant and taking no
    extra disk space (1 GB: 0.01 s against 0.3 s). None where it is missing."""
    global _CLONE
    if _CLONE is None:
        _CLONE = False
        if sys.platform == "darwin":
            try:
                import ctypes
                import ctypes.util
                libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
                fn = libc.clonefile
                fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
                fn.restype = ctypes.c_int
                _CLONE = fn
            except Exception:
                _CLONE = False
    return _CLONE or None


def copy_file(src, dst, progress=None, cancelled=None):
    """Copy through a temp file and rename, so a cancel never leaves a half file
    that a later run would take for a finished copy. Keeps the mtime (copy2).

    On one APFS volume the copy is a clone (instant, no extra space); across
    volumes, or if cloning fails, it is copied in 4 MB blocks that a cancel stops.
    """
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".ik_tmp"
    try:
        if os.path.lexists(tmp):
            os.remove(tmp)
        clone = _clonefile()
        if clone is not None and clone(os.fsencode(src), os.fsencode(tmp), 0) == 0:
            if progress is not None:
                progress(os.path.getsize(tmp))
        else:
            if os.path.lexists(tmp):
                os.remove(tmp)
            with open(src, "rb") as fi, open(tmp, "wb") as fo:
                while True:
                    if cancelled is not None and cancelled():
                        raise KeyboardInterrupt("cancelled")
                    block = fi.read(_CHUNK)
                    if not block:
                        break
                    fo.write(block)
                    if progress is not None:
                        progress(len(block))
        shutil.copystat(src, tmp)
        os.replace(tmp, dst)
    finally:
        if os.path.lexists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def run_copy_jobs(jobs, progress=None, cancelled=None):
    """jobs: [(src, dst)]. Returns {(src, dst): None | error text}."""
    results = {}
    for src, dst in jobs:
        if cancelled is not None and cancelled():
            results[(src, dst)] = "cancelled"
            continue
        try:
            if progress is not None:
                progress(0, dst)
            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                copy_file(src, dst,
                          (lambda n: progress(n, None)) if progress else None,
                          cancelled)
            results[(src, dst)] = None
        except KeyboardInterrupt:
            results[(src, dst)] = "cancelled"
        except Exception as exc:  # report, keep going with the rest
            results[(src, dst)] = str(exc)
    return results


# -------------------------------------------------- missing file search ---

class FileIndex(object):
    """One walk of the search folders, reused for every missing file of a Locate.

    Skips hidden folders and `skip_dirs` (case-insensitive names) and stops after
    `limit` directory entries (`truncated` then says so). One walk instead of one
    per missing file: on 100k cache frames that is 64 ms saved per missing row.
    """

    def __init__(self, roots, skip_dirs=(), limit=2000000):
        self.entries = []          # (dirpath, names, names in one Unicode form)
        self.truncated = False
        skip = {s.lower() for s in skip_dirs}
        seen, count = set(), 0
        for root in roots:
            if not root or not os.path.isdir(root):
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                real = norm(dirpath)
                if real in seen:
                    dirnames[:] = []
                    continue
                seen.add(real)
                dirnames[:] = [d for d in dirnames
                               if not d.startswith(".") and d.lower() not in skip]
                if filenames:
                    self.entries.append((dirpath, filenames, [nfc(f) for f in filenames]))
                count += len(filenames) + len(dirnames)
                if count > limit:
                    self.truncated = True
                    return

    def find(self, name_regex):
        """{directory: [files]} whose basename fully matches `name_regex`."""
        rx = re.compile(name_regex, RX_FLAGS)
        found = {}
        for dirpath, names, folded in self.entries:
            hits = [os.path.join(dirpath, n) for n, f in zip(names, folded) if rx.fullmatch(f)]
            if hits:
                found[dirpath] = hits
        return found


def search_files(name_regex, roots, skip_dirs=(), limit=2000000):
    """Files under `roots` whose basename fully matches `name_regex`: {dir: [files]}."""
    return FileIndex(roots, skip_dirs, limit).find(name_regex)


def newest_dir(found):
    """Folder whose matching files were saved last (user rule: newest by mtime)."""
    best, best_t = None, -1.0
    for d, files in found.items():
        try:
            t = max(os.path.getmtime(f) for f in files)
        except (OSError, ValueError):
            continue
        if t > best_t:
            best, best_t = d, t
    return best


# ------------------------------------------------ references in strings ---

QUOTED = re.compile(r"(\"|')((?:\\.|(?!\1)[^\\\n])*)\1")
BACKTICK = re.compile(r"`([^`]*)`")
OP_PATH = re.compile(r"op:(/[\w.\-/]*\w)")
FS_ROOTS = ("Users", "Volumes", "tmp", "private", "home", "mnt", "opt",
            "Applications", "var", "Library", "System", "net", "media", "srv")


def literal_kind(value, node_roots):
    """What a string literal from an expression or code holds.

    'node' for /obj/..., /mat/... (first part is a child of '/'),
    'op' for op:/..., 'file' for a filesystem path, None otherwise.
    """
    if value.startswith("op:/"):
        return "op"
    if not value.startswith("/") or len(value) < 2:
        if re.match(r"^[A-Za-z]:[\\/]", value) or value.startswith("\\\\"):
            return "file"
        return None
    first = value[1:].split("/", 1)[0]
    if first in node_roots:
        return "node"
    if first in FS_ROOTS or value.startswith("//"):
        return "file"
    return None


def find_literals(text, node_roots):
    """Quoted literals in code / expressions: [(start, end, quote, value, kind)].

    start/end delimit the value without its quotes.
    """
    out = []
    for m in QUOTED.finditer(text):
        value = m.group(2)
        kind = literal_kind(value, node_roots)
        if kind:
            out.append((m.start(2), m.end(2), m.group(1), value, kind))
    return out


def find_backtick_literals(text, node_roots):
    """Literals inside `...` sections of a string parm value."""
    out = []
    for bt in BACKTICK.finditer(text):
        base = bt.start(1)
        for s, e, q, v, k in find_literals(bt.group(1), node_roots):
            out.append((base + s, base + e, q, v, k))
    return out


def find_op_paths(text):
    """op:/abs/path occurrences outside of quotes: [(start, end, value)]."""
    return [(m.start(), m.end(), m.group(0)) for m in OP_PATH.finditer(text)]


def replace_spans(text, spans):
    """spans: [(start, end, new)] -> text with each span replaced."""
    for start, end, new in sorted(spans, key=lambda s: s[0], reverse=True):
        text = text[:start] + new + text[end:]
    return text


def has_wildcards(path):
    return any(c in path for c in "*?[]^@") or "$" in path or "`" in path


# ------------------------------------------------------------- settings ---

DEFAULT_SETTINGS = {
    "root_var": "HIP",
    "folders": {"geo": "geo", "tex": "tex", "hda": "hda", "misc": "misc",
                "render": "render"},
    # HDA libraries matching these (case-insensitive fnmatch on the full path)
    # are plugin software: shown as Plugin, never collected. $HFS always is.
    "plugin_patterns": ["*redshift*", "*deadline*", "*/SideFXLabs*"],
    # Extra folders searched for missing files (besides the project root).
    "search_paths": [],
    "skip_dirs": ["backup", "render", "renders", ".git", "__pycache__"],
    # Keep /obj -> /mat, /out -> /obj ... absolute: moving a network into a
    # subnet breaks relative paths into another context, not absolute ones.
    "keep_cross_context": True,
    # Render / cache outputs (ROPs) are shown for reference and never localized,
    # unless this is turned on.
    "relink_outputs": False,
    "show_ignored": False,
    "problems_only": False,
    "window": None,
}


def merge_settings(data):
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    if isinstance(data, dict):
        for k, v in data.items():
            if k == "folders" and isinstance(v, dict):
                out["folders"].update({kk: str(vv) for kk, vv in v.items() if vv})
            elif k in out:
                out[k] = v
    return out


def load_settings(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return merge_settings(json.load(fh))
    except (OSError, ValueError):
        return merge_settings(None)


def save_settings(path, settings):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(settings, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def matches_any(path, patterns):
    low = path.replace("\\", "/").lower()
    return any(fnmatch.fnmatch(low, p.lower()) for p in patterns if p)
