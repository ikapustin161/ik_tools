"""The drop hook. When files from another application (Finder, Explorer) are dropped on the
Houdini window, Houdini calls dropAccept(file_list) of the first scripts/externaldragdrop.py on
HOUDINI_PATH, and only that one. So this hook takes the images dropped on a Network Editor at
object or SOP level and passes everything else on to the next externaldragdrop.py on the path
(OD Tools, if installed) or, when there is none, back to Houdini (return False)."""
import importlib.util
import os
import re
import traceback
import urllib.parse

import hou

from . import plane

HOOK = "scripts/externaldragdrop.py"
# This tool's own hook: <tool>/scripts, next to <tool>/python3.11libs/ik_planeImage
OWN_HOOK = os.path.normcase(os.path.realpath(os.path.join(
    os.path.dirname(__file__), os.pardir, os.pardir, "scripts", "externaldragdrop.py")))


def local_path(item):
    """A dropped item as a file path."""
    if not item.lower().startswith("file://"):
        return item
    try:
        uri = urllib.parse.urlsplit(item)
    except ValueError:
        return item
    path = urllib.parse.unquote(uri.path)
    if uri.netloc and uri.netloc.lower() != "localhost":
        # A server name must never disappear into a local absolute path.
        if os.name == "nt":
            return "//" + uri.netloc + path
        return item
    # Strip the leading slash before a Windows drive letter
    if re.match(r"^/[A-Za-z]:", path):
        path = path[1:]
    return path


def network_editor_under_cursor():
    try:
        tab = hou.ui.paneTabUnderCursor()
    except hou.Error:
        return None
    if tab is not None and tab.type() == hou.paneTabType.NetworkEditor:
        return tab
    return None


def next_hook():
    """The externaldragdrop module that would answer if this tool were not installed, or None."""
    try:
        found = hou.findFiles(HOOK)
    except hou.Error:
        return None
    paths = [os.path.normcase(os.path.realpath(path)) for path in found]
    if OWN_HOOK in paths:
        paths = paths[paths.index(OWN_HOOK) + 1:]
    paths = [path for path in paths if path != OWN_HOOK]
    if not paths:
        return None
    spec = importlib.util.spec_from_file_location("ik_planeImage_next_hook", paths[0])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pass_on(items):
    """Hands the items to the next hook; False (Houdini's own handling) when there is none."""
    if not items:
        return False
    hook = next_hook()
    if hook is None or not hasattr(hook, "dropAccept"):
        return False
    return bool(hook.dropAccept(list(items)))


def status(text, severity=hou.severityType.Message):
    if hou.isUIAvailable():
        hou.ui.setStatusMessage(text, severity)
    else:
        print(text)


def summary(report):
    """One status-bar line: 'Plane Image: 2 planes   copied to $HIP/tex: 1   already there: 1'."""
    count = len(report["nodes"])
    parts = ["Plane Image: %d plane%s" % (count, "" if count == 1 else "s")]
    if report["copied"]:
        parts.append("copied to $HIP/%s: %d" % (plane.TEX_FOLDER, len(report["copied"])))
    if report["found"]:
        parts.append("already there: %d" % len(report["found"]))
    if report["unsaved"]:
        parts.append("scene not saved, original paths: %d" % len(report["unsaved"]))
    for path, reason in report["failed"]:
        parts.append("%s: %s" % (os.path.basename(path), reason))
    return "   ".join(parts)


def handle(file_list, pane):
    """file_list as Houdini gives it; pane is the Network Editor under the cursor, or None."""
    items = list(file_list or [])
    network = pane.pwd() if pane is not None else None
    if network is None or not plane.can_hold(network):
        return pass_on(items)
    images = [item for item in items if plane.is_image(local_path(item))]
    if not images:
        return pass_on(items)
    rest = [item for item in items if item not in images]
    if not network.isEditable():
        status("Plane Image: %s is locked" % network.path(), hou.severityType.Warning)
        pass_on(rest)
        return True

    try:
        with hou.undos.group("Plane Image"):
            report = plane.create_planes(
                [local_path(item) for item in images], network, pane.cursorPosition())
    except Exception:
        traceback.print_exc()
        status("Plane Image failed, see the console", hou.severityType.Error)
    else:
        trouble = report["failed"] or report["unsaved"]
        status(summary(report),
               hou.severityType.Warning if trouble else hou.severityType.Message)
    pass_on(rest)
    return True


def dropAccept(file_list):
    return handle(file_list, network_editor_under_cursor())
