"""An image file becomes a grid with the image's aspect ratio, UVs across it and a UV Quickshade
that shows the image. The image is copied into $HIP/tex once; the plane reads it from there by a
$HIP path. No UI here: drop.py calls it, and the tests run it in hython."""
import os
import re
import shutil

import hou

# Extensions taken as images. Everything else goes on to the next drop handler.
IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".exr", ".hdr", ".tga", ".psd", ".tx", ".rat",
    ".pic", ".bmp", ".gif", ".heic", ".heif", ".jp2", ".webp", ".avif", ".dpx", ".cin", ".sgi",
    ".rgb",
}

# The longer side of the plane, in scene units; the other side follows the image's aspect.
PLANE_SIZE = 2.0
# Space between planes when several images are dropped at once (they stand in a row along +X).
ROW_GAP = 0.2
# Where images are copied, relative to $HIP.
TEX_FOLDER = "tex"
# Network editor spacing between the nodes of one chain, and between chains or objects.
NODE_STEP = 1.0
COLUMN_STEP = 3.0

# Node names are ASCII: Cyrillic file names are spelled out in Latin letters.
_TRANSLIT = dict(zip(
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r",
     "s", "t", "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def is_image(path):
    return os.path.isfile(path) and os.path.splitext(path)[1].lower() in IMAGE_EXTENSIONS


def can_hold(network):
    """True when planes can be made in this network: object level or inside a SOP network."""
    category = network.childTypeCategory()
    return category in (hou.objNodeTypeCategory(), hou.sopNodeTypeCategory())


def node_name(path):
    """A node name from the file name: 'Forest Photo 01.jpg' -> 'forest_photo_01'."""
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    stem = "".join(_TRANSLIT.get(char, char) for char in stem)
    name = re.sub(r"[^a-z0-9_]+", "_", stem).strip("_")
    if not name:
        return "image"
    if name[0].isdigit():
        return "img_" + name
    return name


def plane_size(width, height):
    """(size x, size y): the longer side is PLANE_SIZE, the other keeps the image's aspect."""
    if width >= height:
        return PLANE_SIZE, PLANE_SIZE * height / width
    return PLANE_SIZE * width / height, PLANE_SIZE


def scene_saved():
    return not hou.hipFile.isNewFile()


def localize(source):
    """Puts the image into $HIP/tex and returns (path for the plane, what happened):
        ("$HIP/tex/<file>", "copied")   copied there now
        ("$HIP/tex/<file>", "found")    a file of that name is already there: left as it is
        (source, "unsaved")             the scene was never saved, so $HIP is no project folder:
                                        nothing is copied, the plane reads the original file"""
    if not scene_saved():
        return source, "unsaved"
    file_name = os.path.basename(source)
    folder = os.path.join(hou.getenv("HIP"), TEX_FOLDER)
    target = os.path.join(folder, file_name)
    hip_path = "$HIP/%s/%s" % (TEX_FOLDER, file_name)
    if os.path.lexists(target):
        if not os.path.isfile(target):
            raise OSError("the texture destination is not a file")
        return hip_path, "found"
    os.makedirs(folder, exist_ok=True)
    shutil.copy2(source, target)
    return hip_path, "copied"


def _place(node, position):
    """Puts the node's center on position (setPosition takes the lower-left corner)."""
    node.setPosition(position - node.size() * 0.5)


def build_chain(network, prefix, size, texture, position):
    """grid -> Reverse -> UV Texture -> UV Quickshade in a SOP network, top node at position.
    Returns (grid, uv, quickshade)."""
    grid = network.createNode("grid", prefix + "plane")
    grid.parm("orient").set("xy")
    grid.parm("sizex").set(size[0])
    grid.parm("sizey").set(size[1])
    # One quad: an image card needs no inner points
    grid.parm("rows").set(2)
    grid.parm("cols").set(2)

    # A grid in XY faces -Z; turned around, its front side looks at the Front view
    reverse = network.createNode("reverse", prefix + "reverse")
    reverse.setInput(0, grid)

    uv = network.createNode("texture", prefix + "uv")
    uv.setInput(0, reverse)
    # Orthographic along Z fits UVs 0..1 to the plane's bounding box
    uv.parm("type").set("texture")
    uv.parm("axis").set("z")

    shade = network.createNode("uvquickshade", prefix + "texture")
    shade.setInput(0, uv)
    shade.parm("texture").set(texture)

    for index, node in enumerate((grid, reverse, uv, shade)):
        _place(node, position - hou.Vector2(0, index * NODE_STEP))
    return grid, uv, shade


def create_planes(paths, network, position):
    """Makes a plane for each image path in network (object level or a SOP network), the first
    one centered on position (network coordinates). Returns a report:
        {"nodes": [the node made per image], "copied": [...], "found": [...], "unsaved": [...],
         "failed": [(path, reason)]}
    The caller wraps it in one undo group."""
    report = {"nodes": [], "copied": [], "found": [], "unsaved": [], "failed": []}
    at_object_level = network.childTypeCategory() == hou.objNodeTypeCategory()
    had_display = at_object_level or network.displayNode() is not None
    right_edge = None   # of the last plane in the row, in scene units; the first is centered at 0
    for path in paths:
        try:
            width, height = hou.imageResolution(path)
        except hou.Error:
            report["failed"].append((path, "Houdini cannot read this image"))
            continue
        if width <= 0 or height <= 0:
            report["failed"].append((path, "the image has no size"))
            continue
        try:
            texture, state = localize(path)
        except OSError as error:
            report["failed"].append((path, "copy to $HIP/%s failed: %s" % (TEX_FOLDER, error)))
            continue
        if state == "found":
            # Use the dimensions of the texture the shader will actually read.
            existing = os.path.join(hou.getenv("HIP"), TEX_FOLDER, os.path.basename(path))
            try:
                width, height = hou.imageResolution(existing)
            except hou.Error:
                report["failed"].append((path, "cannot read existing texture: " + existing))
                continue
            if width <= 0 or height <= 0:
                report["failed"].append((path, "existing texture has no size: " + existing))
                continue
        report[state].append(path)

        size = plane_size(width, height)
        center_x = 0.0 if right_edge is None else right_edge + ROW_GAP + size[0] * 0.5
        right_edge = center_x + size[0] * 0.5
        spot = position + hou.Vector2(len(report["nodes"]) * COLUMN_STEP, 0)
        name = node_name(path)
        if at_object_level:
            geo = network.createNode("geo", name)
            _place(geo, spot)
            geo.parm("tx").set(center_x)
            shade = build_chain(geo, "", size, texture, hou.Vector2(0, 0))[2]
            shade.setDisplayFlag(True)
            shade.setRenderFlag(True)
            report["nodes"].append(geo)
        else:
            grid, uv, shade = build_chain(network, name + "_", size, texture, spot)
            grid.parm("tx").set(center_x)
            report["nodes"].append(shade)

    # In an empty SOP network the first plane takes the display flag; otherwise the flags stay
    if not had_display and report["nodes"]:
        report["nodes"][0].setDisplayFlag(True)
        report["nodes"][0].setRenderFlag(True)
    for index, node in enumerate(report["nodes"]):
        node.setSelected(True, clear_all_selected=index == 0)
    return report
