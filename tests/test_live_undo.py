"""Undo is only done when the stored value and what Windows uses right now are both back. Fake state only."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import desktop
import engine
import netlab
import power_tuning
import tuning


class Desktop(unittest.TestCase):
    """Each setting that lives in the registry and in the running session."""

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.journal = engine.Journal(Path(folder) / "changes.json")
        self.stored, self.live, self.stuck = None, 0, False
        self.enterContext(patch("engine.registry", lambda *where: self.stored))
        self.enterContext(patch("engine.reg.CreateKeyEx"))
        self.enterContext(patch("engine.reg.SetValueEx", self.save))
        self.enterContext(patch("engine.reg.DeleteValue", lambda *a: self.save(None, None, None, None, None)))
        self.enterContext(patch("desktop.spi", self.spi))
        self.enterContext(patch("desktop.c.windll.user32.SendMessageTimeoutW"))

    def save(self, handle, name, _, kind, data):
        self.stored = None if kind is None else [kind, data]

    def spi(self, action, size, pointer):
        for get, put, count, index, _ in desktop.FIELDS.values():
            if action == get:
                pointer[index] = self.live
                return
            if action == put:
                if self.stuck:
                    raise OSError("Windows could not access this desktop preference.")
                self.live = pointer[index] if count > 1 else (pointer.value or 0) if put == 0x201D else size
                return
        self.fail(action)

    def applied(self, key, before):
        """A change that is in place, as (setting, row)."""
        mask = desktop.FIELDS[key][-1]
        before_live = 400 if key == "MenuShowDelay" else mask or 2
        after = [1, "120"] if key == "MenuShowDelay" else [4, 0] if "wheel" in key or "window-scroll" in key else [1, "0"]
        setting = engine.Setting(key, "Test", key, "", "", "", "registry", ("fake", "name"), after)
        self.stored = before if before == "missing" else [after[0], before_live if after[0] == 4 else str(before_live)]
        if before == "missing":
            self.stored = None
        self.live, self.stuck = before_live, False
        with patch.object(setting, "wanted", lambda value: after):
            row = self.journal.apply(setting, self.stored)
        self.assertEqual(self.live, desktop.field(key, after))
        return setting, row, before_live

    def test_a_retry_never_reports_a_half_done_undo(self):
        for key in desktop.FIELDS:
            with self.subTest(key):
                setting, row, original = self.applied(key, "present")
                self.stuck = True
                with self.assertRaises(OSError):
                    self.journal.undo(setting, row)
                self.assertEqual(self.stored, row["before"], "The registry half went back")
                self.assertNotEqual(self.live, original)
                with self.assertRaises((OSError, ValueError)):  # Pressed again while it still does not work
                    self.journal.undo(setting, row)
                self.assertEqual(row["state"], "applied")
                with self.assertRaises(ValueError):
                    self.journal.reconcile(setting, row)
                self.stuck = False
                self.journal.undo(setting, row)
                self.assertEqual((row["state"], self.live), ("restored", original))

    def test_a_value_that_was_missing(self):
        key = "extra:input-inactive-window-scroll-off"
        setting, row, original = self.applied(key, "missing")
        self.stuck = True
        with self.assertRaises(OSError):
            self.journal.undo(setting, row)
        self.assertIsNone(self.stored)
        with self.assertRaises((OSError, ValueError)):
            self.journal.undo(setting, row)
        self.assertEqual(row["state"], "applied")
        self.stuck = False
        self.journal.undo(setting, row)
        self.assertEqual((row["state"], self.live, self.stored), ("restored", original, None))

    def test_a_live_value_somebody_else_chose_is_not_overwritten(self):
        setting, row, _ = self.applied("MenuShowDelay", "present")
        self.stored, self.live = row["before"], 250
        with self.assertRaises(ValueError):
            self.journal.undo(setting, row)
        self.assertEqual((row["state"], self.live), ("applied", 250))

    def test_signing_in_again_finishes_it(self):
        """Windows loads the stored value at sign-in, also when the session had used another one before."""
        setting, row, original = self.applied("MenuShowDelay", "present")
        row["live_before"] = 300
        self.stored, self.live = row["before"], original
        self.journal.undo(setting, row)
        self.assertEqual((row["state"], self.live), ("restored", original))


class PowerPlan(unittest.TestCase):
    """The value is stored first, then the plan is applied again. Only the second step makes it work."""

    PLAN = tuning.BALANCED

    def settings(self):
        return power_tuning.PowerSetting(self.PLAN, "epp", "AC", 0), tuning.Index(self.PLAN, "parking")

    def test_a_retry_applies_the_plan_again(self):
        for setting in self.settings():
            with self.subTest(setting.id), tempfile.TemporaryDirectory() as folder:
                journal = engine.Journal(Path(folder) / "changes.json")
                stored, live, broken = [50], [50], [False]

                def activate(*_, stored=stored, live=live, broken=broken):
                    if broken[0]:
                        return 5
                    live[0] = stored[0]
                    return 0

                with (
                    patch.object(power_tuning, "_power") as api,
                    patch.object(power_tuning, "_require_active"),
                    patch.object(power_tuning, "_read", lambda *_, stored=stored: stored[0]),
                    patch.object(power_tuning, "_write", lambda plan, control, source, value, stored=stored: stored.__setitem__(0, value)),
                    patch.object(power_tuning, "_available", return_value=(0, range(101))),
                    patch.object(power_tuning, "_capabilities"),
                    patch.object(setting, "ready"),
                    patch.object(setting, "eligible", return_value=True, create=True),
                    patch("machine.capabilities", return_value={}),
                ):
                    api.PowerSettingAccessCheck.return_value = 0
                    api.PowerSetActiveScheme.side_effect = activate
                    row = journal.apply(setting, 50)
                    self.assertEqual(live, stored)
                    broken[0] = True
                    for _ in range(2):  # The second press used to say "restored"
                        with self.assertRaises(OSError):
                            journal.undo(setting, row)
                        self.assertEqual((row["state"], stored[0]), ("applied", 50))
                        self.assertNotEqual(live, stored)
                    with self.assertRaises(ValueError):
                        journal.reconcile(setting, row)
                    broken[0] = False
                    journal.undo(setting, row)
                self.assertEqual((row["state"], live), ("restored", [50]))


class Dns(unittest.TestCase):
    """The saved server list can be back while the adapter still asks the other servers."""

    GUID = tuning.SAVER

    def start(self, before, after, info):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        journal = engine.Journal(Path(folder) / "changes.json")
        setting = netlab.Resolver(self.GUID, "Automatic" if not after else after[0])
        setting.target = after
        row = dict(id=setting.id, uid="1" * 32, title="DNS", when=1, before=before, after=after, state="applied", version=2)
        journal.insert(row)
        self.enterContext(patch("netlab.adapter", lambda: dict(guid=self.GUID, physical=True, managed=False, **info)))
        self.enterContext(patch("netlab.time.sleep"))
        self.scripts = []
        self.enterContext(patch("netlab.execute_reviewed", lambda item, script: self.scripts.append(script)))
        return journal, setting, row

    def test_a_static_list_that_is_not_in_use(self):
        info = dict(static=["192.0.2.1"], servers=["1.1.1.1"])
        journal, setting, row = self.start(["192.0.2.1"], ["1.1.1.1"], info)
        with self.assertRaises(ValueError):
            journal.undo(setting, row)
        self.assertEqual((row["state"], len(self.scripts)), ("applied", 1))
        with self.assertRaises(ValueError):
            journal.reconcile(setting, row)
        info["servers"] = ["192.0.2.1"]
        journal.undo(setting, row)
        self.assertEqual((row["state"], len(self.scripts)), ("restored", 1), "Nothing is written when both halves are back")

    def test_automatic_is_requested_again(self):
        info = dict(static=[], servers=["1.1.1.1"])
        journal, setting, row = self.start([], ["1.1.1.1"], info)
        with self.assertRaises(ValueError):
            journal.reconcile(setting, row)
        journal.undo(setting, row)
        self.assertEqual((row["state"], len(self.scripts)), ("restored", 1))
        self.assertIn("-ResetServerAddresses", self.scripts[0])

    def test_an_adapter_without_a_connection(self):
        """Nothing is live there. The saved list is used as soon as it connects."""
        journal, setting, row = self.start([], ["1.1.1.1"], {})
        with patch("netlab.adapter", side_effect=ValueError("offline")), patch("netlab.powershell", return_value=""):
            journal.undo(setting, row)
        self.assertEqual((row["state"], self.scripts), ("restored", []))


if __name__ == "__main__":
    unittest.main()
