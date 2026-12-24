"""IK Localizer: check and collect the files and node paths of a Houdini scene."""
__version__ = "0.1.2"


def show():
    """Shelf entry point: open the IK Localizer window."""
    from . import ui
    return ui.show()


def reload():
    """Reload the modules (development): close the window first."""
    import importlib
    from . import core, scan, actions, style, ui
    if ui._window is not None:
        try:
            ui._window.close()
        except RuntimeError:
            pass
    for mod in (core, scan, actions, style, ui):
        importlib.reload(mod)
    return ui.show()
