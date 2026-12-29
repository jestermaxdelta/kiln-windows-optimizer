"""The ready-made sets and the shared review screen, with a temporary journal and pretend Windows settings."""

import json
import unittest
from unittest.mock import patch

from window import WindowTest

import catalog
import engine
import profiles
from engine import control_key


class Presets(WindowTest):
    def prepare(self, keys):
        self.desk.replan()
        self.wait(self.settled)
        return profiles.prepare(keys, self.desk.plan)

    def test_only_supported_unique_preset_controls(self):
        choices, notes = self.prepare(profiles.EVERY)
        ids = [c.setting.id for c in choices]
        self.assertLessEqual(set(ids), set(profiles.EVERY))
        self.assertEqual(len(ids), len({control_key(c.setting) for c in choices}))
        self.assertEqual(len(ids) + len(notes), len(profiles.EVERY))
        self.assertTrue(all(c.setting.mode == "registry" for c in choices))
        self.assertTrue(set(profiles.EVERY) >= profiles.RECOMMENDED)
        self.assertNotIn("HistoricalCaptureEnabled", profiles.RECOMMENDED)
        self.assertNotIn("extra:focus-lock-screen-calls-off", profiles.RECOMMENDED)

    def test_skip_unreadable_and_current_values(self):
        read = self.world.read

        def broken(setting):
            if setting.id == "AutoGameModeEnabled":
                raise PermissionError("no access")
            return setting.target if setting.id == "EnableTransparency" else read(setting)

        with patch.object(engine.Setting, "read", broken):
            choices, notes = self.prepare(["AutoGameModeEnabled", "EnableTransparency", "made-up"])
        self.assertFalse(choices)
        self.assertEqual([(kind, why) for kind, _, why in notes], [("blocked", "no access"), ("blocked", "Already set."), ("unknown", "")])

    def test_every_shipped_set_holds_known_settings(self):
        """A typo in a set would only show up as "skipped" on screen."""
        _, notes = self.prepare(profiles.EVERY)
        self.assertEqual([n for n in notes if n[0] == "unknown"], [])

    def test_a_set_cannot_skip_the_checks_for_this_pc(self):
        """Four settings the plan refuses here. A set or a file must refuse them for the same reason."""
        registry = self.world.registry
        del registry["Software\\Microsoft\\GameBar", "AutoGameModeEnabled"]
        registry[engine.CV + "\\GameDVR", "HistoricalCaptureEnabled"] = [4, 0]
        registry["Control Panel\\Desktop", "MenuShowDelay"] = [1, "20"]
        keys = ["AutoGameModeEnabled", "HistoricalCaptureEnabled", "MenuShowDelay", "extra:input-touchpad-off-with-mouse"]
        self.desk.replan()
        self.wait(self.settled)
        before = dict(registry)
        file = self.folder / "set.json"
        file.write_text(json.dumps({"format": "kiln.settings.1", "settings": [*keys, "DragFullWindows"]}))
        page = self.window.goto("Tweaks", "sets")
        with patch("ui.ask.open_file", return_value=str(file)):
            page.act("import", "import")
        self.assertEqual([e.key for e, *_ in page.flow.offers], [self.entry("DragFullWindows").key])
        self.assertIn("Left out on this PC", page.flow.note.text.text())
        page.flow.apply()
        self.wait(lambda: page.flow.stack.currentIndex() == 2 and self.settled())
        changed = {k for k in registry if registry[k] != before.get(k)}
        self.assertEqual(changed, {("Control Panel\\Desktop", "DragFullWindows")})

    def test_a_set_uses_the_reviewed_choice(self):
        """Same setting object, so tier and "needs a restart" are what Home shows as well."""
        (choice,), _ = self.prepare(["AutoGameModeEnabled"])
        self.assertIs(choice, next(c for c in self.desk.plan.choices if c.setting.id == "AutoGameModeEnabled"))
        self.assertEqual(choice.setting.activation, "relaunch")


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
        self.world.late[choice.setting.id] = "The device stopped answering."
        self.finish(flow)
        self.world.late.clear()
        self.assertEqual({r["id"]: r["state"] for r in self.stored}[choice.setting.id], "pending")
        with self.assertRaisesRegex(ValueError, "pending change"):
            self.desk.history.available(choice.setting)

    def test_a_refused_change_can_be_tried_again(self):
        flow = self.open()
        choice = flow.chosen()[0][1]
        self.world.refuse[choice.setting.id] = "Access is denied."
        self.finish(flow)
        self.world.refuse.clear()
        self.assertEqual({r["id"]: r["state"] for r in self.stored}[choice.setting.id], "restored")
        self.desk.history.available(choice.setting)


if __name__ == "__main__":
    unittest.main()

