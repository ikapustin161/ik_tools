"""The code field of the Wrangles tab: VEX highlighting and line numbers.

A QPlainTextEdit with a line number strip on the left (the usual Qt code editor layout) and a
QSyntaxHighlighter: comments, strings, numbers, keywords and types, attributes (@P, f@mask),
calls (anything followed by "("). Colours are quiet ones that sit on Houdini's dark theme.
"""

import re

from hutil.Qt import QtCore, QtGui, QtWidgets

KEYWORDS = ("if else for foreach while do return break continue export const "
            "function struct import forpoints illuminance gather").split()
TYPES = ("int float vector vector2 vector4 matrix matrix2 matrix3 string dict bsdf void "
         "bool").split()
COLORS = {
    "comment": QtGui.QColor(118, 135, 110),
    "string": QtGui.QColor(206, 168, 112),
    "number": QtGui.QColor(178, 150, 214),
    "keyword": QtGui.QColor(230, 140, 40),       # the orange of the ik tools
    "type": QtGui.QColor(110, 170, 220),
    "attribute": QtGui.QColor(110, 200, 190),
    "call": QtGui.QColor(220, 220, 170),
    "line_number": QtGui.QColor(110, 110, 110),
    "current_line": QtGui.QColor(255, 255, 255, 14),
}


def _format(name, bold=False):
    fmt = QtGui.QTextCharFormat()
    fmt.setForeground(COLORS[name])
    if bold:
        fmt.setFontWeight(QtGui.QFont.Bold)
    return fmt


class VexHighlighter(QtGui.QSyntaxHighlighter):
    # later rules win over earlier ones where they overlap (a string beats a call inside it)
    RULES = [
        (re.compile(r"\b[A-Za-z_]\w*(?=\s*\()"), "call"),
        (re.compile(r"\b(?:%s)\b" % "|".join(TYPES)), "type"),
        (re.compile(r"\b(?:%s)\b" % "|".join(KEYWORDS)), "keyword"),
        (re.compile(r"\b(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?\b"), "number"),
        (re.compile(r"\b[ifvpsud234]?\[?\]?@\w+|@\w+"), "attribute"),
        (re.compile(r'"(?:[^"\\]|\\.)*"'), "string"),
        (re.compile(r"//[^\n]*"), "comment"),
    ]
    BLOCK_START = re.compile(r"/\*")
    BLOCK_END = re.compile(r"\*/")

    def __init__(self, document):
        super(VexHighlighter, self).__init__(document)
        self.formats = dict((name, _format(name, bold=name == "keyword"))
                            for name in ("comment", "string", "number", "keyword", "type",
                                         "attribute", "call"))

    def highlightBlock(self, text):
        for pattern, name in self.RULES:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), self.formats[name])
        # /* ... */ over several lines: state 1 = the line ends inside such a comment
        self.setCurrentBlockState(0)
        comment = self.formats["comment"]
        if self.previousBlockState() == 1:
            start, end = 0, self.BLOCK_END.search(text)
        else:
            match = self.BLOCK_START.search(text)
            if match is None:
                return
            start, end = match.start(), self.BLOCK_END.search(text, match.start() + 2)
        while True:
            if end is None:
                self.setFormat(start, len(text) - start, comment)
                self.setCurrentBlockState(1)
                return
            self.setFormat(start, end.end() - start, comment)
            match = self.BLOCK_START.search(text, end.end())
            if match is None:
                return
            start, end = match.start(), self.BLOCK_END.search(text, match.start() + 2)


class _LineNumbers(QtWidgets.QWidget):
    def __init__(self, editor):
        super(_LineNumbers, self).__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QtCore.QSize(self.editor.line_number_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_line_numbers(event)


class CodeEditor(QtWidgets.QPlainTextEdit):
    """QPlainTextEdit with line numbers, a soft current-line band and VEX highlighting."""

    def __init__(self, parent=None):
        super(CodeEditor, self).__init__(parent)
        self.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self._numbers = _LineNumbers(self)
        self.highlighter = VexHighlighter(self.document())
        self.blockCountChanged.connect(self._update_margin)
        self.updateRequest.connect(self._scroll_numbers)
        self.cursorPositionChanged.connect(self._mark_current_line)
        self._update_margin()
        self._mark_current_line()

    def line_number_width(self):
        digits = max(2, len(str(max(1, self.blockCount()))))
        return 10 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_margin(self, _count=0):
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def _scroll_numbers(self, rect, dy):
        if dy:
            self._numbers.scroll(0, dy)
        else:
            self._numbers.update(0, rect.y(), self._numbers.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_margin()

    def resizeEvent(self, event):
        super(CodeEditor, self).resizeEvent(event)
        rect = self.contentsRect()
        self._numbers.setGeometry(QtCore.QRect(rect.left(), rect.top(),
                                               self.line_number_width(), rect.height()))

    def paint_line_numbers(self, event):
        painter = QtGui.QPainter(self._numbers)
        painter.setPen(COLORS["line_number"])
        painter.setFont(self.font())
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())
        height = self.fontMetrics().height()
        width = self._numbers.width() - 6
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.drawText(0, top, width, height, QtCore.Qt.AlignRight, str(number + 1))
            block = block.next()
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            number += 1
        painter.end()

    def _mark_current_line(self):
        band = QtWidgets.QTextEdit.ExtraSelection()
        band.format.setBackground(COLORS["current_line"])
        band.format.setProperty(QtGui.QTextFormat.FullWidthSelection, True)
        band.cursor = self.textCursor()
        band.cursor.clearSelection()
        self.setExtraSelections([band])
