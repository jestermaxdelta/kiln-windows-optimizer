"""Colours, type and icons for light and dark Windows."""

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap, QPolygonF
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

ASSETS = Path(__file__).parent.parent / "assets"

# band: the deep green top of the window, the same in both themes. heat: impact and waiting states.
LIGHT = dict(
    page="#f5f7f4", raised="#ffffff", hover="#eaf0ec", picked="#e0eee7", line="#d9e2dc",
    ink="#10302b", sub="#4d645e", faint="#5f746e", accent="#00705a", on_accent="#ffffff", accent_hover="#005a48",
    soft="#e3ece7", soft_hover="#d5e3dc", heat="#b3470f", danger="#a5342a", danger_hover="#872820", on_danger="#ffffff",
    off="#eaefec", off_text="#62766f", focus="#00856a", field="#ffffff", field_line="#81968e", scroll="#b9c7c0",
)  # fmt: skip
DARK = dict(
    page="#111a18", raised="#1a2623", hover="#1d2a27", picked="#1e3630", line="#2a3935",
    ink="#e9f3ef", sub="#a9beb7", faint="#93a9a2", accent="#5cdcb2", on_accent="#06241c", accent_hover="#83ebc9",
    soft="#263631", soft_hover="#30443e", heat="#ffa066", danger="#ff9384", danger_hover="#ffb0a5", on_danger="#3a0c06",
    off="#1d2825", off_text="#8ba098", focus="#83f0c6", field="#17221f", field_line="#6b827a", scroll="#3f544d",
)  # fmt: skip
BAND = dict(band="#0f302c", band_low="#0b2623", band_ink="#f4fffb", band_sub="#a9cfc4", band_hover="#1b443e", mint="#83f0c6")
MARK = ("#acfae2", "#67e1ba", "#32bb98")


