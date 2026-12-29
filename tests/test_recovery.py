import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import catalog
import comparison
import debloat
import driver_api
import engine
import experiments
import netlab
import vendor


class Recovery(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.j = engine.Journal(root / "changes.json")
        self.s = engine.Setting("x", "", "test", "", "", "", "registry", ("fake", "x"), [4, 1])
        self.current = None
        self.s.read = lambda: self.current
        self.s.write = Mock(side_effect=lambda v: setattr(self, "current", v))

    def test_final_compare(self):
        with self.assertRaises(ValueError):
            self.s.write_checked(self.s.target, [4, 2])
        self.s.write.assert_not_called()

    def test_preference_same_bytes(self):
        path = self.j.path.parent / "prefs"
        path.write_text("ui.hardware_acceleration=true")
        with self.assertRaises(ValueError):
            engine.pref(path, None, expected=False)
        self.assertIn("true", path.read_text())

    def test_bad_schema(self):
        self.j.path.write_text("[{}]")
        with self.assertRaises(ValueError):
            engine.Journal(self.j.path)
        self.assertEqual(self.j.path.read_text(), "[{}]")

    def test_start_failure(self):
        with patch.object(self.j, "save", side_effect=OSError), self.assertRaises(OSError):
            self.j.apply(self.s, None)
        self.assertFalse(self.j.rows)
        self.s.write.assert_not_called()

    def test_restore_failure(self):
        self.j.apply(self.s, None)
        with patch.object(self.j, "save", side_effect=OSError), self.assertRaises(OSError):
            self.j.undo(self.s, self.j.rows[0])
        self.assertEqual(self.j.rows, engine.Journal(self.j.path).rows)

    def test_pending(self):
        self.j.rows.append(dict(id="x", state="pending"))
        with self.assertRaises(ValueError):
            self.j.apply(self.s, None)
        self.s.write.assert_not_called()

    def test_single_batch(self):
        self.j.apply(self.s, None)
        self.assertTrue(self.j.rows[0]["batch"])
        self.assertEqual(self.j.rows[0]["batch_size"], 1)

    def test_legacy(self):
        self.assertIsNotNone(engine.resolve("toast:chrome", []))
        self.assertIsNotNone(engine.resolve("Spotify StoreFalse", []))

    def test_menu(self):
        s = next(s for s in catalog.catalog({}) if s.id == "MenuShowDelay")
        self.assertEqual(s.wanted([1, "0"]), [1, "0"])

    def test_desktop_roundtrip(self):
        import desktop

        calls = []
        flags = [502]

        def fake(action, size, pointer):
            if action == 58:
                pointer[1] = flags[0]
            else:
                calls.append(action)
                flags[0] = pointer[1]

        key = "extra:input-sticky-keys-shortcut"
        with patch("desktop.spi", fake), patch("desktop.c.windll.user32.SendMessageTimeoutW"):
            desktop.activate(key, 0, 4)
            self.assertEqual(flags[0], 498)
            desktop.activate(key, 4, 0)
        self.assertEqual(flags[0], 502)
        self.assertEqual(calls, [59, 59])

    def test_mouse_wheel_routing_uses_value_in_pvparam(self):
        import desktop

        routing = 2

        def spi(action, size, pointer):
            nonlocal routing
            self.assertEqual(size, 0)
            if action == 0x201C:
                pointer[0] = routing
            else:
                self.assertEqual(action, 0x201D)
                routing = pointer.value or 0
                self.assertIn(routing, (0, 2))

        key = "extra:input-inactive-window-scroll-off"
        with patch("desktop.spi", spi), patch("desktop.c.windll.user32.SendMessageTimeoutW"):
            desktop.activate(key, 0, 2)
            self.assertEqual(routing, 0)
            desktop.activate(key, 2, 0)
            self.assertEqual(routing, 2)

    def test_nv_absent(self):
        fake = Mock()
        self.assertTrue(vendor.valid("vsync", [None, False]))
        driver_api.Nvidia.write(fake, "vsync", [None, False])
        self.assertEqual(fake.call.call_args_list[0].args[0], 0xE4A26362)

    @patch("driver_api.method")
    def test_amd_failure(self, setter):
        fake = Mock()
        fake.read.side_effect = RuntimeError("denied")
        with self.assertRaisesRegex(RuntimeError, "denied"):
            driver_api.Radeon.write(fake, "gpu", "lag", True)
        setter.assert_not_called()

    def test_contaminated(self):
        a = experiments.begin("A", "scene", {}, [])
        b = experiments.begin("B", "scene", {"A": a}, [])
        b = experiments.finish(b, [[2]], [dict(state="pending")])
        self.assertEqual(next(comparison.summary({"A": dict(a, rows=[[1]]), "B": b}))[-1], "—")

    def test_blank(self):
        a = experiments.begin("A", "", {}, [])
        self.assertNotIn("pair", experiments.begin("B", "", {"A": a}, []))

    def test_frames(self):
        path = self.j.path
        for frames, seconds in [(1.5, 2), (20, 0)]:
            run = dict(
                Frames=frames, DurationSeconds=seconds, OnePercentLowFPS=10, P99Ms=20, InvalidRows=0
            )
            path.write_text(json.dumps(dict(Schema="illusion.frames.v1", A=run, B=run)))
            with self.assertRaises(ValueError):
                experiments.frame_summary(path)

    @patch("debloat.powershell", return_value="")
    def test_empty_inventory(self, ps):
        with self.assertRaises(ValueError):
            debloat._store_rows()

    @patch("netlab.time.sleep")
    @patch("netlab.elevated")
    def test_dns_rollback(self, admin, sleep):
        s = netlab.Resolver("bb420cc8-2833-4861-b169-80030a083ae0", "1.1.1.1")
        info = dict(guid=s.where, static=s.target, servers=["192.0.2.1"], managed=False, physical=True)
        with patch("netlab.adapter", return_value=info), self.assertRaises((RuntimeError, ValueError)):
            s.write_checked(s.target, [])
        self.assertEqual(admin.call_count, 2)

    def test_history_never_overwrites_damaged_file(self):
        self.j.path.write_text("[{}]")
        history = engine.Journal.recover(self.j.path)
        with self.assertRaises(engine.StorageError):
            history.apply(self.s, None)
        self.assertEqual(self.j.path.read_text(), "[{}]")

    def test_malformed_dynamic_ids(self):
        for key in ("startup:bad", "gpu:2", "gpu:3:C:\\game.exe"):
            self.assertIsNone(engine.resolve(key, []))

    def test_checkup_reports_unreadable_controls(self):
        import checkup

        s = Mock(mode="startup")
        s.read.side_effect = OSError("denied")
        findings = checkup.assess([], [s], {}, [])
        self.assertTrue(any("unavailable" in f.title.lower() for f in findings))

    def test_dns_route_bound(self):
        cmd = netlab.setter(
            "bb420cc8-2833-4861-b169-80030a083ae0", [], ["1.1.1.1"], route=("192.0.2.1", "192.0.2.254")
        )
        self.assertIn("192.0.2.254", cmd)
        self.assertIn("Get-NetRoute", cmd)
        self.assertIn("192.0.2.1", cmd)

    def test_age_of_benchmarks(self):
        self.assertFalse(netlab.fresh({"at": 10}, now=800))
        self.assertTrue(netlab.fresh({"at": 10}, now=15))

    def test_folder_guard(self):
        import maintenance

        with (
            patch("os.scandir", side_effect=AssertionError("network share was opened")),
            self.assertRaises(ValueError),
        ):
            maintenance.large_files(r"\\server\share")

    def test_plan_drift(self):
        j2 = engine.Journal(self.j.path)
        self.j.apply(self.s, None)
        with self.assertRaises(engine.StorageError):
            j2.save()
