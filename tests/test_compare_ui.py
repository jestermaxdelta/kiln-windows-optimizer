"""Native, hidden comparison UI checks. Only temporary files and simulated preferences."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPushButton

import app
from engine import Journal, Setting


class CompareUI(unittest.TestCase):
    def test_bad_recording_batch_and_conflict(self):
        qt = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            saved = Path(tmp) / "samples.json"
            saved.write_text("{")
            journal = Journal(Path(tmp) / "history.json")
            state = {}
            with (
                patch.object(app, "SAVED", saved),
                patch.object(app, "Journal", return_value=journal),
                patch.object(app, "notify", return_value=True),
                patch.object(app.Workbench, "refresh"),
                patch.object(Setting, "read", lambda s: state.get(s.id)),
                patch.object(Setting, "write", lambda s, value: state.update({s.id: value})),
            ):
                window = app.Workbench()
                try:
                    window.timer.stop()
                    window.poll.stop()
                    window.goto("History")
                    self.assertEqual(saved.read_text(), "{")
                    window.goto("Compare")
                    window.record("A")
                    for _ in range(30):
                        window.tick()
                    self.assertEqual(next(Path(tmp).glob("samples-damaged-*")).read_text(), "{")
                    items = [s for s in window.items if s.id in {"AutoGameModeEnabled", "HistoricalCaptureEnabled"}]
                    self.assertEqual(len(items), 2)
                    for s in items:
                        window.stage(s, None)
                    window.review()
                    window.record("B")
                    for _ in range(30):
                        window.tick()
                    buttons = window.scroll.widget().findChildren(QPushButton)
                    next(b for b in buttons if b.text() == "Open compared batch in History").click()
                    self.assertEqual(window.active, "History")
                    self.assertEqual(window.history_batch, journal.rows[0]["batch"])
                    state[items[0].id] = [4, 73]
                    before = state.copy()
                    window.restore_batch(journal.rows)
                    self.assertEqual(state, before)
                    self.assertTrue(all(r["state"] == "applied" for r in journal.rows))
                finally:
                    window.close()
                    qt.processEvents()
