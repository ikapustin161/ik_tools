"""Library storage: the settings file, the library file (read, normalize, write, merge).

No Qt: the panel, the Tab menu tools and the node menu all use it. hou only for the
settings path.
"""

import copy
import datetime
import json
import os
import re
import tempfile
import time
from pathlib import PureWindowsPath
import uuid

import hou

# User data is independent of the installed package.
SETTINGS_PATH = os.path.join(hou.homeHoudiniDirectory(), "ik_snippets.json")
DEFAULT_LIBRARY_PATH = os.path.join(
    hou.homeHoudiniDirectory(), "ik_data", "snippets", "snippets.json")

GENERAL_CATEGORY = "General"

# label -> (node type, extra parms)
WRANGLE_TYPES = [
    ("Point", "attribwrangle", {"class": "point"}),
    ("Primitive", "attribwrangle", {"class": "primitive"}),
    ("Vertex", "attribwrangle", {"class": "vertex"}),
    ("Detail", "attribwrangle", {"class": "detail"}),
    ("Volume", "volumewrangle", {}),
    ("Deformation", "deformationwrangle", {}),
    ("Rig", "kinefx::rigattribwrangle", {}),
    ("POP", "popwrangle", {}),
]
WRANGLE_TYPE_LABELS = [t[0] for t in WRANGLE_TYPES]

# hou category name -> display label for preset contexts
CONTEXT_LABELS = {"Object": "OBJ", "Driver": "ROP", "Cop2": "COP2"}


def context_label(category_name):
    return CONTEXT_LABELS.get(category_name, category_name.upper())


def _empty_library():
    return {
        "wrangle_categories": [GENERAL_CATEGORY],
        "note_categories": [GENERAL_CATEGORY],
        "preset_categories": [GENERAL_CATEGORY],
        "wrangles": [],
        "notes": [],
        "presets": [],
        "trash": [],            # Recently Deleted: {"kind", "deleted", "entry"}
    }


ENTRY_KEYS = (("wrangles", "wrangle_categories"), ("notes", "note_categories"),
              ("presets", "preset_categories"))
ENTRY_KINDS = tuple(key for key, _categories in ENTRY_KEYS)
SAFE_ID = re.compile(r"^[0-9A-Za-z_-]{1,64}$")
TRASH_DAYS = 30             # Recently Deleted keeps an entry this long
RECENT_COUNT = 6            # entries in Recent, per tab
STAMP = "%Y-%m-%dT%H:%M:%S"


class LibraryError(Exception):
    """The library file is there but cannot be read as a library."""


def load_settings():
    settings = {"library_path": DEFAULT_LIBRARY_PATH}
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return settings
    if isinstance(data, dict):
        settings.update(data)
    if not isinstance(settings.get("library_path"), str) or not settings["library_path"]:
        settings["library_path"] = DEFAULT_LIBRARY_PATH
    return settings


def save_settings(settings):
    write_file_atomic(SETTINGS_PATH, json.dumps(
        settings, indent=2, ensure_ascii=False).encode("utf-8"))


