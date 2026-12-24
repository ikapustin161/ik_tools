"""Keep generated Tab tools in the user profile. Sync at startup and after library changes."""
import os
from xml.etree import ElementTree

import hou

from . import nodes, store

PREFIX = "ik_snippets_"
SHELF_PATH = os.path.join(hou.homeHoudiniDirectory(), "toolbar", "ik_snippets_tab.shelf")
SCRIPT = ("import ik_snippets.tabmenu\n"
          "ik_snippets.tabmenu.run(kwargs, %r, %r)\n")

# Network types as a shelf file writes them (<contextNetType>), by node type category name
NET_TYPES = {"Object": "OBJ", "Driver": "ROP", "Sop": "SOP", "Dop": "DOP", "Vop": "VOP",
             "Cop2": "COP2", "Cop": "COP", "Chop": "CHOP", "Lop": "LOP", "Top": "TOP",
             "Shop": "SHOP", "VopNet": "VOPNET", "ChopNet": "CHOPNET", "CopNet": "COPNET",
             "Cop2Net": "COP2NET", "TopNet": "TOPNET"}

_synced = [None]            # signature of the last sync: nothing to do while it is the same
# tool name -> (label, script, icon, net type, submenu) as the tools stand in this session:
# read once from the shelf file, then kept by sync(), so only changed tools are touched
_state = {}
_icons = {}                 # node type name -> its icon, looked up once


def tool_name(kind, entry_id):
    return PREFIX + kind[0] + "_" + entry_id.replace("-", "_")


def _submenu(kind, entry, single_category):
    base = "Snippets/" + ("Wrangles" if kind == "wrangles" else "Presets")
    return base if single_category else base + "/" + entry["category"]


def _net_type(category):
    return NET_TYPES.get(category.name(), category.name().upper())


def _icon(category, node_type):
    key = (category.name(), node_type)
    if key not in _icons:
        type_info = hou.nodeType(category, node_type)
        _icons[key] = type_info.icon() if type_info is not None else "SOP_attribwrangle"
    return _icons[key]


def wanted_tools(data):
    """{tool name: (label, script, icon, net type, Tab submenu)}."""
    tools = {}
    for kind in ("wrangles", "presets"):
        single = len(set(e["category"] for e in data[kind])) <= 1
        for entry in data[kind]:
            if kind == "wrangles":
                node_type, _parms = nodes.wrangle_type(entry)
                category = (hou.dopNodeTypeCategory() if node_type == "popwrangle"
                            else hou.sopNodeTypeCategory())
                icon = _icon(category, node_type)
            else:
                category = hou.nodeTypeCategories().get(entry.get("context"))
                if category is None:
                    continue                # a preset of a context this Houdini does not have
                icon = "SnippetsLibrary.svg"
            tools[tool_name(kind, entry["id"])] = (
                entry["name"], SCRIPT % (kind, entry["id"]), icon, _net_type(category),
                _submenu(kind, entry, single))
    return tools


def _read_shelf_file():
    """Our tools as the shelf file has them (what Houdini loaded at start), read as XML:
    much faster than asking every tool through hou."""
    try:
        root = ElementTree.parse(SHELF_PATH).getroot()
    except (OSError, ElementTree.ParseError):
        return {}
    state = {}
    for tool in root.iter("tool"):
        name = tool.get("name", "")
        if not name.startswith(PREFIX) or hou.shelves.tool(name) is None:
            continue                        # (in the file but not loaded: made again)
        context = tool.find("toolMenuContext")
        state[name] = tuple(_houdini_text(value) for value in (
            tool.get("label", ""), tool.findtext("script") or "", tool.get("icon", ""),
            (context.findtext("contextNetType") or "") if context is not None else "",
            tool.findtext("toolSubmenu") or ""))
    return state


def _houdini_text(value):
    """Houdini 21.0 writes non-ASCII text into shelf files encoded twice (UTF-8 bytes taken
    for Latin-1 and encoded again) and reads it back the same way, so "Шум" comes back right in
    Houdini but as "Ð¨Ñ..." to a plain XML reader. Undo that here."""
    try:
        return value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value


