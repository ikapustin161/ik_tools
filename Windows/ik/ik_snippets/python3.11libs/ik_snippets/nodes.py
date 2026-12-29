"""Nodes from library entries and entries from nodes: wrangles, presets, node links.

No Qt: the panel, the Tab menu tools and the node menu all use it. A problem the user
should read comes back as SnippetError with the message.
"""

import os
import re

import hou

from .store import WRANGLE_TYPES, context_label

# user data on a wrangle made from the library: the id of its entry
LINK_KEY = "ik_snippets_id"


class SnippetError(Exception):
    """Something the user is told about (a locked asset, a missing preset file...)."""


def sanitize_node_name(name):
    clean = re.sub(r"[^0-9A-Za-z_]+", "_", name).strip("_")
    if clean and clean[0].isdigit():
        clean = "_" + clean
    return clean


# ---------------------------------------------------------------------------
# wrangles
# ---------------------------------------------------------------------------

def wrangle_type(entry):
    """(node type name, parameters that make the type) of a wrangle entry."""
    label = entry.get("type", "Point")
    for lbl, ntype, parms in WRANGLE_TYPES:
        if lbl == label:
            return ntype, parms
    return "attribwrangle", {"class": "point"}


def is_wrangle(node):
    return node is not None and node.parm("snippet") is not None


def capture_channels(node):
    """Values of a wrangle's spare parameters (the ones its ch() calls made), by parameter
    name: a list per tuple (a number, a string, or {"expression", "language"} per component),
    or {"ramp": ...}. Animation is kept as the value at the current frame."""
    channels = {}
    for parm_tuple in node.parmTuples():
        if (not len(parm_tuple) or not parm_tuple[0].isSpare() or
                parm_tuple.isMultiParmInstance()):
            continue                        # (the points of a ramp come with the ramp)
        kind = parm_tuple.parmTemplate().type()
        if kind == hou.parmTemplateType.Ramp:
            ramp = parm_tuple[0].evalAsRamp()
            channels[parm_tuple.name()] = {"ramp": {
                "basis": [basis.name() for basis in ramp.basis()],
                "keys": list(ramp.keys()),
                "values": [list(v) if isinstance(v, tuple) else v for v in ramp.values()]}}
        elif kind in (hou.parmTemplateType.Float, hou.parmTemplateType.Int,
                      hou.parmTemplateType.Toggle, hou.parmTemplateType.String,
                      hou.parmTemplateType.Menu):
            values = []
            for parm in parm_tuple:
                if len(parm.keyframes()) == 1:
                    try:
                        values.append({"expression": parm.expression(),
                                       "language": parm.expressionLanguage().name()})
                        continue
                    except hou.OperationFailed:
                        pass
                if kind == hou.parmTemplateType.String:
                    values.append(parm.unexpandedString())
                else:
                    values.append(parm.eval())
            channels[parm_tuple.name()] = values
    return channels


def _set_local(parm, value):
    """Reverting a library item must not write through to external controls."""
    if parm.getReferencedParm() != parm:
        parm.deleteAllKeyframes()
    parm.set(value, follow_parm_reference=False)


def apply_channels(node, channels):
    """Put stored channel values on the wrangle's parameters of the same names. A value that
    no longer fits (the code changed) is skipped: the default stays."""
    for name, stored in channels.items():
        parm_tuple = node.parmTuple(name)
        if parm_tuple is None:
            continue
        try:
            if isinstance(stored, dict) and "ramp" in stored:
                ramp = stored["ramp"]
                values = [tuple(v) if isinstance(v, list) else v for v in ramp["values"]]
                _set_local(parm_tuple[0], hou.Ramp(
                    [getattr(hou.rampBasis, b) for b in ramp["basis"]], ramp["keys"], values))
            elif isinstance(stored, list):
                for parm, value in zip(parm_tuple, stored):
                    if isinstance(value, dict):
                        parm.setExpression(value["expression"], getattr(
                            hou.exprLanguage, value.get("language", "Hscript")))
                    else:
                        _set_local(parm, value)
        except (hou.Error, TypeError, ValueError, AttributeError, KeyError):
            continue


def describe_channels(channels):
    """One line for the editor: amount 0.5 · tint (1, 0.5, 0) · falloff ramp."""
    parts = []
    for name, stored in channels.items():
        if isinstance(stored, dict):
            parts.append("%s ramp" % name)
            continue
        shown = [("=" + v.get("expression", "")) if isinstance(v, dict) else
                 ("%g" % v if isinstance(v, float) else str(v)) for v in stored]
        parts.append("%s %s" % (name, shown[0] if len(shown) == 1 else
                                "(%s)" % ", ".join(shown)))
    return " · ".join(parts)


