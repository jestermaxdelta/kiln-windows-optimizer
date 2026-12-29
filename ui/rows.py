"""One list for every page: titles, plain descriptions, a check box and real actions per row.

Rows are painted, not built from widgets, so hundreds of them open and filter without a pause.
Everything a mouse can do also works from the keyboard and is spoken by screen readers.
"""

from dataclasses import dataclass, field

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListView, QSizePolicy, QStyledItemDelegate, QToolTip

from ui.theme import face, icon, slab, theme

WRAP = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
LEFT = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
IMPACT = {"high": 3, "medium": 2, "low": 1}


@dataclass
class Row:
    key: str
    title: str
    body: str = ""
    meta: tuple = ()  # Text, or (text, tone)
    actions: tuple = ()  # (id, label) or (id, label, "primary" / "danger" / "off")
    check: bool | None = None  # None shows no check box
    lead: str = ""  # An icon name, or "high", "medium", "low" for the impact mark
    tone: str = "accent"
    detail: str = ""  # Shown when the row is opened
    open: bool = False
    header: bool = False
    locked: bool = False
    find: str = ""  # Extra words for search
    data: object = None
    words: str = field(default="", repr=False)

    def __post_init__(self):
        parts = [self.title, self.body, self.detail, self.find, *(m if isinstance(m, str) else m[0] for m in self.meta)]
        self.words = " ".join(parts).casefold()

    def spoken(self):
        if self.header:
            return f"{self.title}. {self.body}".strip()
        parts = [self.title]
        if self.check is not None:
            parts.append("selected" if self.check else "not selected")
        if self.lead in IMPACT:
            parts.append(self.lead + " impact")
        parts += [self.body, *(m if isinstance(m, str) else m[0] for m in self.meta)]
        if self.open:
            parts.append(self.detail)
        labels = [a[1] for a in self.actions if a[-1] != "off"]
        if labels:
            parts.append("Press Enter for " + ", or use the arrow keys for ".join(labels))
        return ". ".join(p.rstrip(".") for p in parts if p)


