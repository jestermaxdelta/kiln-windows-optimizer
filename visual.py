"""Kiln visual language and native widgets."""

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

ASSETS = Path(__file__).parent / "assets"
INK, TEXT, SUB, JADE = "#123832", "#183632", "#5c726f", "#00785f"
MINT, ORANGE, VIOLET = "#83f0c6", "#cf641d", "#7957c6"
CENTER = Qt.AlignmentFlag.AlignCenter
STYLE = """
* {font-family:'Segoe UI Variable Text','Segoe UI'; font-size:14px;color:#183632;}
QWidget#main, QDialog {background:#f1f5f3;}
QFrame#rail {background:#102e2c;border:none;}
QLabel {background:transparent;border:none;}
QFrame#sheet {background:white;border:1px solid #dce6e1;border-radius:16px;}
QFrame#green {background:#11473f;border-radius:16px;}
QFrame#tray {background:#d9f5e9;border-radius:12px;}
QFrame#rule {background:#e5ece9;max-height:1px;}
QPushButton {background:#edf4f1;border:none;border-radius:9px;padding:8px 14px;font-weight:600;color:#1b5549;}
QPushButton:hover {background:#daeee6;}
QPushButton:pressed {background:#c5e3d6;}
QPushButton:disabled {background:#eff2f1;color:#72827e;}
QPushButton#primary {background:#00765c;color:white;}
QPushButton#primary:hover {background:#005b49;}
QPushButton#primary:disabled {background:#e6f3ec;color:#36675a;}
QPushButton#danger {background:#a63a29;color:white;}
QPushButton#danger:hover {background:#882c1f;}
QPushButton#danger:disabled {background:#edf2f0;color:#627971;}
QPushButton#link {padding:5px 8px;background:transparent;color:#00775c;}
QPushButton#link:hover {background:#e4f6ee;}
QPushButton#nav {text-align:left;font-weight:500;color:#c2d7d3;padding:0 13px;border-radius:9px;background:transparent;}
QPushButton#nav:hover {background:#1b413e;}
QPushButton#nav:checked {background:#28534b;color:#95f2ce;font-weight:600;}
QPushButton:focus, QLineEdit:focus {border:2px solid #40b696;}
QLineEdit {background:white;border:1px solid #d7e2dd;border-radius:10px;padding:8px;color:#112f29;selection-background-color:#087c66;}
QScrollArea, QScrollArea > QWidget > QWidget {background:transparent;border:none;}
QScrollBar:vertical {background:transparent;width:8px;margin:0;}
QScrollBar::handle:vertical {background:#c5d2cd;min-height:35px;border-radius:4px;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background:none;}
QToolTip {color:white;background:#153b36;padding:5px;border:0;}
QCheckBox::indicator, QListWidget::indicator {width:18px;height:18px;border:1px solid #8fa9a1;border-radius:5px;background:white;}
QCheckBox::indicator:checked, QListWidget::indicator:checked {image:url("@TICK@");border:1px solid transparent;}
QCheckBox::indicator:hover {border:1px solid #00785f;}
QComboBox {background:#edf4f1;padding:5px 9px;border:1px solid #dbeae3;border-radius:8px;}
QComboBox::drop-down {border:none;width:22px;}
QComboBox::down-arrow {image:url("@DOWN@");width:14px;height:14px;}
QComboBox QAbstractItemView {background:white;selection-background-color:#d9f5e9;selection-color:#143431;padding:5px;}
QListWidget {background:white;border:1px solid #dce6e1;outline:none;}
QListWidget::item {padding:7px;}
QListWidget::item:selected {background:#dbf6ed;color:#173830;}
""".replace("@DOWN@", (ASSETS / "down.svg").as_posix()).replace(
    "@TICK@", (ASSETS / "tick.svg").as_posix()
)


@lru_cache(None)
def icon(name, color=JADE):
    svg = (ASSETS / (name + ".svg")).read_bytes().replace(b"currentColor", color.encode())
    pm = QPixmap(96, 96)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(svg).render(p)
    p.end()
    return QIcon(pm)


def box(parent=None, horizontal=False, margin=0, gap=0):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(*((margin,) * 4 if isinstance(margin, int) else margin))
    layout.setSpacing(gap)
    return layout


def panel(kind="sheet", horizontal=False, margin=20, gap=10):
    w = QFrame()
    w.setObjectName(kind)
    return w, box(w, horizontal, margin, gap)


