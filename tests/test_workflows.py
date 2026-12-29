import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import checkup
import debloat
import profiles
import removals
import senders
import workflows
from engine import Journal, Setting, control_key, reg, startup_item


def optional(index, kind="store"):
    return {
        "id": str(index),
        "package": "Microsoft.BingWeather",
        "kind": kind,
        "name": "Weather",
        "category": "News",
        "tier": "light",
        "reason": "optional",
        "version": "1.0",
        "removable": True,
        "location": "private",
    }


class Workflows(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.path = self.root / "profile.json"
        self.one = Setting(
            "one", "Windows", "Windows item", "", "", "", "registry", ("key", "Name"), [reg.REG_DWORD, 1]
        )
        self.two = Setting(
            "two", "Windows", "Second", "", "", "", "registry", ("key", "Name"), [reg.REG_DWORD, 0]
        )

    def test_only_portable_ids(self):
        private = startup_item("Private", "digest")
        sender = senders.make_item("com.squirrel.Discord.Discord")
        n = profiles.export_profile(self.path, [(self.one, None), (private, None), (sender, None)])
        self.assertEqual(n, 1)
        self.assertEqual(json.loads(self.path.read_text())["format"], "kiln.settings.1")
        self.assertEqual(profiles.import_profile(self.path), ["one"])
        self.assertNotIn("Private", self.path.read_text())

    def test_profiles_cannot_supply_registry_values(self):
        for data in (
            {"format": "other.settings.1", "settings": ["one"]},
            {"format": [], "settings": ["one"]},
            {"format": "kiln.settings.1", "settings": ["one"], "values": {"one": 3}},
            {"format": "kiln.settings.1", "settings": [["one"]]},
            {"format": "kiln.settings.1", "settings": ["one", "one"]},
        ):
            self.path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                profiles.import_profile(self.path)
        self.path.write_text("[" * 60000)
        with self.assertRaises(ValueError):
            profiles.import_profile(self.path)
        self.path.write_bytes(b" " * 65537)
        with self.assertRaises(ValueError):
            profiles.import_profile(self.path)

    def test_stage_ignores_unknown_and_current(self):
        plan = workflows.Plan(blocked={"one": "Already set."}, seen={"one": self.one})
        changes, notes = profiles.prepare(["one", "unrecognised"], plan)
        self.assertFalse(changes)
        self.assertEqual(len(notes), 2)

    def test_conflict_in_import(self):
        plan = workflows.Plan([workflows.Choice(s, None, s.target) for s in (self.one, self.two)])
        with self.assertRaisesRegex(ValueError, "conflicting"):
            profiles.prepare(["one", "two"], plan)

    def test_history_groups_controls(self):
        self.assertEqual(control_key(self.one), control_key(self.two))
        j = Journal(self.root / "journal.json")
        state = [None]

        def write(v):
            state[0] = v

        with (
            patch.object(Setting, "read", lambda s: state[0]),
            patch.object(Setting, "write", lambda s, v: write(v)),
        ):
            j.apply(self.one, None, "first")
            j.apply(self.two, self.one.target, "second")
            with self.assertRaisesRegex(ValueError, "newer"):
                j.check_undo(self.one, j.rows[-1])
            self.assertEqual(j.rows[0]["batch"], "second")
            j.undo(self.two, j.rows[0])
            j.undo(self.one, j.rows[1])
        self.assertIsNone(state[0])

    def test_sender_restrictions(self):
        self.assertIsNone(senders.make_item("Windows.Security"))
        self.assertIsNone(senders.make_item("FirefoxToast-12345678\\Other"))
        self.assertIsNone(senders.make_item("Vendor.Unknown"))

    def test_selection_across_filters(self):
        a, b = optional(1), optional(2, "desktop")
        self.assertEqual(removals.visible([a, b], "WEA news", "Removable", "News", {}), [a])
        self.assertEqual(removals.visible([a, b], "", "Selected", "", {a["id"]: a}), [a])
        self.assertFalse(removals.eligible(b))

    def test_batch_validates_all_before_first_operation(self):
        worker = Mock()
        for bad in (optional(2, "desktop"), optional(1), dict(optional(2), tier="protected")):
            with self.assertRaises(ValueError):
                removals.remove_batch([optional(1), bad], worker, self.root)
        worker.assert_not_called()

    def test_receipt_stops_at_first_failure(self):
        worker = Mock(side_effect=[None, ValueError("changed")])
        result = removals.remove_batch([optional(i) for i in range(3)], worker, self.root)
        self.assertIn("1 of 3", result)
        receipt = json.loads(next(self.root.glob("*.json")).read_text())
        self.assertEqual([x["status"] for x in receipt], ["removed", "unverified", "not attempted"])
        self.assertEqual(worker.call_count, 2)
        self.assertNotIn("location", receipt[0])

    def test_checkup_ignores_brief_peaks_and_missing_gpu(self):
        row = [96, 84, None, 42, 0, 0, 2]
        self.assertFalse(checkup.assess([row] * 9, [], {}, []))
        findings = checkup.assess([row] * 10, [], {}, [])
        self.assertEqual(len(findings), 2)
        self.assertTrue(all(f.group == "Running apps" for f in findings))

    def test_checkup_deduplicates_power_options(self):
        opt = Mock(mode="power", where=("scheme", "min", "AC"), effect="AC")
        opt.read.return_value = 100
        findings = checkup.assess([], [opt, opt], {}, [])
        self.assertEqual(len(findings), 1)
        opt.read.assert_called_once()
        opt.write.assert_not_called()

    def test_no_security_removals(self):
        for name in (
            "Microsoft.SecHealthUI",
            "5A894077.McAfeeSecurity",
            "Microsoft.WindowsStore",
            "Microsoft.GamingServices",
        ):
            self.assertNotIn(name, debloat.CATALOG)

    def test_no_removal_with_mismatched_family(self):
        name = "Microsoft.BingNews"
        data = dict(
            Name=name,
            Version="1.2.3.0",
            FullName=name + "_1.2.3.0_x64__8wekyb3d8bbwe",
            PublisherId="8wekyb3d8bbwe",
            Signature="Store",
            Family="different",
        )
        self.assertFalse(debloat._classify(data, [])["removable"])