def sync(data=None, force=False):
    """Make the Tab menu tools match the library (data, or read from disk). Only in Houdini
    with a UI unless force; a library that can't be read leaves the tools as they are.
    Only the tools that changed are touched, and the shelf file is written once at the end."""
    if not force and not hou.isUIAvailable():
        return
    if data is None:
        try:
            data = store.load_library(store.load_settings()["library_path"])
        except store.LibraryError:
            return
    wanted = wanted_tools(data)
    signature = repr(sorted(wanted.items()))
    if signature == _synced[0]:
        return
    if not _state:
        _state.update(_read_shelf_file())
    removed = [name for name in _state if name not in wanted]
    changed = [name for name in wanted if _state.get(name) != wanted[name]]
    if removed or changed:
        categories = dict((_net_type(c), c) for c in hou.nodeTypeCategories().values())
        hou.shelves.beginChangeBlock()
        try:
            for name in removed:
                tool = hou.shelves.tool(name)
                if tool is not None:
                    tool.destroy()
                del _state[name]
            for name in changed:
                label, script, icon, net_type, submenu = wanted[name]
                category = categories[net_type]
                tool = hou.shelves.tool(name)
                if tool is None:
                    os.makedirs(os.path.dirname(SHELF_PATH), exist_ok=True)
                    hou.shelves.newTool(file_path=SHELF_PATH, name=name, label=label,
                                        script=script, icon=icon, network_categories=[category],
                                        locations=(submenu,))
                else:
                    tool.setLabel(label)
                    tool.setScript(script)
                    tool.setIcon(icon)
                    tool.setToolMenuCategories(hou.paneTabType.NetworkEditor, [category])
                    tool.setToolLocations((submenu,))
                _state[name] = wanted[name]
        finally:
            hou.shelves.endChangeBlock()     # (the file is written here, once)
    _synced[0] = signature


def _message(text, error=True):
    if hou.isUIAvailable():
        if error:
            hou.ui.displayMessage(text, title="Snippets Library",
                                  severity=hou.severityType.Warning)
        else:
            hou.ui.setStatusMessage("Snippets Library: " + text)
    else:
        print("Snippets Library: " + text)


def _tab_position(kwargs, pane):
    """Where the Tab menu was opened, in network units."""
    if "nodepositionx" in kwargs and "nodepositiony" in kwargs:
        try:
            return hou.Vector2(float(kwargs["nodepositionx"]), float(kwargs["nodepositiony"]))
        except (TypeError, ValueError):
            pass
    try:
        return pane.cursorPosition()
    except (hou.Error, AttributeError):
        return None


def _create_wrangle(kwargs, entry):
    """The node, made the way Houdini's own Tab tools make it (placed where the menu was
    opened, wired to the selected node)."""
    node_type, _parms = nodes.wrangle_type(entry)
    name = nodes.sanitize_node_name(entry["name"]) or None
    if node_type == "popwrangle":
        import toolutils
        return toolutils.genericTool(kwargs, node_type, name, hou.dopNodeTypeCategory())
    import soptoolutils
    return soptoolutils.genericTool(kwargs, node_type, nodename=name, force_filter=True)


def run(kwargs, kind, entry_id):
    """A Tab menu tool of a snippet was chosen."""
    settings = store.load_settings()
    library_path = settings["library_path"]
    try:
        data = store.load_library(library_path)
    except store.LibraryError as exc:
        _message("The library file can't be read:\n%s\n%s" % (library_path, exc))
        return
    entry = next((e for e in data[kind] if e["id"] == entry_id), None)
    if entry is None:
        _message("This snippet is no longer in the library (look in Recently Deleted).")
        sync(data)
        return
    with hou.undos.group("Snippets Library: %s" % entry["name"]):
        if kind == "wrangles":
            try:
                node = _create_wrangle(kwargs, entry)
                if node is None:
                    return
                nodes.fill_wrangle(node, entry)
            except hou.PermissionError:
                _message("This network is a locked asset: nothing can be created inside it.")
                return
            except hou.Error as exc:
                _message("Cannot create '%s' here:\n%s" % (entry["name"], exc))
                return
        else:
            pane = kwargs.get("pane")
            if pane is None or not hasattr(pane, "pwd"):
                pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
            try:
                new_nodes = nodes.paste_preset(entry, store.preset_file(library_path, entry),
                                               pane.pwd(), _tab_position(kwargs, pane))
            except nodes.SnippetError as exc:
                _message(str(exc))
                return
            for index, node in enumerate(new_nodes):
                node.setSelected(True, clear_all_selected=(index == 0))
    store.mark_used(kind, [entry_id])
    _refresh_panels()


def _refresh_panels():
    """Open Snippets Library panels show the new Recent."""
    if not hou.isUIAvailable():
        return
    try:
        from . import panel
        for widget in panel.open_panels():
            widget.recent_changed()
    except Exception:
        pass