def label(text, size=14, color=TEXT, weight=400, wrap=False):
    q = QLabel(str(text))
    q.setTextFormat(Qt.TextFormat.PlainText)
    q.setStyleSheet(f"font-size:{size}px;color:{color};font-weight:{weight};")
    q.setWordWrap(wrap)
    if wrap:
        q.setMinimumWidth(1)
        q.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return q


def glyph(name, color=JADE, size=19, bg=None):
    w = QLabel()
    w.setPixmap(icon(name, color).pixmap(size, size))
    w.setAlignment(CENTER)
    if bg:
        w.setFixedSize(38, 38)
        w.setStyleSheet("background:" + bg + ";border-radius:11px;")
    return w


def button(title, func, kind="", symbol=None):
    b = QPushButton(title)
    b.setObjectName(kind)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(lambda checked=False: func())
    if symbol:
        b.setIcon(icon(symbol, "white" if kind == "primary" else JADE))
    return b


def rule(layout):
    w = QFrame()
    w.setObjectName("rule")
    w.setFixedHeight(1)
    layout.addWidget(w)


def section(layout, title, extra=None):
    row = box(horizontal=True, gap=12)
    row.addWidget(label(title, 18, INK, 650), 1)
    if extra:
        row.addWidget(extra)
    layout.addLayout(row)


class Trace(QWidget):
    def __init__(self, samples, index, color):
        super().__init__()
        self.samples, self.index, self.color = samples, index, QColor(color)
        self.setMinimumSize(98, 52)
        self.setToolTip("Last 60 samples · scale 0–100%")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width() - 9, self.height() - 11
        p.setPen(QPen(QColor("#edf1f0"), 1))
        for i in range(4):
            p.drawLine(QPointF(0, 5 + i * h / 3), QPointF(w, 5 + i * h / 3))
        data = list(self.samples)[-60:]
        grad = QLinearGradient(0, 0, 0, h + 5)
        c = QColor(self.color)
        c.setAlpha(90)
        grad.setColorAt(0, c)
        c.setAlpha(5)
        grad.setColorAt(1, c)
        last = None
        for i, values in enumerate(data):
            v = values[self.index]
            if v is None:
                last = None
                continue
            pos = QPointF(4 + (w - 4) * i / max(10, len(data) - 1), 5 + h * (1 - v / 100))
            if last:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(grad)
                p.drawPolygon(QPolygonF([last, pos, QPointF(pos.x(), h + 5), QPointF(last.x(), h + 5)]))
                p.setPen(QPen(self.color, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(last, pos)
            last = pos
        if last:
            p.setPen(QPen(QColor("white"), 1.5))
            p.setBrush(self.color)
            p.drawEllipse(last, 4, 4)


class Silicon(QWidget):
    """Isometric exploded chip. Geometry and traces scale together."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(113)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(self.width() / 2, 53)
        p.scale(min(1, self.width() / 300), 1)

        def line(x, y, u, v, color, width=1):
            p.setPen(QPen(QColor(color), width))
            p.drawLine(QPointF(x, y), QPointF(u, v))

        def face(coords, color, edge):
            p.setPen(QPen(QColor(edge), 1))
            p.setBrush(QColor(color))
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in coords]))

        for side in [-1, 1]:
            for j in range(-3, 4):
                a = side * (93 + abs(j) * 8)
                b = j * 11 + 6
                line(side * 30, 13 + j * 4, a, b, "#397569")
                line(a, b, a + side * 39, b, "#397569")
                line(a + side * 39, b, a + side * 68, b + 14, "#397569")
                p.setBrush(QColor("#70c6ac"))
                p.drawEllipse(QPointF(a, b), 1.8, 1.8)
        for y, r, top, edge in [
            (20, 70, "#146353", "#439c82"),
            (4, 68, "#17745d", "#60d7a8"),
            (-15, 62, "#85ebc2", "#baf9d8"),
        ]:
            d = r * 0.50
            face([(-r, y), (0, y + d), (0, y + d + 8), (-r, y + 8)], "#238567", edge)
            face([(0, y + d), (r, y), (r, y + 8), (0, y + d + 8)], "#145345", edge)
            face([(-r, y), (0, y - d), (r, y), (0, y + d)], top, edge)
            for j in range(1, 10):
                for s in [-1, 1]:
                    x = s * j * r / 10
                    line(x, y + d - j * d / 10 + 2, x, y + d - j * d / 10 + 6, "#85e4b8", 1.4)
        for j in range(3):
            x, y = -10 - j * 5, -25 + j * 7
            face([(x, y + 4), (x + 6, y), (x + 28, y), (x + 22, y + 4)], "#115646", "#115646")
