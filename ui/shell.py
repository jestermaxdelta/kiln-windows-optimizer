"""The window: five pages that stay alive, one shared controller and quiet keyboard shortcuts."""

import importlib

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFrame, QStackedWidget, QWidget

import engine
from ui import ask
from ui.desk import Desk
from ui.theme import ASSETS
from ui.widgets import Button, Mark, Tabs, box, label

PAGES = {  # Name: (label, module, class)
    "Home": ("Home", "ui.home", "Home"),
    "Boost": ("Game Boost", "ui.session", "Boost"),
    "Tweaks": ("Tweaks", "ui.tweaks", "Tweaks"),
    "Apps": ("Apps & cleanup", "ui.software", "Software"),
    "Results": ("Results", "ui.results", "Results"),
}


class Window(QWidget):
    def __init__(self, history=None, scan=True):
        super().__init__()
        self.setObjectName("window")
        self.setWindowTitle("Kiln")
        self.setWindowIcon(QIcon(str(ASSETS / "mark.ico")))
        room = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(950, room.width()), min(640, room.height() - 32))
        self.resize(min(room.width() - 40, 1180), min(room.height() - 70, 820))
        self.desk = Desk(history if history is not None else engine.Journal.recover(engine.HOME / "changes.json"), self)
        self.desk.goto = self.goto
        layout = box(self)
        layout.addWidget(self.bar())
        self.stack = QStackedWidget()
        self.stack.setObjectName("pages")
        layout.addWidget(self.stack, 1)
        self.pages = {}
        self.active = ""
        for n, name in enumerate(PAGES, 1):
            QShortcut(QKeySequence(f"Ctrl+{n}"), self, lambda name=name: self.goto(name))
        for keys in ("Ctrl+K", "Ctrl+F"):
            QShortcut(QKeySequence(keys), self, self.search)
        QShortcut(QKeySequence("Escape"), self, self.escape)
        self.goto("Home")
        if scan:
            QTimer.singleShot(0, self.begin)

    def bar(self):
        band = QFrame()
        band.setObjectName("topbar")
        row = box(band, True, (20, 8, 14, 8), 10)
        row.addWidget(Mark(26))
        name = label("Kiln", 19, 700, "band", wrap=False, display=True)
        row.addWidget(name)
        row.addSpacing(14)
        self.nav = Tabs([(k, v[0]) for k, v in PAGES.items()], kind="nav", name="Pages")
        self.nav.changed.connect(self.goto)
        row.addWidget(self.nav, 1)
        find = Button(" Search", self.search, "nav", "search", name="Search every tweak")
        find.setToolTip("Search every tweak (Ctrl+K)")
        row.addWidget(find)
        return band

    def begin(self):
        """After the first paint: repair an interrupted game session, then look at the PC."""
        self.desk.scan()

        def told(text):
            self.pages["Home"].welcome_back(text)

        self.desk.jobs.run("recover", self.desk.recover, told, lambda e: told(str(e)))

    def goto(self, name, part=""):
        if name not in self.pages:
            _, module, cls = PAGES[name]
            page = getattr(importlib.import_module(module), cls)(self.desk)
            self.pages[name] = page
            self.stack.addWidget(page)
        page = self.pages[name]
        self.active = name
        self.nav.choose(name, quiet=True)
        self.stack.setCurrentWidget(page)
        if part:
            page.open_part(part)
        return page

    def search(self):
        self.goto("Tweaks").focus_search()

    def escape(self):
        leave = getattr(self.pages[self.active], "escape", None)
        if leave:
            leave()

    def closeEvent(self, event):
        desk = self.desk
        if desk.writing or desk.removing:
            ask.tell(self, "Kiln is still working", "Wait for the current change to finish, then close Kiln.")
            return event.ignore()
        for page in self.pages.values():
            if hasattr(page, "shut"):
                page.shut()
        if desk.session:  # Everything a game session slowed goes back before Kiln leaves.
            self.hide()
            desk.session.stop("Kiln closed")
        desk.close()
        event.accept()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self.isMinimized():
            for poll in self.findChildren(QTimer):
                if hasattr(poll, "wake"):
                    poll.wake()


