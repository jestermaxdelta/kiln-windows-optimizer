import ctypes as ct
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID

import engine
import power_tuning as power

PLAN = "abcd0001-1234-5678-abcd-123456789abc"
OTHER = "abcd0002-1234-5678-abcd-123456789abc"


def guid(buffer):
    return str(UUID(bytes_le=bytes(buffer)))


def value_at(pointer, value):
    ct.cast(pointer, ct.POINTER(ct.c_uint32))[0] = value
    return 0


class PowerModeTests(unittest.TestCase):
    def test_a_game_session_owns_the_power_mode(self):
        """Tweaks must not change the mode that Game Boost still has to put back. The setter is a fake."""
        import boost
        import tuning

        mode, calls = tuning.Overlay(), []
        with (
            patch.object(tuning.Overlay, "read", return_value=boost.BEST_PERFORMANCE),
            patch.object(tuning.power, "_power", SimpleNamespace(PowerSetUserConfiguredACPowerMode=lambda v: calls.append(v) or 0)),
        ):
            boost._power_held.set()
            try:
                with self.assertRaisesRegex(ValueError, "Stop the boost"):
                    mode.write_checked("00000000-0000-0000-0000-000000000000", boost.BEST_PERFORMANCE)
                self.assertEqual(calls, [])
            finally:
                boost._power_held.clear()
            mode.write_checked("00000000-0000-0000-0000-000000000000", boost.BEST_PERFORMANCE)
        self.assertEqual(len(calls), 1)