def write_file_atomic(path, raw):
    """Write bytes through a temp file next to path, swapped in at the end: a crash mid-write
    never leaves a cut-off file, and two writers (two Houdini sessions) never share a temp file."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        # A file watcher may briefly hold the destination on Windows.
        # Retry only a locked/access-denied rename and never delete the original.
        for delay in (0.01, 0.02, 0.04, 0.08, None):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError as exc:
                if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                    raise
                time.sleep(delay)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def safe_file_name(name):
    """name when it is a plain file name (no folders, not hidden), else None: a hand-edited or
    foreign library must not reach files outside presets/."""
    if (not isinstance(name, str) or not name or name.startswith(".") or
            "/" in name or "\\" in name or os.path.basename(name) != name or
            name.endswith((" ", ".")) or PureWindowsPath(name).is_reserved() or
            re.search(r'[<>:"|?*\x00-\x1f]', name)):
        return None
    return name


def _normalize_entry(kind, entry, categories, seen_ids):
    """A clean copy of one entry of kind, or None when it is not an entry at all."""
    if not isinstance(entry, dict):
        return None
    entry = dict(entry)
    entry_id = entry.get("id")
    if not isinstance(entry_id, str) or not SAFE_ID.match(entry_id) or entry_id in seen_ids:
        entry_id = uuid.uuid4().hex
    seen_ids.add(entry_id)
    entry["id"] = entry_id
    name = entry.get("name")
    entry["name"] = name if isinstance(name, str) and name.strip() else "Unnamed"
    category = entry.get("category")
    if not isinstance(category, str) or not category.strip():
        entry["category"] = categories[0]
    if kind == "wrangles":
        if entry.get("type") not in WRANGLE_TYPE_LABELS:
            entry["type"] = "Point"
        if not isinstance(entry.get("code"), str):
            entry["code"] = ""
        if not isinstance(entry.get("channels"), dict):
            entry["channels"] = {}
    elif kind == "notes":
        if not isinstance(entry.get("text"), str):
            entry["text"] = ""
    else:
        for key in ("file", "context"):
            if not isinstance(entry.get(key), str):
                entry[key] = ""
        nodes = entry.get("nodes")
        entry["nodes"] = [n for n in nodes if isinstance(n, str)] if isinstance(nodes, list) else []
    return entry


def normalize_library(data):
    """A library dict whatever the file held: lists where lists belong, entries with a unique,
    plain id and a name, categories as unique names. Unknown keys are kept as they are."""
    base = _empty_library()
    base.update(data)
    seen_ids = set()
    for entries_key, categories_key in ENTRY_KEYS:
        categories = []
        raw = base[categories_key] if isinstance(base[categories_key], list) else []
        for category in raw:
            if isinstance(category, str) and category.strip() and category not in categories:
                categories.append(category)
        base[categories_key] = categories or [GENERAL_CATEGORY]
        raw = base[entries_key] if isinstance(base[entries_key], list) else []
        entries = [_normalize_entry(entries_key, e, base[categories_key], seen_ids) for e in raw]
        base[entries_key] = [e for e in entries if e is not None]
    trash = []
    for item in base["trash"] if isinstance(base["trash"], list) else []:
        if not isinstance(item, dict) or item.get("kind") not in ENTRY_KINDS:
            continue
        categories = base[dict(ENTRY_KEYS)[item["kind"]]]
        entry = _normalize_entry(item["kind"], item.get("entry"), categories, seen_ids)
        if entry is None:
            continue
        deleted = item.get("deleted")
        if not isinstance(deleted, str) or _parse_stamp(deleted) is None:
            deleted = _stamp(datetime.datetime.now())
        trash.append({"kind": item["kind"], "deleted": deleted, "entry": entry})
    base["trash"] = trash
    return base


def _stamp(moment):
    return moment.replace(microsecond=0).strftime(STAMP)


def _parse_stamp(text):
    try:
        return datetime.datetime.strptime(text, STAMP)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Recently Deleted
# ---------------------------------------------------------------------------

def trash_items(data, kind):
    return [item for item in data["trash"] if item["kind"] == kind]


def move_to_trash(data, kind, entry, now=None):
    """Take an entry out of its list into Recently Deleted (its preset file stays on disk)."""
    data[kind] = [e for e in data[kind] if e["id"] != entry["id"]]
    data["trash"].append({"kind": kind, "deleted": _stamp(now or datetime.datetime.now()),
                          "entry": entry})


def restore_from_trash(data, entry_id):
    """Put an entry from Recently Deleted back into its category (made again if it is gone).
    Returns (kind, entry), or None when it is not in the trash."""
    for item in data["trash"]:
        if item["entry"]["id"] == entry_id:
            break
    else:
        return None
    data["trash"].remove(item)
    kind, entry = item["kind"], item["entry"]
    categories = data[dict(ENTRY_KEYS)[kind]]
    if entry.get("category") not in categories:
        categories.append(entry["category"])
    if any(e["id"] == entry["id"] for e in data[kind]):
        entry["id"] = uuid.uuid4().hex
    data[kind].append(entry)
    return kind, entry


def drop_from_trash(data, entry_ids):
    """Take items out of Recently Deleted for good. Returns the items taken (their preset files
    are for the caller to delete)."""
    taken = [item for item in data["trash"] if item["entry"]["id"] in entry_ids]
    data["trash"] = [item for item in data["trash"] if item not in taken]
    return taken


def expired_trash(data, now=None):
    """Ids of the items deleted more than TRASH_DAYS ago."""
    limit = (now or datetime.datetime.now()) - datetime.timedelta(days=TRASH_DAYS)
    return set(item["entry"]["id"] for item in data["trash"]
               if (_parse_stamp(item["deleted"]) or limit) < limit)


def preset_file(library_path, entry):
    """The entry's file in presets/ next to the library, or None when its name is not a plain
    file name."""
    name = safe_file_name(entry.get("file"))
    return os.path.join(os.path.dirname(library_path), "presets", name) if name else None


# ---------------------------------------------------------------------------
# Recent (kept in the settings: it is this machine's use, not library content)
# ---------------------------------------------------------------------------

def recent_ids(settings, kind):
    recent = settings.get("recent")
    ids = recent.get(kind) if isinstance(recent, dict) else None
    return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []


def mark_used(kind, entry_ids):
    """Put entries at the top of Recent. Reads and writes the settings file at once, so every
    panel and the Tab menu share one list. Returns the new settings."""
    settings = load_settings()
    ids = list(entry_ids) + [i for i in recent_ids(settings, kind) if i not in entry_ids]
    recent = settings.get("recent") if isinstance(settings.get("recent"), dict) else {}
    recent[kind] = ids[:RECENT_COUNT]
    settings["recent"] = recent
    try:
        save_settings(settings)
    except OSError:
        pass                    # Recent is a convenience: a read-only settings folder is fine
    return settings


def forget_recent(kind, entry_ids=None):
    """Take entries (all of the kind when None) out of Recent. Returns the new settings."""
    settings = load_settings()
    recent = settings.get("recent") if isinstance(settings.get("recent"), dict) else {}
    recent[kind] = [] if entry_ids is None else [
        i for i in recent_ids(settings, kind) if i not in entry_ids]
    settings["recent"] = recent
    try:
        save_settings(settings)
    except OSError:
        pass
    return settings


# ---------------------------------------------------------------------------
# the file
# ---------------------------------------------------------------------------

def read_bytes(path):
    """The file's bytes, or None when there is no file. Raises OSError when it cannot be read."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def parse_library(raw):
    """A normalized library from the bytes of a library file (None, no file: an empty library).
    Raises LibraryError when they are not a library."""
    if raw is None:
        return _empty_library()
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:               # also a UnicodeDecodeError
        raise LibraryError(str(exc))
    if not isinstance(data, dict):
        raise LibraryError("the file holds a %s, not a library" % type(data).__name__)
    return normalize_library(data)


