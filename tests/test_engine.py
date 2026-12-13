import json
import os
import tempfile
import time
import unittest
import uuid
import winreg as reg
from pathlib import Path
from unittest.mock import patch

import catalog
import debloat
import engine
import maintenance
from engine import Journal, Setting, pref, resolve


class Tests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        self.j = Journal(self.root / "journal.json")
        self.path = self.root / "settings.json"
        self.path.write_text('{"enableHardwareAcceleration":true,"volume":65}', encoding="utf8")
        self.s = Setting("DiscordFalse", "Apps", "Test", "why", "test", "gpu", "pref", self.path, False)

    def test_discord(self):
        with patch("engine.psutil.process_iter", return_value=[]):
            self.j.apply(self.s, True)
            self.assertFalse(pref(self.path))
            data = json.loads(self.path.read_bytes())
            data["volume"] = 40
            self.path.write_text(json.dumps(data))
            j = Journal(self.j.path)
            j.undo(self.s, j.rows[0])
            self.assertTrue(pref(self.path))
            self.assertEqual(json.loads(self.path.read_bytes())["volume"], 40)
            self.assertNotIn("volume", j.path.read_text())

    def test_running_client_blocks(self):
        class P:
            info = {"name": "Discord.exe"}

        with patch("engine.psutil.process_iter", return_value=[P()]):
            with self.assertRaisesRegex(ValueError, "Quit"):
                self.j.apply(self.s, True)
        self.assertFalse(self.j.rows)

    def test_pref_absent(self):
        self.path.write_text("{}")
        pref(self.path, False)
        pref(self.path, None)
        self.assertEqual(self.path.read_text(), "{}")

    def test_duplicate_rejected(self):
        self.path.write_text('{"a":1,"a":2}')
        with self.assertRaises(ValueError):
            pref(self.path, False)

    def test_spotify_roundtrip(self):
        path = self.root / "prefs"
        for raw in [
            b"\xef\xbb\xbfother=untouched\r\n",
            b"ui.hardware_acceleration=true\r\nother=retained",
        ]:
            path.write_bytes(raw)
            value = pref(path)
            pref(path, False)
            self.assertIs(pref(path), False)
            pref(path, value)
            self.assertEqual(path.read_bytes(), raw)

    def test_startup(self):
        s = engine.startup_item("A:B", "abc")
        self.assertEqual(resolve(s.id, []).where, s.where)
        self.assertEqual(s.describe(s.wanted(None)), "Disabled")
        self.assertEqual(s.describe(s.wanted(s.target)), "Enabled")
        with patch("engine.startup", return_value={"A:B": "new"}):
            with self.assertRaises(ValueError):
                s.read()
        with self.assertRaises(ValueError):
            s.wanted([3, "ff"])

    def test_gpu_flags(self):
        s = engine.gpu_item(r"C:\my game\A.exe")
        self.assertEqual(s.wanted([1, "AutoHDR=1;GpuPreference=1;"])[1], "AutoHDR=1;GpuPreference=2;")
        self.assertEqual(resolve(s.id, []).where, s.where)

    def test_stale_selection(self):
        with patch.object(self.s, "ready"):
            with self.assertRaisesRegex(ValueError, "changed"):
                self.j.apply(self.s, None)
        self.assertFalse(self.j.rows)

    def test_interrupted(self):
        with patch.object(self.s, "ready"), patch.object(self.s, "write", side_effect=OSError):
            with self.assertRaises(OSError):
                self.j.apply(self.s, True)
        j = Journal(self.j.path)
        self.assertEqual(j.rows[0]["state"], "pending")
        j.undo(self.s, j.rows[0])
        self.assertEqual(j.rows[0]["state"], "restored")

    def test_batch_size_survives_interruption_before_second_entry(self):
        import experiments

        a = experiments.begin("A", "scene", {}, [])
        with patch.object(self.s, "ready"):
            self.j.apply(self.s, True, "reviewed", batch_size=2)
            with self.assertRaisesRegex(ValueError, "changed"):
                self.j.apply(self.s, True, "reviewed", batch_size=2)
        reopened = Journal(self.j.path)
        self.assertEqual(len(reopened.rows), 1)
        self.assertEqual(reopened.rows[0]["batch_size"], 2)
        b = experiments.begin("B", "scene", {"A": a}, reopened.rows)
        self.assertNotIn("batch", b)
        self.assertIn("incomplete", b["note"])

    def test_interrupt_after_write(self):
        for changed in (True, False):
            with self.subTest(external_change=changed), patch.object(self.s, "ready"):
                self.path.write_text('{"enableHardwareAcceleration":true}')
                journal = Journal(self.root / f"interrupted-{changed}.json")
                save = journal.save

                def interrupt():
                    if journal.rows[0]["state"] == "applied":
                        raise OSError("final save failed")
                    save()

                with patch.object(journal, "save", side_effect=interrupt):
                    with self.assertRaisesRegex(OSError, "final save"):
                        journal.apply(self.s, True)
                self.assertEqual(journal.rows[0]["state"], "pending")
                self.assertIs(pref(self.path), False)
                restarted = Journal(journal.path)
                row = restarted.rows[0]
                self.assertEqual(row["state"], "pending")
                if changed:
                    self.path.write_text("{}")
                    with self.assertRaisesRegex(ValueError, "outside"):
                        restarted.undo(self.s, row)
                    self.assertIsNone(pref(self.path))
                    self.assertEqual(Journal(journal.path).rows[0]["state"], "pending")
                else:
                    restarted.undo(self.s, row)
                    self.assertIs(pref(self.path), True)
                    self.assertEqual(Journal(journal.path).rows[0]["state"], "restored")

    def test_undo_conflict(self):
        with patch.object(self.s, "ready"):
            self.j.apply(self.s, True)
            self.path.write_text("{}")
            with self.assertRaisesRegex(ValueError, "outside"):
                self.j.undo(self.s, self.j.rows[0])
            self.assertIsNone(pref(self.path))

    def test_newer_changes(self):
        other = Setting("DiscordTrue", "Apps", "Test", "test", "test", "gpu", "pref", self.path, True)
        with patch("engine.psutil.process_iter", return_value=[]):
            self.j.apply(self.s, True)
            self.j.apply(other, False)
            with self.assertRaisesRegex(ValueError, "newer"):
                self.j.undo(self.s, self.j.rows[-1])
            self.j.undo(other, self.j.rows[0])
            self.j.undo(self.s, self.j.rows[-1])
            self.assertTrue(pref(self.path))

    def test_registry_round_trip_in_unique_scratch_key(self):
        key = "Software\\KilnTest_" + uuid.uuid4().hex
        reg.CreateKey(reg.HKEY_CURRENT_USER, key).Close()
        self.addCleanup(reg.DeleteKey, reg.HKEY_CURRENT_USER, key)
        for kind, old, new in [(1, "old", "new"), (4, 0, 1), (3, "abcd", "0000")]:
            s = Setting(str(kind), "Test", "Test", "", "", "", "registry", (key, str(kind)), [kind, new])
            for value in [None, [kind, old]]:
                if value:
                    s.write(value)
                self.j.apply(s, value)
                self.assertEqual(s.read(), [kind, new])
                self.j.undo(s, self.j.rows[0])
                self.assertEqual(s.read(), value)

    def test_cleanup_constraints(self):
        f = self.root / "file.tmp"
        f.write_bytes(b"A")
        with self.assertRaises(ValueError):
            maintenance.fingerprint(f, self.root)
        old = time.time() - 9 * 86400
        os.utime(f, (old, old))
        mark = maintenance.fingerprint(f, self.root)
        self.assertEqual(mark[2], 1)
        with self.assertRaises(ValueError):
            maintenance.fingerprint(f, self.root.parent)
        f.write_bytes(b"changed")
        fingerprint = maintenance.fingerprint
        with patch.object(maintenance, "fingerprint", lambda p: fingerprint(p, self.root)):
            self.assertIn("Skipped 1", maintenance.delete_files([(f, mark)]))
            self.assertTrue(f.exists())
            os.utime(f, (old, old))
            fresh = fingerprint(f, self.root)
            self.assertIn("Skipped 0", maintenance.delete_files([(f, fresh)]))
            self.assertFalse(f.exists())

    def test_large_file_scan(self):
        for i in range(30):
            (self.root / f"{i}.example").write_bytes(b"x" * i)
        results = maintenance.large_files(self.root)
        self.assertEqual(len(results), 20)
        self.assertEqual(results[0][0], self.path.stat().st_size)
        self.assertTrue(all(a[0] >= b[0] for a, b in zip(results, results[1:])))

    def test_unlisted_package_blocked(self):
        with patch("debloat.powershell") as ps:
            with self.assertRaises(ValueError):
                debloat.remove({"kind": "store", "package": "Microsoft.WindowsStore"})
            ps.assert_not_called()

    def test_catalog_and_build(self):
        with patch("catalog.startup", return_value={}):
            for win11 in [True, False]:
                with patch("catalog.WIN11", win11):
                    items = catalog.catalog({})
                    self.assertEqual(len({s.id for s in items}), len(items))
                    self.assertEqual(any(s.id == "TaskbarDa" for s in items), win11)
                    self.assertTrue(all(s.group in catalog.GROUPS for s in items))

    def test_plan_preserves_custom_guid(self):
        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        schemes = {a: "Custom", b: "Balanced"}
        selected = [a]

        def command(program, verb, *args):
            if verb == "/setactive":
                selected[0] = args[0]
            return "Power Scheme GUID: " + selected[0] + " (Plan)"

        with patch("engine.execute", command), patch("engine.plans", return_value=schemes):
            s = resolve("plan:" + b, catalog.catalog(schemes))
            self.j.apply(s, a)
            self.assertEqual(selected[0], b)
            self.j.undo(s, self.j.rows[0])
            self.assertEqual(selected[0], a)


if __name__ == "__main__":
    unittest.main()