class PowerTests(unittest.TestCase):
    def setUp(self):
        # Replace the DLL itself so no test can read or mutate real power settings.
        self.api = self.enterContext(patch.object(power, "_power"))
        self.active = self.enterContext(patch.object(power, "_active", return_value=PLAN))
        self.caps = power._Capabilities()
        self.caps.battery = self.caps.s1_to_s3[2] = self.caps.s4 = self.caps.hiber_file = 1
        self.caps.hiber_type = 2
        self.enterContext(patch.object(power, "_capabilities", return_value=self.caps))
        self.api.PowerSettingAccessCheck.return_value = 0
        self.api.PowerSetActiveScheme.return_value = 0
        self.api.PowerReadValueMin.side_effect = lambda *args: value_at(args[-1], 0)
        self.api.PowerReadValueMax.side_effect = lambda _, group, key, out: value_at(
            out, 100 if guid(group) == power._CPU else 0xFFFFFFFF
        )
        self.api.PowerReadValueIncrement.side_effect = lambda *args: value_at(args[-1], 1)
        self.values = {}
        for source in ("AC", "DC"):
            self.values[source, power._AUTONOMOUS] = 1
            self.values[source, power._STANDBY] = 1
            for code, index in dict(min=7, max=97, epp=33, display=0, sleep=930, hibernate=7200).items():
                self.values[source, power._CONTROLS[code].guid] = index

        def read(source, plan, key, out):
            self.assertEqual(guid(plan), PLAN)
            if (source, guid(key)) not in self.values:
                return 2
            return value_at(out, self.values[source, guid(key)])

        def write(source, plan, key, value):
            self.assertEqual(guid(plan), PLAN)
            self.values[source, guid(key)] = value.value
            return 0

        self.api.PowerReadACValueIndex.side_effect = lambda _, p, g, k, v: read("AC", p, k, v)
        self.api.PowerReadDCValueIndex.side_effect = lambda _, p, g, k, v: read("DC", p, k, v)
        self.api.PowerWriteACValueIndex.side_effect = lambda _, p, g, k, v: write("AC", p, k, v)
        self.api.PowerWriteDCValueIndex.side_effect = lambda _, p, g, k, v: write("DC", p, k, v)
        path = Mock()
        path.exists.return_value = False
        self.journal = engine.Journal(path)
        self.journal.save = Mock()

    def assert_no_writes(self):
        self.api.PowerWriteACValueIndex.assert_not_called()
        self.api.PowerWriteDCValueIndex.assert_not_called()
        self.api.PowerSetActiveScheme.assert_not_called()

    def test_discovery_and_stable_ids(self):
        items = power.discover()
        self.assertEqual(len(items), len({s.id for s in items}))
        self.assertEqual(len({s.where for s in items}), 12)
        for s in items:
            self.assertIsInstance(s, engine.Setting)
            self.assertEqual((s.mode, s.group), ("power", "Processor & RAM"))
            self.assertEqual(power.resolve(s.id), s)
            self.assertIn(PLAN, s.location())
            self.assertEqual(s.wanted(s.read()), s.target)
            s.ready()
        self.assert_no_writes()

    def test_journal_restores_custom_indices_and_never(self):
        for key in ("min:AC:5", "max:DC:75", "display:DC:180", "sleep:AC:1800", "epp:AC:50"):
            with self.subTest(key=key):
                s = power.resolve(f"power:{PLAN}:{key}")
                original = self.values.copy()
                self.journal.apply(s, s.read())
                self.assertEqual(s.read(), s.target)
                self.assertEqual(guid(self.api.PowerSetActiveScheme.call_args.args[1]), PLAN)
                row = self.journal.rows[0]
                self.journal.undo(power.resolve(row["id"]), row)
                self.assertEqual(self.values, original)
                self.assertEqual(row["state"], "restored")
        self.assertEqual(self.api.PowerWriteDCValueIndex.call_count, 4)
        self.assertEqual(self.api.PowerWriteACValueIndex.call_count, 6)

    def test_history_recognizes_conflicting_choices_and_inactive_plans(self):
        first = engine.resolve(f"power:{PLAN}:min:AC:5", [])
        second = engine.resolve(f"power:{PLAN}:min:AC:15", [])
        self.journal.apply(first, first.read())
        older = self.journal.rows[0]
        self.journal.apply(second, second.read())
        with self.assertRaisesRegex(ValueError, "newer"):
            self.journal.undo(first, older)
        self.active.return_value = OTHER
        newest = self.journal.rows[0]
        with self.assertRaisesRegex(ValueError, "inactive"):
            self.journal.undo(engine.resolve(newest["id"], []), newest)
        self.assertEqual(self.api.PowerWriteACValueIndex.call_count, 2)
        self.active.return_value = PLAN
        self.journal.undo(second, newest)
        self.journal.undo(first, older)
        self.assertEqual(first.read(), 7)

    def test_undo_cannot_break_new_cpu_limit(self):
        self.values["AC", power._CONTROLS["min"].guid] = 95
        s = power.resolve(f"power:{PLAN}:min:AC:5")
        self.journal.apply(s, 95)
        self.values["AC", power._CONTROLS["max"].guid] = 85
        with self.assertRaisesRegex(ValueError, "CPU state"):
            self.journal.undo(s, self.journal.rows[0])
        self.assertEqual(s.read(), 5)
        self.api.PowerWriteACValueIndex.assert_called_once()

    def test_no_battery_or_sleep(self):
        self.caps.battery = self.caps.s1_to_s3[2] = 0
        self.assertEqual(
            {s.where[1:] for s in power.discover()},
            {(c, "AC") for c in ("min", "max", "display", "epp")},
        )
        self.caps.modern_standby = 1
        codes = {s.where[1] for s in power.discover()}
        self.assertIn("sleep", codes)
        self.assertNotIn("hibernate", codes)
        with self.assertRaisesRegex(ValueError, "battery"):
            power.resolve(f"power:{PLAN}:max:DC:75").write(75)
        self.assert_no_writes()

    def test_missing_and_disabled_options(self):
        del self.values["AC", power._CONTROLS["display"].guid]
        self.values["DC", power._STANDBY] = 0
        self.values["AC", power._AUTONOMOUS] = 0
        available = {s.where[1:] for s in power.discover()}
        for option in (("display", "AC"), ("sleep", "DC"), ("hibernate", "DC"), ("epp", "AC")):
            self.assertNotIn(option, available)
        self.assertIn(("display", "DC"), available)
        self.assertIn(("epp", "DC"), available)
        with self.assertRaises(OSError):
            power.resolve(f"power:{PLAN}:display:AC:600").write(600)
        self.assert_no_writes()

    def test_policy_override_and_invalid_ranges(self):
        s = power.resolve(f"power:{PLAN}:min:AC:5")
        self.api.PowerSettingAccessCheck.return_value = 1260
        self.assertEqual(power.discover(), [])
        with self.assertRaises(OSError):
            s.write(5)
        self.api.PowerSettingAccessCheck.return_value = 0
        self.api.PowerReadValueIncrement.side_effect = lambda *args: value_at(args[-1], 0)
        self.assertEqual(power.discover(), [])
        self.api.PowerReadValueIncrement.side_effect = lambda *args: value_at(args[-1], 7)
        self.values["AC", power._CONTROLS["max"].guid] = 98
        with self.assertRaises(ValueError):
            s.ready()
        self.assert_no_writes()

    def test_conflicting_cpu_bounds(self):
        self.values["AC", power._CONTROLS["min"].guid] = 95
        s = power.resolve(f"power:{PLAN}:max:AC:85")
        self.assertNotIn(s, power.discover())
        with self.assertRaises(ValueError):
            s.write(85)
        self.values["AC", power._CONTROLS["min"].guid] = 7
        self.values["AC", power._CONTROLS["max"].guid] = 10
        with self.assertRaises(ValueError):
            power.resolve(f"power:{PLAN}:min:AC:15").ready()
        self.assert_no_writes()

    def test_refuse_inactive_scheme_and_refresh_race(self):
        self.active.return_value = OTHER
        key = f"power:{PLAN}:min:AC:5"
        s = power.resolve(key)
        self.assertEqual(s.id, key)
        for action in (s.read, s.ready, lambda: s.write(5)):
            with self.assertRaisesRegex(ValueError, "inactive"):
                action()
        self.active.side_effect = [PLAN, OTHER]
        self.assertEqual(power.discover(), [])
        self.assert_no_writes()

    def test_no_reactivation_after_plan_switch(self):
        s = power.resolve(f"power:{PLAN}:min:AC:5")
        self.active.side_effect = [PLAN, PLAN, OTHER]
        with self.assertRaisesRegex(ValueError, "inactive"):
            s.write(5)
        self.api.PowerWriteACValueIndex.assert_called_once()
        self.api.PowerSetActiveScheme.assert_not_called()

    def test_failed_verification_leaves_pending(self):
        """Windows stored a third value, so the change stays open. A write it ignored leaves nothing to undo."""
        guid = power._CONTROLS["min"].guid
        s = power.resolve(f"power:{PLAN}:min:AC:5")
        for stored, state in ((9, "pending"), (None, "restored")):
            self.journal.rows.clear()
            self.values["AC", guid] = 7

            def write(*_, stored=stored):
                self.values["AC", guid] = stored or 7
                return 0

            self.api.PowerWriteACValueIndex.side_effect = write
            self.api.PowerSetActiveScheme.reset_mock()
            with self.assertRaisesRegex(ValueError, "verification"):
                self.journal.apply(s, 7)
            row = self.journal.rows[0]
            self.assertEqual((row["state"], row["verification"]), (state, "failed"))
        self.api.PowerWriteACValueIndex.side_effect = None
        self.api.PowerWriteACValueIndex.return_value = 5
        with self.assertRaises(OSError):
            s.write(5)
        self.assertEqual(self.api.PowerSetActiveScheme.call_count, 1)

    def test_activation_failure_leaves_restorable_entry(self):
        s = power.resolve(f"power:{PLAN}:max:DC:90")
        self.api.PowerSetActiveScheme.return_value = 5
        with self.assertRaises(OSError):
            self.journal.apply(s, 97)
        row = self.journal.rows[0]
        self.assertEqual(row["state"], "pending")
        self.assertEqual(s.read(), 90)
        self.api.PowerSetActiveScheme.return_value = 0
        self.journal.undo(s, row)
        self.assertEqual(s.read(), 97)

    def test_reject_malformed_or_unlisted_choices(self):
        for suffix in (
            "min:AC:99",
            "max:DC:0",
            "min:DC:05",
            "min:AC:5\n",
            "min:ac:5",
            "min:AC:5:6",
            "unknown:DC:5",
            "display:AC:180",
            "min:AC:" + "1" * 5000,
        ):
            self.assertIsNone(power.resolve(f"power:{PLAN}:{suffix}"))
        self.assertIsNone(power.resolve("power:SCHEME_CURRENT:min:AC:5"))
        self.assertIsNone(power.resolve(None))
        s = power.resolve(f"power:{PLAN}:min:AC:5")
        for value in (None, "5", True, 5.0, -1, 101, 1 << 32, 12):
            with self.assertRaises(ValueError):
                s.write(value)
        for value in (None, True, 101):
            with self.assertRaises(ValueError):
                s.wanted(value)
        s.where = (PLAN, "min", "DC")
        with self.assertRaisesRegex(ValueError, "target"):
            s.write(5)
        self.assert_no_writes()

    def test_display_units(self):
        s = power.resolve(f"power:{PLAN}:display:DC:180")
        self.assertEqual(s.describe(0), "Never")
        self.assertEqual(s.describe(180), "3 min")
        self.assertEqual(s.describe(61), "61 sec")
