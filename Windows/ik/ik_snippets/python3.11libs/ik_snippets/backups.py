"""Snapshots of the library: the JSON file and presets/ in one zip in backups/.

Pure Python (no hou, no Qt), so tests and a plain python3 can use it too.
The panel takes a snapshot before it writes the library, at most once per
MIN_INTERVAL and only when the library differs from the newest snapshot, so a
snapshot always holds the state before a round of edits. Before a delete or an
overwrite it takes one whatever the time (force).

Kept (prune): every snapshot of the last KEEP_ALL_DAYS, then the last one of
each day up to KEEP_DAILY_DAYS, then the last one of each month, for good.
"""

import datetime
import json
import os
import shutil
import tempfile
import unicodedata
import zipfile
import re
from pathlib import PureWindowsPath

MIN_INTERVAL = 15 * 60   # seconds between automatic snapshots
KEEP_ALL_DAYS = 2        # every snapshot younger than this is kept
KEEP_DAILY_DAYS = 90     # then the last one of each day; older: the last one of each month
STAMP_FORMAT = "%Y-%m-%d_%H-%M-%S"
PRESETS = "presets"


def backups_dir(library_path):
    return os.path.join(os.path.dirname(library_path), "backups")


def _prefix(library_path):
    return os.path.splitext(os.path.basename(library_path))[0] + "_"


def list_backups(library_path):
    """[(datetime, zip path)] of the library's snapshots, newest first."""
    prefix = _prefix(library_path)
    folder = backups_dir(library_path)
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    result = []
    for name in names:
        if not (name.startswith(prefix) and name.endswith(".zip")):
            continue
        try:
            stamp = datetime.datetime.strptime(
                name[len(prefix):-len(".zip")], STAMP_FORMAT)
        except ValueError:
            continue
        result.append((stamp, os.path.join(folder, name)))
    result.sort(reverse=True)
    return result


def _library_files(library_path):
    """{name in the zip: path on disk} for the library as it is now."""
    files = {os.path.basename(library_path): library_path}
    presets = os.path.join(os.path.dirname(library_path), PRESETS)
    if os.path.isdir(presets):
        for name in sorted(os.listdir(presets)):
            path = os.path.join(presets, name)
            if os.path.isfile(path) and not name.startswith("."):
                files[PRESETS + "/" + name] = path
    return files


def _same_as(zip_path, files):
    try:
        with zipfile.ZipFile(zip_path) as archive:
            if sorted(archive.namelist()) != sorted(files):
                return False
            for name, path in files.items():
                with open(path, "rb") as f:
                    if archive.read(name) != f.read():
                        return False
    except (OSError, zipfile.BadZipFile, KeyError):
        return False
    return True