class Model(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        row = self.rows[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return row.spoken()
        if role == Qt.ItemDataRole.CheckStateRole and row.check is not None:
            return Qt.CheckState.Checked if row.check else Qt.CheckState.Unchecked
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        flags = Qt.ItemFlag.ItemIsEnabled
        if not self.rows[index.row()].header or self.rows[index.row()].actions:
            flags |= Qt.ItemFlag.ItemIsSelectable
        return flags


class Painter(QStyledItemDelegate):
    PAD, TOP, GAP, BUTTON = 14, 11, 14, 32

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.fonts = dict(
            title=face(15, 600), body=face(13), meta=face(12, 500), head=face(17, 600, True), button=face(13, 600)
        )
        self.metrics = {k: QFontMetrics(f) for k, f in self.fonts.items()}
        self.cache = {}

    # Geometry -------------------------------------------------------------------------

    def layout(self, row, width):
        """Rectangles relative to the row's top left. Cached, so filtering never measures text again."""
        key = (id(row), row.open, row.check is None, row.title, row.body, row.meta, row.actions, width)
        if (found := self.cache.get(key)) is not None:
            return found
        m, pad = self.metrics, self.PAD
        text = lambda font, value, w: m[font].boundingRect(QRect(0, 0, max(40, w), 9999), int(WRAP), value).height()  # noqa: E731
        widths = [m["button"].horizontalAdvance(a[1]) + 26 for a in row.actions]
        side = sum(widths) + 8 * max(0, len(widths) - 1)
        out = dict(buttons=[], check=None, lead=None, meta=[])
        if row.header:
            wide = width - 2 * pad - (side + self.GAP if side else 0)
            top = self.TOP + 9
            h = text("head", row.title, wide)
            out["title"] = QRect(pad, top, wide, h)
            y = top + h
            if row.body:
                b = text("body", row.body, wide)
                out["body"] = QRect(pad, y + 3, wide, b)
                y += 3 + b
            height = y + 9
            center = top + h // 2
        else:
            x = pad
            if row.check is not None:
                out["check"] = QRect(x, self.TOP + 1, 18, 18)
                x += 18 + self.GAP
            if row.lead:
                size = 26 if row.lead in IMPACT else 18
                out["lead"] = QRect(x, self.TOP + 1, size, 18)
                x += size + self.GAP
            # On a narrow list the buttons move below the text, so the words keep their room.
            below = bool(side) and width - x - pad - side - self.GAP < 250
            wide = width - x - pad - (0 if below or not side else side + self.GAP)
            h = text("title", row.title, wide)
            out["title"] = QRect(x, self.TOP, wide, h)
            y = self.TOP + h
            if row.body:
                b = text("body", row.body, wide)
                out["body"] = QRect(x, y + 2, wide, b)
                y += 2 + b
            if row.meta:
                y += 4
                line, cx = m["meta"].height(), x
                gap = m["meta"].horizontalAdvance("  ·  ")
                for item in row.meta:
                    value, tone = (item, "faint") if isinstance(item, str) else item
                    w = m["meta"].horizontalAdvance(value) + 2
                    if cx > x and cx + gap + w > x + wide:
                        cx, y = x, y + line + 1
                    lead = cx > x
                    if lead:
                        cx += gap
                    if w > wide:  # A long path or reason gets its own wrapped lines.
                        tall = text("meta", value, wide)
                        out["meta"].append((QRect(x, y, wide, tall), value, tone, False))
                        y, cx = y + tall - line, x + wide
                    else:
                        out["meta"].append((QRect(cx, y, w, line), value, tone, lead))
                        cx += w
                y += line
            if row.open and row.detail:
                d = text("body", row.detail, wide)
                out["detail"] = QRect(x, y + 8, wide, d)
                y += 8 + d
            height = y + self.TOP
            center = height // 2 if height < 74 else self.TOP + self.BUTTON // 2 - 2
            if below:
                center = height + self.BUTTON // 2 - 4
                height += self.BUTTON + 4
        bx = width - pad - side
        if not row.header and row.actions and center > height - self.BUTTON:
            bx = x if below else bx
        for w in widths:
            out["buttons"].append(QRect(bx, center - self.BUTTON // 2, w, self.BUTTON))
            bx += w + 8
        out["height"] = height + 1
        if len(self.cache) > 4000:
            self.cache.clear()
        self.cache[key] = out
        return out

    def sizeHint(self, option, index):
        width = self.view.viewport().width()
        return QSize(width, self.layout(self.view.model().rows[index.row()], width)["height"])

    # Painting -------------------------------------------------------------------------

    def paint(self, p, option, index):
        view, rows = self.view, self.view.model().rows
        row = rows[index.row()]
        spot = self.layout(row, option.rect.width())
        o = option.rect.topLeft()
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        current = view.hasFocus() and view.currentIndex() == index and view.keyboard
        hover = view.hover == index.row() and not row.header
        if hover or (row.check and not row.header):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.color("picked" if row.check else "hover"))
            p.drawRoundedRect(QRectF(option.rect).adjusted(0, 0, 0, -1), 8, 8)
        following = rows[index.row() + 1] if index.row() + 1 < len(rows) else None
        if not row.header and following and not following.header:
            p.setPen(QPen(theme.color("line"), 1))
            y = option.rect.bottom() + 0.5
            p.drawLine(QPoint(o.x() + spot["title"].x(), int(y)), QPoint(option.rect.right() - self.PAD, int(y)))

        def words(rect, value, font, tone, flags=WRAP):
            p.setFont(self.fonts[font])
            p.setPen(theme.color(tone))
            p.drawText(rect.translated(o), int(flags), value)

        words(spot["title"], row.title, "head" if row.header else "title", "sub" if row.locked else "ink")
        if "body" in spot:
            words(spot["body"], row.body, "body", "sub")
        for rect, value, tone, dot in spot["meta"]:
            if dot:
                gap = self.metrics["meta"].horizontalAdvance("  ·  ")
                words(rect.adjusted(-gap, 0, 0, 0), "  ·  ", "meta", "faint", LEFT)
            words(rect, value, "meta", tone)
        if "detail" in spot:
            words(spot["detail"], row.detail, "body", "ink")
        if spot["check"]:
            self.tick(p, spot["check"].translated(o), row)
        if spot["lead"]:
            if row.lead in IMPACT:
                self.impact(p, spot["lead"].translated(o), IMPACT[row.lead])
            else:
                icon(row.lead, "faint" if row.locked else row.tone).paint(p, spot["lead"].translated(o))
        for i, (rect, action) in enumerate(zip(spot["buttons"], row.actions)):
            self.button(p, rect.translated(o), action, view.hot == (index.row(), i), current and view.slot == i)
        if current:
            p.setPen(QPen(theme.color("focus"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(option.rect).adjusted(1, 1, -1, -2), 8, 8)
        p.restore()

    def tick(self, p, rect, row):
        p.setPen(QPen(theme.color("accent" if row.check else "field_line"), 1))
        p.setBrush(theme.color("accent" if row.check else "field"))
        p.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        if row.check:
            icon("tick", "on_accent").paint(p, rect)

    def impact(self, p, rect, level):
        """The three layers of the Kiln mark, lit from the bottom up."""
        for i in range(3):
            lit = 3 - i <= level
            p.setPen(Qt.PenStyle.NoPen if lit else QPen(theme.color("field_line"), 1))
            p.setBrush(theme.color("heat") if lit else Qt.BrushStyle.NoBrush)
            p.drawPolygon(slab(rect.x() + 4 - 2 * i, rect.y() + 1 + i * 6, 21, 4, 5))

    def button(self, p, rect, action, hot, focused):
        kind = action[2] if len(action) > 2 else ""
        back, ink = {
            "primary": ("accent_hover" if hot else "accent", "on_accent"),
            "danger": ("danger_hover" if hot else "danger", "on_danger"),
            "off": ("off", "off_text"),
        }.get(kind, ("soft_hover" if hot else "soft", "ink"))
        p.setPen(QPen(theme.color("ink" if kind in ("primary", "danger") else "focus"), 2) if focused else Qt.PenStyle.NoPen)
        p.setBrush(theme.color(back))
        p.drawRoundedRect(QRectF(rect).adjusted(1, 1, -1, -1), 7, 7)
        p.setFont(self.fonts["button"])
        p.setPen(theme.color(ink))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, action[1])


class Rows(QListView):
    """`acted(key, action)` for buttons, `ticked(key, on)` for check boxes."""

    acted = Signal(str, str)
    ticked = Signal(str, bool)

    def __init__(self, name, fit=False, parent=None):
        super().__init__(parent)
        self.setAccessibleName(name)
        self.hover, self.hot, self.slot, self.keyboard, self.fit = -1, None, 0, False, fit
        self.setModel(Model(self))
        self.painter_ = Painter(self)
        self.setItemDelegate(self.painter_)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumWidth(120)
        if fit:  # Part of a longer scrolling page: as tall as its rows, never scrolling by itself.
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme.changed.connect(self.viewport().update)

    # Content --------------------------------------------------------------------------

    def rows(self):
        return self.model().rows

    def show_rows(self, rows, top=False):
        """Swap the visible rows. Keeps the scroll position and the focused row when it still exists."""
        here = self.currentIndex().row()
        old = self.rows()[here].key if 0 <= here < len(self.rows()) else None
        y = 0 if top else self.verticalScrollBar().value()
        model = self.model()
        model.beginResetModel()
        model.rows = list(rows)
        model.endResetModel()
        self.hover, self.hot = -1, None
        for i, row in enumerate(model.rows):
            if row.key == old:
                self.setCurrentIndex(model.index(i))
                break
        if self.fit:
            self.shrink()
        self.verticalScrollBar().setValue(y)

    def shrink(self):
        width = self.viewport().width()
        self.setFixedHeight(sum(self.painter_.layout(r, width)["height"] for r in self.rows()) + 2)

    def redraw(self, key=None):
        """A row object changed in place."""
        for i, row in enumerate(self.rows()):
            if key is None or row.key == key:
                index = self.model().index(i)
                self.model().dataChanged.emit(index, index)
        self.scheduleDelayedItemsLayout()
        if self.fit:
            self.shrink()

    def row(self, key):
        return next((r for r in self.rows() if r.key == key), None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self.scheduleDelayedItemsLayout()
            if self.fit:
                self.shrink()

    # Mouse ----------------------------------------------------------------------------

    def spot(self, pos):
        index = self.indexAt(pos)
        if not index.isValid():
            return None, None
        rect = self.visualRect(index)
        row = self.rows()[index.row()]
        local = pos - rect.topLeft()
        layout = self.painter_.layout(row, rect.width())
        for i, b in enumerate(layout["buttons"]):
            if b.contains(local):
                return index.row(), i
        if row.check is not None and not row.header:
            return index.row(), "check"
        return index.row(), None

    def mouseMoveEvent(self, event):
        where, part = self.spot(event.position().toPoint())
        hot = (where, part) if isinstance(part, int) and self.live(where, part) else None
        if (where, hot) != (self.hover, self.hot):
            self.hover, self.hot = -1 if where is None else where, hot
            self.setCursor(Qt.CursorShape.PointingHandCursor if hot or part == "check" else Qt.CursorShape.ArrowCursor)
            self.viewport().update()

    def leaveEvent(self, event):
        self.hover, self.hot = -1, None
        self.viewport().update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self.keyboard = False
        self.pressed = self.spot(event.position().toPoint())
        if self.pressed[0] is not None:
            self.setCurrentIndex(self.model().index(self.pressed[0]))
        self.viewport().update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        where = self.spot(event.position().toPoint())
        if where[0] is not None and where == getattr(self, "pressed", None):
            self.trigger(*where)

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def live(self, where, part):
        action = self.rows()[where].actions[part]
        return len(action) < 3 or action[2] != "off"

    def trigger(self, where, part):
        row = self.rows()[where]
        if part == "check":
            row.check = not row.check
            self.redraw(row.key)
            self.ticked.emit(row.key, row.check)
        elif isinstance(part, int) and part < len(row.actions) and self.live(where, part):
            self.acted.emit(row.key, row.actions[part][0])

    # Keyboard -------------------------------------------------------------------------

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.keyboard = event.reason() != Qt.FocusReason.MouseFocusReason
        if self.rows() and not self.currentIndex().isValid():
            self.step(0, 1)
        self.viewport().update()

    def step(self, start, way):
        i = start
        while 0 <= i < len(self.rows()):
            if not self.rows()[i].header or self.rows()[i].actions:
                self.slot = 0
                self.setCurrentIndex(self.model().index(i))
                return self.reveal(i)
            i += way

    def reveal(self, i):
        self.scrollTo(self.model().index(i))
        if self.fit:  # Move the page around this list instead.
            area = self.parentWidget()
            while area and not hasattr(area, "ensureVisible"):
                area = area.parentWidget()
            if area:
                rect = self.visualRect(self.model().index(i))
                spot = self.viewport().mapTo(area.widget(), rect.center())
                area.ensureVisible(spot.x(), spot.y(), 0, rect.height() // 2 + 12)

    def keyPressEvent(self, event):
        self.keyboard = True
        here, key = self.currentIndex().row(), event.key()
        keys = Qt.Key
        if key in (keys.Key_Down, keys.Key_Up) and self.rows():
            way = 1 if key == keys.Key_Down else -1
            self.step(here + way, way)
        elif key in (keys.Key_Home, keys.Key_End) and self.rows():
            self.step(*((0, 1) if key == keys.Key_Home else (len(self.rows()) - 1, -1)))
        elif key in (keys.Key_Left, keys.Key_Right) and here >= 0 and self.rows()[here].actions:
            count = len(self.rows()[here].actions)
            self.slot = (self.slot + (1 if key == keys.Key_Right else -1)) % count
        elif key == keys.Key_Space and here >= 0 and self.rows()[here].check is not None:
            self.trigger(here, "check")
        elif key in (keys.Key_Return, keys.Key_Enter, keys.Key_Space) and here >= 0:
            self.trigger(here, min(self.slot, max(0, len(self.rows()[here].actions) - 1)))
        elif key in (keys.Key_PageDown, keys.Key_PageUp) and not self.fit:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + (1 if key == keys.Key_PageDown else -1) * bar.pageStep())
        else:
            return event.ignore()
        self.viewport().update()
        event.accept()

    def wheelEvent(self, event):
        if self.fit:
            return event.ignore()
        super().wheelEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            where, _ = self.spot(event.pos())
            tip = getattr(self.rows()[where].data, "tip", "") if where is not None else ""
            QToolTip.showText(event.globalPos(), tip, self)
            return True
        return super().viewportEvent(event)
