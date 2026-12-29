"""The ready-made sets and the shared review screen, with a temporary journal and pretend Windows settings."""

import unittest
from unittest.mock import Mock

from window import WindowTest

import catalog
import profiles
from engine import control_key


class Presets(WindowTest):
    scan = False

    def setUp(self):
        super().setUp()
        self.items = catalog.catalog({})
        self.keys = {key for preset in profiles.PRESETS for key in preset.keys}

    def test_only_supported_unique_preset_controls(self):
        changes, _ = profiles.optimizations(self.items, [])
        ids = [s.id for s, _ in changes]
        current = {s.id for s in self.items if s.id in self.keys and self.world.read(s) == s.wanted(self.world.read(s))}
        self.assertEqual(set(ids), self.keys.intersection(s.id for s in self.items) - current)
        self.assertEqual(len(ids), len({control_key(s) for s, _ in changes}))
        self.assertTrue(all(s.mode == "registry" for s, _ in changes))
        self.assertTrue(profiles.RECOMMENDED <= self.keys)
        self.assertNotIn("HistoricalCaptureEnabled", profiles.RECOMMENDED)
        self.assertNotIn("extra:focus-lock-screen-calls-off", profiles.RECOMMENDED)

    def test_skip_unreadable_and_current_values(self):
        active = next(s for s in self.items if s.id == "AutoGameModeEnabled")
        current = next(s for s in self.items if s.id == "EnableTransparency")
        active.read = Mock(side_effect=PermissionError("blocked"))
        current.read = Mock(return_value=current.target)
        changes, notes = profiles.optimizations([active, current], [])
        self.assertFalse(changes)
        self.assertTrue(any("blocked" in line for line in notes))
        self.assertTrue(any("Already set" in line for line in notes))


class Together(WindowTest):
    """All presets in one review: what was "Run all optimizations" in the earlier interface."""

    def open(self):
        self.page = self.window.goto("Tweaks", "sets")
        self.page.act("every", "every")
        self.wait(lambda: self.page.flow and self.page.stack.currentWidget() is self.page.flow)
        return self.page.flow

    def finish(self, flow):
        flow.apply()
        self.wait(lambda: flow.stack.currentIndex() == 2 and self.settled())

    def test_default_run_applies_only_recommended_changes(self):
        flow = self.open()
        expected = {c.setting.id for _, c in flow.chosen()}
        self.assertTrue(expected and expected <= profiles.RECOMMENDED)
        self.assertGreater(len(flow.offers), len(expected))
        self.finish(flow)
        self.assertEqual({r["id"] for r in self.stored}, expected)
        self.assertNotIn("HistoricalCaptureEnabled", expected)

    def test_select_all_restore_and_keep_tray(self):
        picked = self.entry("driver:base:limit")
        self.assertTrue(self.page_pick(picked))
        flow = self.open()
        for e, _, _ in flow.offers:
            flow.tick(e.key, False)
        self.assertFalse(flow.go.isEnabled())
        for e, _, _ in flow.offers:
            flow.tick(e.key, True)
        self.assertTrue(flow.go.isEnabled())
        before = {c.setting.id: c.before for _, c in flow.chosen()}
        self.finish(flow)
        self.assertIn(picked.key, self.page.selected)
        rows = self.stored
        self.assertEqual({r["id"] for r in rows}, set(before))
        self.assertEqual(len({r["batch"] for r in rows}), 1)
        self.assertTrue(all(r["state"] == "applied" for r in rows))
        flow.undo_all()
        self.wait(lambda: flow.stack.currentIndex() == 2 and self.settled())
        self.assertTrue(all(r["state"] == "restored" for r in self.stored))
        now = {s.id: self.world.read(s) for s in catalog.catalog({}) if s.id in before}
        self.assertEqual(now, before)

    def page_pick(self, entry):
        return self.window.goto("Tweaks").pick(entry, entry.choices[0])

    def test_cancel_writes_nothing(self):
        flow = self.open()
        flow.leave()
        self.assertEqual(self.page.stack.currentIndex(), 0)
        self.assertFalse(self.stored)

    def test_changed_during_review_skips_only_stale_item(self):
        flow = self.open()
        stale = flow.chosen()[-1][1]
        expected = {c.setting.id for _, c in flow.chosen()} - {stale.setting.id}
        self.world.registry[self.world.where(stale.setting)] = [4, 73]
        self.finish(flow)
        self.assertEqual({r["id"] for r in self.stored}, expected)
        self.assertEqual(self.world.read(stale.setting), [4, 73])
        blocked = [r for r in flow.done_list.rows() if r.meta and r.meta[0][0] == "Changed by something else"]
        self.assertEqual(len(blocked), 1)
        self.assertIn("while you were looking", blocked[0].body)

    def test_a_change_in_progress_blocks_review(self):
        flow = self.open()
        self.desk.writing = True
        try:
            flow.total()
            self.assertFalse(flow.go.isEnabled())
            flow.apply()
            self.assertEqual(flow.stack.currentIndex(), 0)
            self.assertFalse(self.stored)
        finally:
            self.desk.writing = False

    def test_unverified_history_blocks_the_same_setting(self):
        flow = self.open()
        choice = flow.chosen()[0][1]
        self.world.refuse[choice.setting.id] = "Access is denied."
        self.finish(flow)
        self.world.refuse.clear()
        states = {r["id"]: r["state"] for r in self.stored}
        self.assertNotIn(states.get(choice.setting.id), ("applied", "restored"))


if __name__ == "__main__":
    unittest.main()