class Theme(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.dark = False
        self.forced = None
        self.colors = {**LIGHT, **BAND}

    def __getitem__(self, name):
        return self.colors[name]

    def color(self, name):
        return QColor(self.colors[name])

    def follow(self, app):
        """Match Windows now and whenever the user switches between light and dark."""
        app.styleHints().colorSchemeChanged.connect(lambda *_: self.refresh(app))
        self.refresh(app, True)

    def force(self, app, dark):
        self.forced = dark
        self.refresh(app, True)

    def refresh(self, app, always=False):
        dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        if self.forced is not None:
            dark = self.forced
        if dark == self.dark and not always:
            return
        self.dark = dark
        self.colors = {**(DARK if dark else LIGHT), **BAND}
        palette = QPalette()
        roles = QPalette.ColorRole
        for role, name in (
            (roles.Window, "page"), (roles.Base, "field"), (roles.AlternateBase, "raised"), (roles.Text, "ink"),
            (roles.WindowText, "ink"), (roles.ButtonText, "ink"), (roles.Button, "soft"), (roles.ToolTipBase, "raised"),
            (roles.ToolTipText, "ink"), (roles.Highlight, "accent"), (roles.HighlightedText, "on_accent"),
            (roles.PlaceholderText, "faint"), (roles.Link, "accent"),
        ):  # fmt: skip
            palette.setColor(role, self.color(name))
        app.setPalette(palette)
        app.setStyleSheet(stylesheet(self.colors))
        self.changed.emit()


theme = Theme()


def install(app):
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    font.setPixelSize(14)
    app.setFont(font)
    theme.follow(app)


def face(size, weight=400, display=False):
    font = QFont()
    font.setFamilies(["Segoe UI Variable Display" if display else "Segoe UI Variable Text", "Segoe UI"])
    font.setPixelSize(size)
    font.setWeight(QFont.Weight(weight))
    return font


def stylesheet(t):
    text = QSS % t
    return text.replace("@DOWN@", shape("down", t["sub"])).replace("@TICK@", shape("tick", t["on_accent"]))


QSS = """
QWidget {color:%(ink)s;}
QWidget#window, QDialog, QStackedWidget#pages {background:%(page)s;}
QLabel {background:transparent;}
QLabel[tone="sub"] {color:%(sub)s;}
QLabel[tone="accent"] {color:%(accent)s;}
QLabel[tone="heat"] {color:%(heat)s;}
QLabel[tone="danger"] {color:%(danger)s;}
QLabel[tone="band"] {color:%(band_ink)s;}
QLabel[tone="bandsub"] {color:%(band_sub)s;}
QFrame#band, QFrame#topbar {background:%(band)s;border:none;}
QFrame#rule {background:%(line)s;border:none;}
QFrame#footer {background:%(raised)s;border:none;border-top:1px solid %(line)s;}
QFrame#note {background:%(soft)s;border:none;border-radius:8px;}
QFrame#warning {background:transparent;border:none;border-left:3px solid %(heat)s;}
QPushButton {background:%(soft)s;color:%(ink)s;border:2px solid transparent;border-radius:8px;padding:6px 14px;font-weight:600;}
QPushButton:hover {background:%(soft_hover)s;}
QPushButton:pressed {padding-top:7px;padding-bottom:5px;}
QPushButton:disabled {background:%(off)s;color:%(off_text)s;}
QPushButton:focus {border-color:%(focus)s;}
QPushButton[kind="primary"] {background:%(accent)s;color:%(on_accent)s;}
QPushButton[kind="primary"]:hover {background:%(accent_hover)s;}
QPushButton[kind="primary"]:focus {border-color:%(ink)s;}
QPushButton[kind="danger"] {background:%(danger)s;color:%(on_danger)s;}
QPushButton[kind="danger"]:hover {background:%(danger_hover)s;}
QPushButton[kind="danger"]:focus {border-color:%(ink)s;}
QPushButton[kind="primary"]:disabled, QPushButton[kind="danger"]:disabled {background:%(off)s;color:%(off_text)s;}
QPushButton[kind="link"] {background:transparent;color:%(accent)s;padding:6px 8px;}
QPushButton[kind="link"]:hover {background:%(soft)s;}
QPushButton[kind="link"]:focus {border-color:%(focus)s;}
QPushButton[kind="hero"] {background:%(mint)s;color:#0b2a24;font-size:15px;padding:9px 22px;}
QPushButton[kind="hero"]:hover {background:#b4f8dd;}
QPushButton[kind="hero"]:focus {border-color:#ffffff;}
QPushButton[kind="hero"]:disabled {background:#1f4a43;color:#a9cfc4;}
QPushButton[kind="herolink"] {background:transparent;color:%(mint)s;padding:9px 12px;}
QPushButton[kind="herolink"]:hover {background:%(band_hover)s;}
QPushButton[kind="herolink"]:focus {border-color:%(mint)s;}
QPushButton[kind="nav"] {background:transparent;color:%(band_sub)s;border-radius:8px;padding:6px 13px;font-weight:600;}
QPushButton[kind="nav"]:hover {background:%(band_hover)s;color:%(band_ink)s;}
QPushButton[kind="nav"]:checked {background:%(band_hover)s;color:%(band_ink)s;}
QPushButton[kind="nav"]:focus {border-color:%(mint)s;}
QPushButton[kind="tab"] {background:transparent;color:%(sub)s;border-radius:8px;padding:5px 12px;font-weight:600;}
QPushButton[kind="tab"]:hover {background:%(soft)s;}
QPushButton[kind="tab"]:checked {background:%(picked)s;color:%(ink)s;}
QPushButton[kind="tab"]:focus {border-color:%(focus)s;}
QPushButton[kind="side"] {background:transparent;color:%(sub)s;text-align:left;border-radius:8px;padding:5px 10px;font-weight:600;}
QPushButton[kind="side"]:hover {background:%(soft)s;}
QPushButton[kind="side"]:checked {background:%(picked)s;color:%(ink)s;}
QPushButton[kind="side"]:focus {border-color:%(focus)s;}
QLineEdit, QPlainTextEdit {background:%(field)s;color:%(ink)s;border:1px solid %(field_line)s;border-radius:8px;padding:6px 9px;
 selection-background-color:%(accent)s;selection-color:%(on_accent)s;}
QLineEdit:focus, QPlainTextEdit:focus {border:2px solid %(focus)s;padding:5px 8px;}
QLineEdit:disabled {background:%(off)s;color:%(off_text)s;}
QComboBox {background:%(field)s;color:%(ink)s;border:1px solid %(field_line)s;border-radius:8px;padding:5px 10px;min-height:22px;}
QComboBox:focus {border:2px solid %(focus)s;padding:4px 9px;}
QComboBox:disabled {background:%(off)s;color:%(off_text)s;}
QComboBox::drop-down {border:none;width:24px;}
QComboBox::down-arrow {image:url("@DOWN@");width:14px;height:14px;}
QComboBox QAbstractItemView, QMenu {background:%(raised)s;color:%(ink)s;border:1px solid %(line)s;padding:4px;
 selection-background-color:%(picked)s;selection-color:%(ink)s;outline:none;}
QMenu::item {padding:7px 22px 7px 12px;border-radius:5px;}
QMenu::item:selected {background:%(picked)s;}
QMenu::item:disabled {color:%(off_text)s;}
QMenu::separator {height:1px;background:%(line)s;margin:4px 8px;}
QCheckBox {spacing:9px;border:2px solid transparent;border-radius:6px;padding:3px 0;}
QCheckBox:focus {border-color:%(focus)s;}
QCheckBox:disabled {color:%(off_text)s;}
QCheckBox::indicator {width:18px;height:18px;border:1px solid %(field_line)s;border-radius:5px;background:%(field)s;}
QCheckBox::indicator:checked {image:url("@TICK@");border:1px solid %(accent)s;background:%(accent)s;}
QScrollArea, QListView {background:transparent;border:none;outline:none;}
QScrollArea > QWidget > QWidget#body {background:transparent;}
QScrollBar:vertical {background:transparent;width:12px;margin:0;}
QScrollBar::handle:vertical {background:%(scroll)s;min-height:36px;border-radius:4px;margin:2px 3px;}
QScrollBar::handle:vertical:hover {background:%(faint)s;}
QScrollBar:horizontal {background:transparent;height:12px;margin:0;}
QScrollBar::handle:horizontal {background:%(scroll)s;min-width:36px;border-radius:4px;margin:3px 2px;}
QScrollBar::add-line, QScrollBar::sub-line {width:0;height:0;}
QScrollBar::add-page, QScrollBar::sub-page {background:none;}
QToolTip {color:%(ink)s;background:%(raised)s;border:1px solid %(field_line)s;padding:5px;}
""" 


@lru_cache(None)
def shape(name, color):
    """Qt style sheets only take image files, so tinted copies go to the temporary folder."""
    import hashlib
    import tempfile

    data = svg(name, color)
    folder = Path(tempfile.gettempdir()) / "Kiln-interface"
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}-{hashlib.sha256(data).hexdigest()[:12]}.svg"
    if not path.exists():
        path.write_bytes(data)
    return path.as_posix()


def svg(name, color):
    return (ASSETS / (name + ".svg")).read_bytes().replace(b"currentColor", color.encode())


@lru_cache(None)
def _icon(name, color):
    pm = QPixmap(96, 96)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(svg(name, color)).render(p)
    p.end()
    return QIcon(pm)


def icon(name, tone="accent"):
    return _icon(name, theme.colors.get(tone, tone))


def slab(x, y, width, height, lean):
    """One layer of the Kiln mark."""
    return QPolygonF(
        [QPointF(x, y + height), QPointF(x + lean, y), QPointF(x + width, y), QPointF(x + width - lean, y + height)]
    )


def announce(widget, text):
    """Let screen readers speak a status change that does not move the focus."""
    from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent

    if QAccessible.isActive() and QApplication.instance():
        QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(widget, text))
