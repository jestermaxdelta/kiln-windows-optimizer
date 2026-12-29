"""The window: five pages that stay alive, one shared controller and quiet keyboard shortcuts."""

import importlib

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFrame, QStackedWidget, QWidget

import engine
from ui import ask
from ui.desk import Desk
from ui.theme import ASSETS, announce
from ui.widgets import Button, Mark, Tabs, box, label

WAIT = 20_000  # After this long the person may close Kiln without waiting for the rest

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
        self.leaving = self.forced = False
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
        """After the first paint: repair an interrupted game session, then look at the PC as it really is."""

        def told(text):
            self.pages["Home"].welcome_back(text)
            if not self.leaving:
                self.desk.scan()

        self.desk.recovered.connect(told)
        self.desk.repair()

    def goto(self, name, part=""):
        if self.leaving:
            return self.pages[self.active]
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
        if self.leaving:
            return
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
        if (desk.session or desk.recovering) and not self.forced:
            event.ignore()  # Everything a game session slowed goes back before Kiln leaves.
            return self.leave()
        for page in self.pages.values():
            if hasattr(page, "shut"):
                page.shut()
        desk.close()
        event.accept()

    def leave(self):
        """Stay open, say why, and close once the game session is over. The window keeps answering meanwhile."""
        if self.leaving:
            return
        self.leaving = True
        page = QWidget()
        inner = box(page, margin=(38, 0, 38, 0), gap=10)
        inner.addStretch(1)
        self.leave_title = label("Putting everything back", 24, 600, display=True)
        self.leave_text = label("Kiln closes by itself when your apps are back to normal.", 14, tone="sub")
        self.retry_button = Button("Try again", self.retry, "primary")
        self.leave_button = Button("Close anyway", self.force)
        self.retry_button.hide()
        self.leave_button.hide()
        buttons = box(horizontal=True, gap=8)
        buttons.addWidget(self.retry_button)
        buttons.addWidget(self.leave_button)
        buttons.addStretch(1)
        inner.addWidget(self.leave_title)
        inner.addWidget(self.leave_text)
        inner.addLayout(buttons)
        inner.addStretch(2)
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        self.nav.setEnabled(False)
        announce(self, "Putting everything back")
        QTimer.singleShot(WAIT, self, lambda: self.stuck("This takes longer than usual. You can close Kiln now. It tries again the next time it starts."))
        self.finish_session()

    def finish_session(self):
        """Ask again until the session says that it is finished. A start that is still running ends first."""
        desk = self.desk
        if self.forced:
            return
        if not desk.session and not desk.recovering:
            return self.force()

        def later(*_):
            QTimer.singleShot(100, self, self.finish_session)

        def answered(report):
            if report.state != "finished":
                return later()
            desk.session = None
            self.checked(report.failed)

        if not desk.session or not desk.stop_session("Kiln closed", answered, lambda e: self.stuck(f"Kiln could not finish the game session: {e}", retry=True)):
            later()  # Recovery, or a Stop the person pressed, is still at work.

    def checked(self, failed):
        """Close when all is back. Otherwise name what is not and let the person decide."""
        if not failed:
            return self.force()
        text = " ".join(f if f[-1:] in ".!?" else f + "." for f in failed)
        if any(".exe:" in f.lower() for f in failed):
            text += " Restarting these apps resets them too."
        self.stuck(text + " If you close Kiln now, it tries again the next time it starts.", "Not everything went back", retry=True)

    def retry(self):
        self.leave_title.setText("Putting everything back")
        self.leave_text.setText("Kiln closes by itself when your apps are back to normal.")
        self.retry_button.hide()
        self.leave_button.hide()
        if self.desk.session or not self.desk.put_back(self.checked):
            self.finish_session()

    def stuck(self, text, title="Putting everything back", retry=False):
        if not self.forced:
            self.retry_button.setVisible(retry)
            if retry:
                self.retry_button.setFocus(Qt.FocusReason.OtherFocusReason)
            self.leave_title.setText(title)
            self.leave_text.setText(text)
            self.leave_button.show()
            announce(self, f"{title}. {text}")

    def force(self):
        self.forced = True
        self.close()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self.isMinimized():
            for poll in self.findChildren(QTimer):
                if hasattr(poll, "wake"):
                    poll.wake()