def snapshot(library_path, force=False, now=None):
    """Zip the library into backups/. Returns the new zip, or None if skipped.

    Skipped when there is no library file, when the newest snapshot is younger
    than MIN_INTERVAL (unless force), or when nothing changed since it.
    """
    if not os.path.isfile(library_path):
        return None
    now = (now or datetime.datetime.now()).replace(microsecond=0)
    existing = list_backups(library_path)
    if existing and not force:
        # abs: a snapshot right after a forced one is stamped a second ahead (see below)
        age = (now - existing[0][0]).total_seconds()
        if abs(age) < MIN_INTERVAL:
            return None
    files = _library_files(library_path)
    if existing and _same_as(existing[0][1], files):
        return None

    folder = backups_dir(library_path)
    os.makedirs(folder, exist_ok=True)
    # one snapshot per second: a forced one right after another moves on a second
    if existing and now <= existing[0][0]:
        now = existing[0][0] + datetime.timedelta(seconds=1)
    path = os.path.join(
        folder, _prefix(library_path) + now.strftime(STAMP_FORMAT) + ".zip")
    # a temp file of its own: two Houdini sessions can snapshot in the same second
    fd, tmp_path = tempfile.mkstemp(prefix=".snapshot_", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, source in files.items():
                archive.write(source, name)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    prune(library_path, now)
    return path


def kept(snapshots, now):
    """Of [(datetime, path)] newest first, the paths to keep: all of the last KEEP_ALL_DAYS,
    the last one of each day up to KEEP_DAILY_DAYS, the last one of each month after that."""
    keep, days, months = set(), set(), set()
    for stamp, path in snapshots:
        age = now - stamp
        if age <= datetime.timedelta(days=KEEP_ALL_DAYS):
            keep.add(path)                  # (also a stamp from the future: a clock was off)
        elif age <= datetime.timedelta(days=KEEP_DAILY_DAYS):
            if stamp.date() not in days:
                days.add(stamp.date())
                keep.add(path)
        elif (stamp.year, stamp.month) not in months:
            months.add((stamp.year, stamp.month))
            keep.add(path)
    return keep


def prune(library_path, now=None):
    snapshots = list_backups(library_path)
    keep = kept(snapshots, now or datetime.datetime.now())
    for _stamp, path in snapshots:
        if path in keep:
            continue
        try:
            os.remove(path)
        except OSError:
            pass


def describe(zip_path, library_path):
    """Entry counts of a snapshot: {"wrangles": n, "presets": n, "notes": n}."""
    with zipfile.ZipFile(zip_path) as archive:
        data = json.loads(
            archive.read(os.path.basename(library_path)).decode("utf-8"))
    return {key: len(data.get(key, []))
            for key in ("wrangles", "presets", "notes")}


def restore(library_path, zip_path):
    """Put a snapshot back in place of the library and its presets/.

    The current library is snapshotted first (forced), so a restore can be
    undone by restoring that snapshot.
    """
    library_name = os.path.basename(library_path)
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        if library_name not in names:
            raise ValueError("%s has no %s" % (zip_path, library_name))
        for name in names:
            folder, _sep, leaf = name.rpartition("/")
            if name != library_name and (folder != PRESETS or not leaf or
                                         leaf.endswith((" ", ".")) or PureWindowsPath(leaf).is_reserved()
                                         or re.search(r'[\\<>:"|?*\x00-\x1f]', leaf)):
                raise ValueError("unexpected file in the backup: %s" % name)

        # Check the data before touching the current library or its presets.
        if len({unicodedata.normalize("NFC", n).casefold() for n in names}) != len(names):
            raise ValueError("Duplicate files in the backup")
        data = json.loads(archive.read(library_name).decode("utf-8"))
        if not isinstance(data, dict) or not any(k in data for k in ("wrangles", "notes", "presets")):
            raise ValueError("The backup does not contain a library")
        if any(not isinstance(data.get(k, []), list) for k in ("wrangles", "notes", "presets")):
            raise ValueError("Invalid lists in the backup")
        snapshot(library_path, force=True)

        library_dir = os.path.dirname(library_path)
        # unpack next to the library (same volume), then swap folders by rename
        work = tempfile.mkdtemp(prefix=".restore_", dir=library_dir)
        try:
            archive.extractall(work)
            new_presets = os.path.join(work, PRESETS)
            os.makedirs(new_presets, exist_ok=True)
            presets = os.path.join(library_dir, PRESETS)
            previous = os.path.join(work, "presets_before")
            had_presets = os.path.isdir(presets)
            if had_presets:
                os.rename(presets, previous)
            installed = False
            try:
                os.rename(new_presets, presets)
                installed = True
                os.replace(os.path.join(work, library_name), library_path)
            except OSError as error:
                # A locked library must not leave the old JSON paired with new presets.
                try:
                    if installed:
                        os.rename(presets, new_presets)
                    if had_presets:
                        os.rename(previous, presets)
                except OSError as rollback_error:
                    recovery = work
                    work = None
                    raise OSError("Restore failed (%s). Recovery files kept in %s" %
                                  (error, recovery)) from rollback_error
                raise
        finally:
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)