def wrangle_entry(node):
    """Name, type label, VEX code and channel values of a wrangle node, as the library keeps
    them."""
    type_name = node.type().name()
    label = None
    if type_name == "attribwrangle":
        class_parm = node.parm("class")
        class_value = class_parm.evalAsString() if class_parm else "point"
        mapping = {"point": "Point", "primitive": "Primitive",
                   "vertex": "Vertex", "detail": "Detail"}
        label = mapping.get(class_value, "Point")
    else:
        for lbl, ntype, _parms in WRANGLE_TYPES:
            if ntype == type_name:
                label = lbl
                break
    return {
        "name": node.name().replace("_", " "),
        "type": label or "Point",
        "code": node.parm("snippet").unexpandedString(),
        "channels": capture_channels(node),
    }


def fill_wrangle(node, entry):
    """Give a wrangle node the entry's class, code, spare parameters for its ch() calls with
    the stored values, and the link to the entry. Also used to revert a node to the library."""
    _node_type, type_parms = wrangle_type(entry)
    for parm_name, value in type_parms.items():
        parm = node.parm(parm_name)
        if parm is not None:
            _set_local(parm, value)
    snippet_parm = node.parm("snippet")
    if snippet_parm is not None:
        _set_local(snippet_parm, entry.get("code", ""))
        # same as the "create spare parameters from ch() calls" button next to the VEXpression
        # field (it adds the missing ones and leaves the others)
        try:
            import vexpressionmenu
            vexpressionmenu.createSpareParmsFromChCalls(node, "snippet")
        except Exception:
            pass
    apply_channels(node, entry.get("channels") or {})
    link(node, entry)


def create_wrangle(entry, parent):
    """A new wrangle node of the entry inside parent. Raises SnippetError."""
    node_type, _type_parms = wrangle_type(entry)
    node_name = sanitize_node_name(entry.get("name", "")) or None
    try:
        if node_name:
            node = parent.createNode(node_type, node_name)
        else:
            node = parent.createNode(node_type)
    except hou.PermissionError:
        raise SnippetError("%s is a locked asset: nothing can be created inside it."
                           % parent.path())
    except hou.OperationFailed:
        raise SnippetError("Cannot create a '%s' node inside %s.\n"
                           "Navigate to a suitable network first." % (node_type, parent.path()))
    fill_wrangle(node, entry)
    return node


def link(node, entry):
    try:
        node.setUserData(LINK_KEY, entry["id"])
    except (hou.Error, KeyError):
        pass                    # a locked node, or an entry not in the library yet


def linked_id(node):
    try:
        return node.userData(LINK_KEY) or None
    except (hou.Error, AttributeError):
        return None


# ---------------------------------------------------------------------------
# presets
# ---------------------------------------------------------------------------

def paste_preset(entry, path, parent, center):
    """Paste a preset's tree (its file at path) into parent, centered on center (a network
    position, or None to leave it where it was saved). Returns the new nodes. Raises
    SnippetError."""
    preset_ctx = entry.get("context", "")
    current_ctx = parent.childTypeCategory().name()
    if preset_ctx and preset_ctx != current_ctx:
        raise SnippetError("Preset '%s' was saved in a %s network,\nbut %s is a %s network." % (
            entry.get("name", ""), context_label(preset_ctx),
            parent.path(), context_label(current_ctx)))
    if path is None or not os.path.isfile(path):
        raise SnippetError("Preset file is missing:\n%s" % (path or entry.get("file")))
    before = set(parent.allItems())
    try:
        parent.loadItemsFromFile(path)
    except hou.LoadWarning:
        pass
    except hou.PermissionError:
        raise SnippetError("%s is a locked asset: nothing can be pasted inside it."
                           % parent.path())
    except hou.OperationFailed as exc:
        raise SnippetError("Failed to paste the preset:\n%s" % exc)
    new_items = [item for item in parent.allItems() if item not in before]
    new_nodes = [item for item in new_items if isinstance(item, hou.Node)]
    if new_nodes and center is not None:
        avg = hou.Vector2(0, 0)
        for node in new_nodes:
            avg += node.position()
        avg /= len(new_nodes)
        delta = center - avg
        for item in new_items:
            try:
                item.move(delta)
            except (AttributeError, hou.Error):
                pass
    return new_nodes


def append_below(target, node):
    """Wire node under target as a branch of its own (as ik_materials does). At the end of the
    displayed chain it takes over the flags."""
    end_of_chain = not target.outputs()
    node.setInput(0, target)
    # one step down; if a node sits there already (an earlier branch), to the right of it
    position = target.position()
    x, y = position[0], position[1] - 1.0
    taken = [(p[0], p[1]) for p in (n.position() for n in node.parent().children()
                                    if n != node)]
    while any(abs(px - x) < 1.6 and abs(py - y) < 0.45 for px, py in taken):
        x += 2.25
    node.setPosition(hou.Vector2(x, y))
    try:
        if end_of_chain and target.isDisplayFlagSet():
            render = target.isRenderFlagSet()
            node.setDisplayFlag(True)
            if render:
                node.setRenderFlag(True)
    except (AttributeError, hou.Error):
        pass                # a network without display flags (DOP, VOP...)
