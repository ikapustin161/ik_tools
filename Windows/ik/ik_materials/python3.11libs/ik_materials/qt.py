"""Qt binding shim: Houdini 21 ships PySide6 (Qt 6.5); PySide2 kept as a fallback."""
try:
    from PySide6 import QtCore, QtGui, QtWidgets  # noqa: F401
    from PySide6.QtCore import Qt  # noqa: F401
except ImportError:  # pragma: no cover
    from PySide2 import QtCore, QtGui, QtWidgets  # noqa: F401
    from PySide2.QtCore import Qt  # noqa: F401

Signal = QtCore.Signal
