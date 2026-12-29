"""Small building blocks shared by the pages."""

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import MARK, face, icon, slab, theme


def box(parent=None, horizontal=False, margin=0, gap=0):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(*((margin,) * 4 if isinstance(margin, int) else margin))
    layout.setSpacing(gap)
    return layout


def label(text="", size=14, weight=400, tone="", wrap=True, display=False):
    w = QLabel(str(text))
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setFont(face(size, weight, display))
    if tone:
        w.setProperty("tone", tone)
    if wrap:
        w.setWordWrap(True)
        w.setMinimumWidth(1)
        w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
    return w


def inset(widget, side=14):
    """Line a text or control up with the words inside a row list."""
    widget.setContentsMargins(side, 0, side, 3)
    return widget


def tone(widget, value):
    if widget.property("tone") != value:
        widget.setProperty("tone", value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class Button(QPushButton):
    def __init__(self, text, action=None, kind="", symbol=None, name=None):
        super().__init__(text.replace("&", "&&"))
        self.symbol = symbol
        self.setProperty("kind", kind)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAutoDefault(False)
        if name or not text:
            self.setAccessibleName(name or symbol)
        if action:
            self.clicked.connect(lambda *_: action())
        if symbol:
            theme.changed.connect(self.tint)
            self.tint()

    def tint(self):
        kind = self.property("kind")
        self.setIcon(icon(self.symbol, {"primary": "on_accent", "danger": "on_danger", "nav": "band_sub", "herolink": "mint"}.get(kind, "accent")))  # fmt: skip

    def say(self, text):
        self.setText(text.replace("&", "&&"))


def rule():
    w = QFrame()
    w.setObjectName("rule")
    w.setFixedHeight(1)
    return w


class Tabs(QWidget):
    """A row or column of exclusive choices. Arrow keys move between them."""

    changed = Signal(str)

    def __init__(self, names, kind="tab", horizontal=True, name="Views"):
        super().__init__()
        self.setAccessibleName(name)
        self.row = box(self, horizontal, gap=2)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for key, text in names:
            b = Button(text, kind=kind)
            b.setCheckable(True)
            self.group.addButton(b)
            self.buttons[key] = b
            self.row.addWidget(b)
            b.clicked.connect(lambda *_, k=key: self.changed.emit(k))
        if horizontal:
            self.row.addStretch(1)
        self.buttons[names[0][0]].setChecked(True)

    def current(self):
        return next(k for k, b in self.buttons.items() if b.isChecked())

    def choose(self, key, quiet=False):
        self.buttons[key].setChecked(True)
        if not quiet:
            self.changed.emit(key)


class Page(QScrollArea):
    """A scrolling page with one readable column that stays centred on wide windows."""

    def __init__(self, width=980, margin=(24, 18, 24, 24), gap=12):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("body")
        outer = box(self.body, True)
        column = QWidget()
        column.setMaximumWidth(width)
        outer.addStretch(1)
        outer.addWidget(column, 1000)
        outer.addStretch(1)
        self.column = box(column, margin=margin, gap=gap)
        self.setWidget(self.body)


class Mark(QWidget):
    """The layered Kiln mark. During a scan each layer lights up as the checks really finish."""

    def __init__(self, size=34):
        super().__init__()
        self.setFixedSize(size, size)
        self.part = 1.0
        self.setAccessibleName("Kiln")

    def fill(self, part):
        self.part = max(0.0, min(1.0, part))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.width() / 100
        p.setPen(Qt.PenStyle.NoPen)
        for i, color in enumerate(MARK):
            lit = min(1.0, max(0.0, self.part * 3 - (2 - i)))
            shade = QColor(color)
            shade.setAlphaF(0.16 + 0.84 * lit)
            p.setBrush(shade)
            p.drawPolygon(slab((22 - 9 * i) * s, (12 + i * 27) * s, 74 * s, 20 * s, 17 * s))


class Trace(QWidget):
    """The last minute of one reading, 0 to 100."""

    def __init__(self, name, tone="accent"):
        super().__init__()
        self.values, self.tone, self.top = [], tone, 100
        self.setAccessibleName(name + " over the last minute")
        self.setMinimumSize(70, 34)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def show_values(self, values):
        self.values = list(values)[-60:]
        self.update()

    def paintEvent(self, event):
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QPolygonF

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width() - 2, self.height() - 4
        p.setPen(QPen(theme.color("line"), 1))
        p.drawLine(0, h + 2, w, h + 2)
        points = [
            None if v is None else QPointF(1 + w * i / 59, 2 + h * (1 - min(1, v / self.top)))
            for i, v in enumerate(self.values, 60 - len(self.values))
        ]
        p.setPen(QPen(theme.color(self.tone), 1.8))
        run = []
        for point in [*points, None]:
            if point is not None:
                run.append(point)
            elif run:
                p.drawPolyline(QPolygonF(run))
                run = []


class Notice(QFrame):
    """An inline message with one optional action. Hidden until there is something to say."""

    def __init__(self, kind="note"):
        super().__init__()
        self.setObjectName(kind)
        row = box(self, True, (13, 8, 8, 8), 10)
        self.text = label("", 13, 500)
        row.addWidget(self.text, 1)
        self.button = Button("", kind="link")
        self.button.hide()
        row.addWidget(self.button)
        self.button.clicked.connect(lambda *_: self.action and self.action())
        self.action = None
        self.hide()

    def say(self, text, button="", action=None):
        from ui.theme import announce

        self.text.setText(text)
        self.button.say(button)
        self.button.setVisible(bool(button))
        self.action = action
        self.setVisible(bool(text))
        if text:
            announce(self, text)


class Jobs(QObject):
    """Run blocking work on threads and hand every answer back on the interface thread."""

    _back = Signal(object, object)

    def __init__(self, parent=None):
        from concurrent.futures import ThreadPoolExecutor

        super().__init__(parent)
        # The engine asks for one worker for scans and changes, so they can never overlap.
        self.engine = ThreadPoolExecutor(1, "Kiln engine")
        self.pool = ThreadPoolExecutor(3, "Kiln")
        self.active = set()
        self.closed = False
        self._back.connect(lambda call, args: None if self.closed else call(*args))

    def busy(self, key):
        return key in self.active

    def post(self, call, *args):
        """Call this from a worker to run `call` on the interface thread."""
        self._back.emit(call, args)

    def run(self, key, work, done, failed=None, engine=False):
        if key in self.active or self.closed:
            return False
        self.active.add(key)

        def finish(error, value):
            self.active.discard(key)
            if error is None:
                done(value)
            elif failed:
                failed(error)

        def task():
            try:
                value, error = work(), None
            except Exception as exc:
                value, error = None, exc
            self.post(finish, error, value)

        (self.engine if engine else self.pool).submit(task)
        return True

    def close(self):
        self.closed = True
        self.engine.shutdown(wait=False, cancel_futures=True)
        self.pool.shutdown(wait=False, cancel_futures=True)

    def wait(self):
        """Close, and return only when no worker runs any more."""
        self.close()
        self.engine.shutdown(wait=True)
        self.pool.shutdown(wait=True)


class Poll(QTimer):
    """Runs only while its page is on screen. Hiding the page or minimising the window stops it."""

    def __init__(self, widget, every, work):
        super().__init__(widget)
        self.widget, self.work = widget, work
        self.setInterval(every)
        self.timeout.connect(self.turn)
        widget.installEventFilter(self)

    def turn(self):
        if self.widget.isVisible() and not self.widget.window().isMinimized():
            self.work()
        else:
            self.stop()

    def wake(self):
        """The window is back from being minimised."""
        if self.widget.isVisible() and not self.isActive():
            self.start()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and not self.isActive():
            self.start()
        elif event.type() == QEvent.Type.Hide:
            self.stop()
        return False
