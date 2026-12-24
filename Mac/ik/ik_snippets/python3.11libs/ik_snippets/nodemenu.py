"""Right-click on a wrangle made from the library > Snippets Library (OPmenu.xml).

  Update Library Entry from Node   the entry gets the node's code, type and channel values
                                   (its name and category stay); a backup is made first
  Revert to Library Version        the node gets the entry's code, class and channel values
                                   back (one Undo step)

The node knows its entry by user data (nodes.LINK_KEY), set when it was made from the
library: double-click, drag or Tab menu. No Qt here.
"""

import hou

from . import backups, nodes, store, tabmenu


def _node(kwargs):
    node = kwargs.get("node")
    return node if nodes.is_wrangle(node) else None


def show(kwargs):
    """The submenu is there only on a wrangle linked to the library."""
    node = _node(kwargs)
    return node is not None and nodes.linked_id(node) is not None


def _status(text):
    if hou.isUIAvailable():
        hou.ui.setStatusMessage("Snippets Library: " + text)


def _problem(text):
    if hou.isUIAvailable():
        hou.ui.displayMessage(text, title="Snippets Library", severity=hou.severityType.Warning)
    raise nodes.SnippetError(text)


def _linked_entry(node):
    """(library path, library, entry) of a linked node. Raises SnippetError."""
    library_path = store.load_settings()["library_path"]
    try:
        data = store.load_library(library_path)
    except store.LibraryError as exc:
        _problem("The library file can't be read:\n%s\n%s" % (library_path, exc))
    entry_id = nodes.linked_id(node)
    entry = next((e for e in data["wrangles"] if e["id"] == entry_id), None)
    if entry is None:
        in_trash = any(t["entry"]["id"] == entry_id for t in store.trash_items(data, "wrangles"))
        _problem("The library entry of %s is %s." % (
            node.name(), "in Recently Deleted: restore it first" if in_trash else
            "no longer in the library"))
    return library_path, data, entry


def update_entry(kwargs):
    node = _node(kwargs)
    if node is None:
        return None
    try:
        library_path, data, entry = _linked_entry(node)
    except nodes.SnippetError:
        return None
    captured = nodes.wrangle_entry(node)
    try:
        backups.snapshot(library_path, force=True)      # the old version stays in Backups
    except OSError:
        pass
    for key in ("code", "type", "channels"):
        entry[key] = captured[key]
    try:
        store.save_library(library_path, data)          # open panels follow the file
    except OSError as exc:
        try:
            _problem("The library could not be saved:\n%s" % exc)
        except nodes.SnippetError:
            return None
    tabmenu.sync(data)
    _status("'%s' in the library now has the code of %s." % (entry["name"], node.path()))
    return entry


def revert(kwargs):
    node = _node(kwargs)
    if node is None:
        return None
    try:
        _library_path, _data, entry = _linked_entry(node)
    except nodes.SnippetError:
        return None
    try:
        with hou.undos.group("Snippets Library: Revert to Library Version"):
            nodes.fill_wrangle(node, entry)
    except hou.Error as exc:
        try:
            _problem("%s can't be changed:\n%s" % (node.path(), exc))
        except nodes.SnippetError:
            return None
    _status("%s has the library version of '%s' again." % (node.path(), entry["name"]))
    return entry
