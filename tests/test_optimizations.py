"""Exercise the Overview shortcut with a temporary journal and simulated Windows settings."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QPushButton

import app
import profiles
from engine import Journal, Setting, control_key


class Optimizations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.qt = QApplication.instance() or QApplication([])
        self.journal = Journal(Path(tmp.name) / "changes.json")
        self.state = {}
        self.enterContext(patch.object(app, "SAVED", Path(tmp.name) / "samples.json"))
        self.enterContext(patch.object(app, "Journal", return_value=self.journal))
        self.enterContext(patch.object(app.Workbench, "refresh"))
        self.enterContext(patch.object(Setting, "read", lambda s: self.state.get(s.id)))
        self.enterContext(patch.object(Setting, "write", lambda s, v: self.state.update({s.id: v})))
        self.notify = self.enterContext(patch.object(app, "notify", return_value=True))
        self.window = app.Workbench()
        self.addCleanup(self.qt.processEvents)
        self.addCleanup(self.window.close)
        self.window.timer.stop()
        self.window.poll.stop()
        self.items = self.window.items
        self.keys = {key for preset in profiles.PRESETS for key in preset.keys}

    def test_only_supported_unique_preset_controls(self):
        changes, _ = profiles.optimizations(self.items, [])
        ids = [s.id for s, _ in changes]
        self.assertEqual(set(ids), self.keys.intersection(s.id for s in self.items))
        self.assertEqual(len(ids), len({control_key(s) for s, _ in changes}))
        self.assertTrue(all(s.mode == "registry" for s, _ in changes))
        self.assertTrue(profiles.RECOMMENDED <= self.keys)
        self.assertNotIn("HistoricalCaptureEnabled", profiles.RECOMMENDED)
        self.assertNotIn("extra:focus-lock-screen-calls-off", profiles.RECOMMENDED)

    def test_select_all_restore_and_keep_tray(self):
        staged = next(s for s in self.items if s.id == "MinAnimate")
        self.window.stage(staged, None)
        original = self.window.pending.copy()
        available = self.keys.intersection(s.id for s in self.items) - {staged.id}
        self.state["AutoGameModeEnabled"] = [4, 0]

        def select(dialog):
            buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
            checks = dialog.findChildren(QCheckBox)
            count = len(available & profiles.RECOMMENDED)
            review = buttons[f"Review changes ({count})"]
            buttons["Select all"].click()
            self.assertTrue(all(c.isChecked() for c in checks))
            buttons["Recommended only"].click()
            self.assertEqual(sum(c.isChecked() for c in checks), count)
            for check in checks:
                check.setChecked(False)
            self.assertFalse(review.isEnabled())
            buttons["Select all"].click()
            self.assertTrue(review.isEnabled())
            return 1

        with patch.object(QDialog, "exec", select):
            self.window.run_optimizations()
        self.assertEqual(self.window.pending, original)
        self.assertEqual(set(self.state), available)
        self.assertEqual(len(self.journal.rows), len(available))
        self.assertEqual(len({row["batch"] for row in self.journal.rows}), 1)
        self.assertTrue(all(row["state"] == "applied" for row in self.journal.rows))
        with patch.object(QDialog, "exec", return_value=0) as show:
            self.window.run_optimizations()
            show.assert_not_called()
        self.assertIn("No additional optimizations", self.notify.call_args.args[1])
        self.window.restore_batch(self.journal.rows)
        self.assertTrue(all(row["state"] == "restored" for row in self.journal.rows))
        restored = {k: v for k, v in self.state.items() if v is not None}
        self.assertEqual(restored, {"AutoGameModeEnabled": [4, 0]})

    def test_default_run_applies_only_recommended_changes(self):
        with patch.object(QDialog, "exec", return_value=1):
            self.window.run_optimizations()
        self.assertEqual(set(self.state), profiles.RECOMMENDED.intersection(s.id for s in self.items))
        self.assertNotIn("HistoricalCaptureEnabled", self.state)
        self.assertFalse(self.window.pending)

    def test_cancel_at_either_step_and_block_unverified_history(self):
        buttons = self.window.scroll.widget().findChildren(QPushButton)
        with patch.object(QDialog, "exec", return_value=0):
            next(b for b in buttons if b.text() == "Run all optimizations").click()
        self.notify.assert_not_called()
        self.notify.return_value = False
        with patch.object(QDialog, "exec", return_value=1) as show:
            self.window.run_optimizations()
            self.assertEqual(self.notify.call_args.args[0], "Review changes")
            self.assertEqual(self.journal.rows, [])
            self.journal.rows.append({"state": "pending"})
            self.window.run_optimizations()
            show.assert_called_once()
        self.assertFalse(self.state)

    def test_changed_during_review_aborts_before_writes(self):
        changes, _ = profiles.optimizations(self.items, [])
        stale = changes[-1][0]
        self.state[stale.id] = stale.target
        self.window.review_changes(changes)
        self.assertIn("changed during review", self.notify.call_args.args[1])
        self.assertFalse(self.journal.rows)
        self.assertEqual(self.state, {stale.id: stale.target})

    def test_skip_unreadable_and_current_values(self):
        active = next(s for s in self.items if s.id == "AutoGameModeEnabled")
        current = next(s for s in self.items if s.id == "EnableTransparency")
        active.read = Mock(side_effect=PermissionError("blocked"))
        self.state[current.id] = current.target
        changes, notes = profiles.optimizations([active, current], [])
        self.assertFalse(changes)
        self.assertTrue(any("blocked" in line for line in notes))
        self.assertTrue(any("Already set" in line for line in notes))
