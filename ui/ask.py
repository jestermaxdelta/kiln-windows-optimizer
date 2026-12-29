"""Questions, messages and file pickers. One place, so tests can answer them."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QFrame, QScrollArea, QWidget

from ui.widgets import Button, box, label


class Sheet(QDialog):
    """A dialog that grows with its text up to a sensible height, then scrolls."""

    def __init__(self, title, parent=None, width=520):
        super().__init__(parent or QApplication.activeWindow())
        self.setWindowTitle("Kiln")
        self.setFixedWidth(width)
        self.outer = box(self, margin=(24, 20, 24, 18), gap=14)
        self.heading = label(title, 20, 600, display=True)
        self.outer.addWidget(self.heading)
        self.inner = QWidget()
        self.inner.setObjectName("body")
        self.column = box(self.inner, margin=(0, 0, 6, 0), gap=10)
        self.scroll = QScrollArea()
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.inner)
        self.outer.addWidget(self.scroll, 1)
        self.foot = box(horizontal=True, gap=8)
        self.foot.addStretch(1)
        self.outer.addLayout(self.foot)

    def fit(self):
        """Wrapped text has no height until its width is known, so set each part from the dialog's width."""
        inside = self.width() - 48
        self.heading.setFixedHeight(self.heading.heightForWidth(inside))
        self.column.invalidate()
        height = max(self.column.heightForWidth(inside), self.column.minimumHeightForWidth(inside))
        self.inner.setFixedSize(inside, height)
        self.scroll.setFixedHeight(min(height, int(self.screen().availableGeometry().height() * 0.62)))
        self.outer.activate()
        self.setFixedHeight(self.outer.minimumSize().height())

    def showEvent(self, event):
        self.fit()
        super().showEvent(event)


def confirm(parent, title, text, action="Continue", danger=False, cancel="Cancel"):
    """True only when the person chose the action. Escape, Enter and closing the window all mean no."""
    sheet = Sheet(title, parent)
    sheet.column.addWidget(label(text, 14, tone="sub"))
    no = Button(cancel, sheet.reject)
    sheet.foot.addWidget(no)
    sheet.foot.addWidget(Button(action, sheet.accept, "danger" if danger else "primary"))
    no.setDefault(True)
    no.setFocus()
    return sheet.exec() == QDialog.DialogCode.Accepted


def tell(parent, title, text):
    sheet = Sheet(title, parent)
    body = label(text, 14, tone="sub")
    body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    sheet.column.addWidget(body)
    ok = Button("Close", sheet.accept, "primary")
    ok.setDefault(True)
    sheet.foot.addWidget(ok)
    sheet.exec()


def save_file(parent, title, name, kind):
    return QFileDialog.getSaveFileName(parent, title, name, kind)[0]


def open_file(parent, title, kind):
    return QFileDialog.getOpenFileName(parent, title, "", kind)[0]


def open_folder(parent, title):
    return QFileDialog.getExistingDirectory(parent, title)