def load_library(path):
    """The library at path, empty when there is no file. Raises LibraryError."""
    try:
        return parse_library(read_bytes(path))
    except OSError as exc:
        raise LibraryError(str(exc))


def save_library(path, data):
    """Write the library; returns the bytes written."""
    raw = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
    write_file_atomic(path, raw)
    return raw


def _merge_list(base_list, our_list, their_list, key):
    """Our edits of one list (base -> ours: added, changed, removed by key) put on theirs."""
    base_items = dict((key(i), i) for i in base_list)
    our_keys = set(key(i) for i in our_list)
    merged = copy.deepcopy(their_list)
    position = dict((key(i), n) for n, i in enumerate(merged))
    for item in our_list:
        if base_items.get(key(item)) == item:
            continue                        # not touched here
        if key(item) in position:
            merged[position[key(item)]] = copy.deepcopy(item)
        else:
            position[key(item)] = len(merged)
            merged.append(copy.deepcopy(item))
    removed = set(base_items) - our_keys
    return [i for i in merged if key(i) not in removed]


def merge_library(base, ours, theirs):
    """This panel's edits (base -> ours) put on top of a library changed elsewhere (theirs):
    entries added, changed or deleted here (Recently Deleted too), categories added or deleted
    here. Everything else, the order of entries included, is theirs."""
    result = copy.deepcopy(theirs)
    for entries_key, categories_key in ENTRY_KEYS:
        result[entries_key] = _merge_list(base[entries_key], ours[entries_key],
                                          theirs[entries_key], lambda e: e["id"])
        categories = result[categories_key]
        for category in ours[categories_key]:
            if category not in base[categories_key] and category not in categories:
                categories.append(category)
        removed = [c for c in base[categories_key] if c not in ours[categories_key]]
        result[categories_key] = [c for c in categories if c not in removed] or [GENERAL_CATEGORY]
    result["trash"] = _merge_list(base["trash"], ours["trash"], theirs["trash"],
                                  lambda item: item["entry"]["id"])
    # an entry restored here and deleted there (or the other way) must not be in both places
    live = set(e["id"] for key in ENTRY_KINDS for e in result[key])
    result["trash"] = [item for item in result["trash"] if item["entry"]["id"] not in live]
    return result
