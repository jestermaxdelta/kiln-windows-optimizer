"""The real window on a pretend PC, hidden. Shared by the interface tests."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import demo
import engine
from ui import ask
from ui.shell import Window
from ui.theme import install


class WindowTest(unittest.TestCase):
    scan = True

    def setUp(self):
        self.qt = QApplication.instance() or QApplication([])
        install(self.qt)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.world = self.enterContext(demo.pretend(tmp.name))
        self.before()
        self.confirm = self.enterContext(patch.object(ask, "confirm", return_value=True))
        self.tell = self.enterContext(patch.object(ask, "tell"))
        self.window = Window(scan=self.scan)
        self.desk = self.window.desk
        self.assertTrue(self.desk.history.path.is_relative_to(self.folder), "Tests must never use the real History")
        self.addCleanup(self.close)
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window.show()
        if self.scan:
            self.wait(self.settled)

    def before(self):
        """Change the pretend PC before the window opens."""

    def close(self):
        self.wait(lambda: not self.desk.writing)
        self.window.close()
        self.desk.jobs.engine.shutdown(wait=True)
        self.desk.jobs.pool.shutdown(wait=True)
        self.qt.processEvents()

    def settled(self):
        return self.desk.ready and self.desk.plan and not self.desk.writing

    def wait(self, condition, seconds=20):
        end = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > end:
                self.fail("Timed out waiting")
            self.qt.processEvents()
            time.sleep(0.002)
        for _ in range(3):
            self.qt.processEvents()

    def entry(self, key):
        return next(e for e in self.desk.entries for c in e.choices if key in c.setting.id)

    def row(self, listing, title):
        return next(r for r in listing.rows() if title in r.title)

    @property
    def stored(self):
        return engine.Journal(self.desk.history.path).rows
