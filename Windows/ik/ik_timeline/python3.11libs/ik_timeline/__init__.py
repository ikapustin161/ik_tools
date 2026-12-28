"""IK Timeline - a Cinema 4D-style Dope Sheet / F-Curve editor for Houdini."""
__version__ = "0.3.12"


def reload_all():
    """Reload every ik_timeline module (development helper)."""
    import importlib
    import sys
    names = sorted((n for n in sys.modules if n == __name__ or n.startswith(__name__ + ".")),
                   key=lambda n: n.count("."), reverse=True)
    for n in names:
        importlib.reload(sys.modules[n])
