"""The everyday comparison and History, on a pretend PC. Only temporary files are written."""

import unittest
from unittest.mock import patch

from window import WindowTest

import demo
import engine


class CompareUI(WindowTest):
    def before(self):
        (self.folder / "samples.json").write_text("{")

    def record(self, page, key):
        page.act("rec" + key, key)
        for _ in range(30):
            page.tick()

    def test_bad_recording_batch_and_conflict(self):
        results = self.window.goto("Results")
        saved = self.folder / "samples.json"
        self.window.goto("Results", "history")
        self.assertEqual(saved.read_text(), "{")
        self.window.goto("Results", "work")
        page = results.parts["work"]
        self.assertIn("could not be opened", page.notice.text.text())
        page.workload.setText("Render scene")
        self.record(page, "A")
        self.assertEqual(next(self.folder.glob("samples-damaged-*")).read_text(), "{")

        keys = ("AutoGameModeEnabled", "HistoricalCaptureEnabled")
        choices = [self.entry(k).choices[0] for k in keys]
        done = []
        self.desk.apply(choices, None, lambda results, error: done.append(error))
        self.wait(lambda: done and self.settled())
        self.assertEqual(done, [""])
        self.record(page, "B")
        header = next(r for r in page.list.rows() if r.key == "head:load")
        self.assertEqual(header.actions[0], ("batch", "Open these changes"))
        page.act("head:load", "batch")
        history = results.parts["history"]
        self.assertIs(results.stack.currentWidget(), history)
        batch = self.desk.history.rows[0]["batch"]
        self.assertEqual(history.batch, batch)
        self.assertEqual({r.key for r in history.list.rows()} & {r["uid"] for r in self.desk.history.rows}, {r["uid"] for r in self.desk.history.rows})

        # Another program changes one of them. Undo must leave that newer value alone and say what to do.
        setting = choices[0].setting
        self.world.registry[self.world.where(setting)] = [4, 73]
        history.start(batch=batch)
        self.wait(self.settled)
        self.assertEqual(self.world.read(setting), [4, 73])
        states = {r["id"]: r["state"] for r in self.stored}
        self.assertNotEqual(states[setting.id], "restored")
        text = history.notice.text.text()
        self.assertIn("was not undone", text)
        self.assertIn("left the newer value alone", text)

    def test_reports_can_be_saved(self):
        self.window.goto("Results", "work")
        page = self.window.pages["Results"].parts["work"]
        for key in "AB":
            self.record(page, key)
        for action, name, expected in (("report", "report.html", "A p95"), ("csv", "readings.csv", "Sample")):
            path = self.folder / name
            with patch("ui.ask.save_file", return_value=str(path)):
                page.act("head:load", action)
            self.assertIn(expected, path.read_text("utf-8-sig"))


class Leaks(unittest.TestCase):
    def test_the_pretend_pc_never_uses_the_real_history(self):
        import tempfile

        real = engine.HOME
        with tempfile.TemporaryDirectory() as folder, demo.pretend(folder):
            for journal in (engine.Journal(), engine.Journal.recover()):
                self.assertFalse(journal.path.is_relative_to(real))
        self.assertEqual(engine.Journal.__init__.__defaults__, (real / "changes.json",))
