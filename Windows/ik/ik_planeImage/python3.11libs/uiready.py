"""Handle Explorer drops on detached network editors on Windows.

The main window already delegates drops to scripts/externaldragdrop.py.
Some floating windows receive Qt drop events without that delegation.
"""
import os
import sys
import traceback

import hou


def install():
    if sys.platform != "win32" or not hou.isUIAvailable():
        return

    from PySide6 import QtCore, QtWidgets
    from ik_planeImage import drop

    app = QtWidgets.QApplication.instance()
    if app is None or getattr(app, "_ik_plane_image_filter", None) is not None:
        return

    class FloatingImageDrop(QtCore.QObject):
        def eventFilter(self, receiver, event):
            if event.type() != QtCore.QEvent.Type.Drop:
                return False
            if not isinstance(receiver, QtWidgets.QWidget):
                return False
            try:
                if event.source() is not None or not event.mimeData().hasUrls():
                    return False
                if not (event.possibleActions() & QtCore.Qt.DropAction.CopyAction):
                    return False
                window = receiver.window()
                if window == hou.qt.mainWindow():
                    return False
                editor = drop.network_editor_under_cursor()
                if editor is None or editor.qtParentWindow().window() != window:
                    return False
                if not drop.plane.can_hold(editor.pwd()):
                    return False
                hook = os.path.normcase(os.path.realpath(hou.findFile(drop.HOOK)))
                if hook != drop.OWN_HOOK:
                    return False
                urls = event.mimeData().urls()
                if not urls or not all(url.isLocalFile() for url in urls):
                    return False
                paths = [url.toLocalFile() for url in urls]
                if not any(drop.plane.is_image(p) for p in paths):
                    return False
                if not drop.handle(paths, editor):
                    return False
                event.setDropAction(QtCore.Qt.DropAction.CopyAction)
                event.accept()
                return True
            except Exception:
                traceback.print_exc()
                return False

    app._ik_plane_image_filter = FloatingImageDrop(app)
    app.installEventFilter(app._ik_plane_image_filter)


install()
