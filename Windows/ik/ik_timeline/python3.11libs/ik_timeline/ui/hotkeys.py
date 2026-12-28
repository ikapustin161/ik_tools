"""Panel hotkeys, matched on PHYSICAL keys so they work with any keyboard layout (on a Russian
layout "[" types "х" and "H" types "р"). On macOS Qt reports Cmd as ControlModifier.

While the panel has keyboard focus it claims exactly these keys (ShortcutOverride), so Houdini's
global hotkeys don't fire instead. Undo/redo are among them: with the keyboard focus in a Python
panel Houdini's own Cmd+Z never arrives, so the panel runs Houdini's undo itself."""

import sys

from ..qt import QtCore, Qt

CMD = Qt.ControlModifier          # Cmd on macOS, Ctrl elsewhere
SHIFT = Qt.ShiftModifier
NONE = Qt.NoModifier
_MODS = Qt.ControlModifier | Qt.ShiftModifier | Qt.AltModifier | Qt.MetaModifier

# macOS virtual key codes (kVK_ANSI_*), layout independent
_VK = {"A": 0x00, "H": 0x04, "Z": 0x06, "C": 0x08, "V": 0x09, "Y": 0x10, "[": 0x21, "]": 0x1E,
       "BACKSPACE": 0x33, "DELETE": 0x75, "ESC": 0x35}

#        action            key                      physical     modifiers
TABLE = [("undo",          Qt.Key_Z,                "Z",         CMD),
         ("redo",          Qt.Key_Z,                "Z",         CMD | SHIFT),
         ("redo",          Qt.Key_Y,                "Y",         CMD),
         ("copy_keys",     Qt.Key_C,                "C",         CMD),
         ("paste_keys",    Qt.Key_V,                "V",         CMD),
         ("copy_ease",     Qt.Key_C,                "C",         CMD | SHIFT),
         ("paste_ease",    Qt.Key_V,                "V",         CMD | SHIFT),
         ("delete",        Qt.Key_Delete,           "DELETE",    NONE),
         ("delete",        Qt.Key_Backspace,        "BACKSPACE", NONE),
         ("frame",         Qt.Key_H,                "H",         NONE),      # selection (2+ keys) or all
         ("frame_all",     Qt.Key_H,                "H",         SHIFT),
         ("select_all",    Qt.Key_A,                "A",         CMD),
         ("escape",        Qt.Key_Escape,           "ESC",       NONE),
         ("prev_key",      Qt.Key_BracketLeft,      "[",         NONE),
         ("next_key",      Qt.Key_BracketRight,     "]",         NONE)]

MAC = sys.platform == "darwin"
# Qt may report a Cyrillic character for a shortcut. Windows virtual keys
# identify the corresponding Latin key on standard English and Russian layouts.
_WIN_VK = {k: ord(k) for k in "AHZCVY"}
_WIN_VK.update({"[": 0xDB, "]": 0xDD, "BACKSPACE": 8, "DELETE": 46, "ESC": 27})


def _mods(ev):
    m = ev.modifiers() & _MODS
    return m.value if hasattr(m, "value") else int(m)


_MODIFIER_KEYS = (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_CapsLock,
                  Qt.Key_unknown, 0)


def match(ev):
    """Action name for a QKeyEvent, or None."""
    mods = _mods(ev)
    key = ev.key()
    if key in _MODIFIER_KEYS:
        # a modifier on its own (e.g. pressing Cmd before C); its native code can be 0, which is
        # also the Mac code of "A" - never let it count as a shortcut
        return None
    vk = ev.nativeVirtualKey() if MAC or sys.platform == "win32" else None
    codes = _VK if MAC else _WIN_VK
    for action, qkey, phys, want in TABLE:
        w = want.value if hasattr(want, "value") else int(want)
        if mods != w:
            continue
        if key == qkey or (vk is not None and vk == codes[phys]):
            return action
    return None


class HotkeyFilter(QtCore.QObject):
    """Event filter for the panel's views: claims and runs the table's keys."""

    def __init__(self, run, parent=None):
        QtCore.QObject.__init__(self, parent)
        self.run = run

    def _mouse_over_panel(self):
        """Is the mouse over the panel (the filter's parent widget)?"""
        from ..qt import QtGui
        root = self.parent()
        try:
            return root.rect().contains(root.mapFromGlobal(QtGui.QCursor.pos()))
        except Exception:
            return True

    @staticmethod
    def _release(obj):
        """Give the keyboard back to Houdini: its panes take keys by where the mouse is, but only
        while no Qt widget holds the focus (Tab in the Network Editor, H in the viewport...)."""
        from ..qt import QtWidgets
        fw = QtWidgets.QApplication.focusWidget()
        if fw is not None and not isinstance(fw, QtWidgets.QLineEdit) and (fw is obj or obj.isAncestorOf(fw)):
            fw.clearFocus()

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress) and not self._mouse_over_panel():
            # the focus stayed with us but the mouse is elsewhere: the key is Houdini's
            self._release(obj)
            return False
        if t == QtCore.QEvent.ShortcutOverride:
            if match(ev):
                ev.accept()           # "this key is ours" - Qt then delivers it as a KeyPress
                return True
        elif t == QtCore.QEvent.KeyPress:
            action = match(ev)
            if action:
                if not ev.isAutoRepeat() or action in ("prev_key", "next_key", "undo", "redo"):
                    self.run(action)
                return True
        elif t == QtCore.QEvent.Enter:
            # Houdini-style "keys go where the mouse is": take focus on hover, unless the user is
            # typing into one of our fields
            from ..qt import QtWidgets
            fw = QtWidgets.QApplication.focusWidget()
            if not isinstance(fw, QtWidgets.QLineEdit) and obj.window().isActiveWindow():
                obj.setFocus(Qt.MouseFocusReason)
        elif t == QtCore.QEvent.Leave:
            # ... and give it back when the mouse leaves the panel (not in the middle of a drag)
            from ..qt import QtWidgets
            if not QtWidgets.QApplication.mouseButtons() and not self._mouse_over_panel():
                self._release(obj)
        return False
