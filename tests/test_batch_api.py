"""No test requests UAC or dispatches a real machine writer."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import elevation
import engine
import machine
import tuning
import workflows as api


class Fake(engine.Setting):
    def __init__(self, name, tier="core", scope="user"):
        super().__init__(
            "fake:" + name, "Test", name, "", "", "", "fake", name, 1, tier=tier, scope=scope
        )
        self.current = 0

    def read(self):
        return self.current

    def write(self, value):
        self.current = value


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.history = engine.Journal(root / "history")
        self.machine = engine.Journal(root / "protected")
        self.launch = self.enterContext(patch("elevation.launch", side_effect=AssertionError("No UAC")))

    def tearDown(self):
        self.launch.assert_not_called()

    def fake_transport(self, *settings):
        catalog = {s.id: s for s in settings}

        def send(request):
            with patch("elevation.authorized", return_value=True):
                yield from elevation.dispatch(request, lambda undo: (catalog, {}), self.machine)

        return self.enterContext(patch("elevation.exchange", side_effect=send))

    def test_approval_changes_halfway_through_a_batch(self):
        """Values for this account are already saved by then. The administrator part must not start."""
        a, b = Fake("a"), Fake("b", scope="machine")
        choices = [api.review(s) for s in (a, b)]
        answers = iter([elevation.ASKS, elevation.SILENT])

        def exchange(request):
            elevation.check_reviewed()
            yield self.fail("The helper started")

        with patch("elevation.consent", lambda: next(answers)), patch("elevation.exchange", exchange), elevation.reviewed(elevation.ASKS):
            results = api.apply_batch(self.history, choices)
        self.assertEqual([(r.id, r.state) for r in results], [("fake:a", "restart pending"), ("fake:b", "failed")])
        self.assertEqual(results[1].message, elevation.CHANGED)
        self.assertEqual((a.current, b.current), (1, 0))
        self.assertEqual({r["id"]: r["state"] for r in self.history.rows}, {"fake:a": "applied", "fake:b": "restored"})

    def test_approval_changed_before_a_batch(self):
        a, b = Fake("a"), Fake("b", scope="machine")
        with patch("elevation.consent", return_value=elevation.SILENT), elevation.reviewed(elevation.ASKS):
            with self.assertRaises(elevation.ApprovalChanged):
                api.apply_batch(self.history, [api.review(s) for s in (a, b)])
        self.assertEqual((a.current, b.current, self.history.rows), (0, 0, []))

    def test_mixed_batch_and_undo(self):
        a, b, d = Fake("a"), Fake("b", scope="machine"), Fake("d", scope="machine")
        channel = self.fake_transport(b, d)
        progress = Mock()
        results = api.apply_batch(self.history, [api.review(s) for s in (a, b, d)], progress)
        self.assertEqual(channel.call_count, 1)
        self.assertEqual(progress.call_count, 3)
        self.assertEqual([a.current, b.current, d.current], [1, 1, 1])
        self.assertEqual(len(api.pending_restarts(self.history)), 3)
        self.assertEqual(len(self.machine.rows), 2)
        self.history.rows[0]["before"] = 1000
        with patch("engine.resolve", return_value=a):
            result = api.undo_batch(self.history, results[0].batch)
        self.assertEqual([r.state for r in result], ["restored"] * 3)
        self.assertEqual([a.current, b.current, d.current], [0, 0, 0])
        self.assertFalse(api.pending_restarts(self.history))

    def test_manual_enforced_both_sides(self):
        a = Fake("manual", "manual", "machine")
        c = api.review(a, maximum=True)
        self.assertFalse(c.checked)
        self.fake_transport(a)
        with self.assertRaises(ValueError):
            api.apply_batch(self.history, [c])
        request = dict(
            verb="apply", items=[dict(uid="1" * 32, id=a.id, review=elevation.fingerprint(a, 0))]
        )
        self.assertEqual(
            next(elevation.dispatch(request, lambda undo: ({a.id: a}, {}), self.machine))["state"],
            "failed",
        )
        self.assertFalse(self.machine.rows)
        (result,) = api.apply_manual(self.history, c)
        self.assertEqual(a.current, 1)
        with self.assertRaises(ValueError):
            api.undo_batch(self.history, result.batch)
        self.assertEqual(api.undo_item(self.history, result.uid)[0].state, "restored")
        self.assertEqual(a.current, 0)

    def test_per_item_failure(self):
        a, b = Fake("a"), Fake("b")
        a.write = Mock(side_effect=PermissionError("denied"))
        r = api.apply_batch(self.history, [api.review(a), api.review(b)])
        self.assertEqual([x.state for x in r], ["failed", "restart pending"])
        self.assertEqual([a.current, b.current], [0, 1])
        self.assertEqual(self.history.rows[-1]["verification"], "failed")

    def test_stale_machine_review(self):
        a, b = Fake("a", scope="machine"), Fake("b", scope="machine")
        choices = [api.review(a), api.review(b)]
        a.current = 2
        self.fake_transport(a, b)
        r = api.apply_batch(self.history, choices)
        self.assertEqual([x.state for x in r], ["failed", "restart pending"])
        self.assertEqual([a.current, b.current], [2, 1])

    def test_critical_failure_stops_batch(self):
        a, b = Fake("a"), Fake("b")
        with (
            patch.object(self.history, "save", side_effect=OSError),
            self.assertRaises(engine.StorageError),
        ):
            api.apply_batch(self.history, [api.review(a), api.review(b)])
        self.assertEqual([a.current, b.current], [0, 0])

    def test_lost_connection_preserves_intent(self):
        a = Fake("a", scope="machine")
        with patch("elevation.exchange", return_value=[]), self.assertRaises(ConnectionError):
            api.apply_batch(self.history, [api.review(a)])
        self.assertEqual(engine.Journal(self.history.path).rows[0]["state"], "pending")

    def test_no_elevation_in_source(self):
        with self.assertRaises(PermissionError):
            list(elevation.exchange(dict(verb="scan", items=[])))

    def test_bounded_protocol(self):
        entry = dict(uid="0" * 32, id="service:MapsBroker", review="0" * 64)
        for invalid in [
            dict(entry, path="C:\\"),
            dict(entry, id="a;cmd"),
            dict(entry, script=""),
            dict(entry, uid=0),
        ]:
            with self.assertRaises(ValueError):
                elevation.validate(dict(verb="apply", items=[invalid]))
        with self.assertRaises(ValueError):
            elevation.encode("x" * elevation.LIMIT)
        with self.assertRaises(ValueError):
            elevation.validate(dict(verb="apply", items=[entry, entry]))
        with self.assertRaises(ValueError):
            elevation.validate(dict(verb="manual", items=[entry, entry]))

    def test_never_services(self):
        for name in (*machine.NEVER, "shpamsvc", "hpatchmon", "Audiosrv", "WinDefend"):
            with self.assertRaises(ValueError):
                machine.service_state(name)
        self.assertFalse(set(machine.SERVICE).intersection({"hpatchmon", "shpamsvc"}))
        self.assertTrue(all(s in machine.INDIVIDUAL for s in machine.VENDOR))

    def test_adapter_ranges(self):
        p = dict(key="*ReceiveBuffers", value="128", low=32, high=513, step=8)
        self.assertEqual(machine.nic_values(p), (128, 512))
        for bad in [dict(step=0), dict(value="133"), dict(key="*EEE", value="1", choices=["1", "2"])]:
            with self.assertRaises(ValueError):
                machine.nic_values({**p, **bad})
        self.assertEqual(machine.nic_values(dict(key="*EEE", value="1", choices=["0", "1"])), (1, 0))

    def test_machine_adapters_apply_and_restore(self):
        for mode, where, before, target, tool in [
            ("feature", "TelnetClient", "Enabled", "Disabled", "powershell"),
            ("service", "DiagTrack", [2, 1], [4, None], "service_change"),
            ("mma", "MemoryCompression", True, False, "powershell"),
            ("hklm", ("test", "name"), None, 1, "write_dword"),
            ("nic", ("guid", "*EEE", "driver"), 1, 0, "nic_change"),
            ("hibernate", "hibernate", [2, 50], None, "execute"),
            ("ntfs", "lastaccess", 2, 1, "execute"),
            ("bcd", "current", None, True, "execute"),
            ("tcp", "Internet", "Normal", "Restricted", "powershell"),
        ]:
            setting = machine.Machine(mode, "test", where, target, "Test", "cost")
            with (
                self.subTest(mode=mode),
                patch("elevation.authorized", return_value=True),
                patch.object(setting, "read", side_effect=[before, target]),
                patch.object(machine, tool) as call,
            ):
                if mode == "feature":
                    call.return_value = "KilnRestart=0\r\n"
                setting.write_checked(target, before)
                setting.write_checked(before, target)
                self.assertGreaterEqual(call.call_count, 2)
                if mode == "feature":
                    self.assertIn("-NoRestart", str(call.call_args_list))
                    self.assertNotIn("-Remove", str(call.call_args_list))
                if mode == "bcd":
                    self.assertIn("/deletevalue", str(call.call_args_list))

    def test_directx_merge(self):
        value = [1, "Other=7;SwapEffectUpgradeEnable=0;VRROptimizeEnable=0;"]
        self.assertEqual(
            tuning.DirectX(False).wanted(value),
            [1, "Other=7;SwapEffectUpgradeEnable=1;VRROptimizeEnable=0;"],
        )
        self.assertEqual(
            tuning.DirectX(True).wanted(value),
            [1, "Other=7;SwapEffectUpgradeEnable=1;VRROptimizeEnable=1;"],
        )
        with self.assertRaises(ValueError):
            tuning.DirectX(True).wanted([1, "VRROptimizeEnable=1;VRROptimizeEnable=0;"])

    def test_no_parking_on_unknown_or_x3d(self):
        item = tuning.Index("12345678-1234-1234-1234-123456789012", "parking")
        self.assertFalse(item.applies(dict(ac=True, x3d=True)))
        self.assertFalse(item.applies(dict(ac=True)))

    def test_driver_missing_override_and_version(self):
        from driver_api import NV_IDS, MissingOverride, Nvidia

        fake = Mock(supported={NV_IDS["background"]}, version=59621)
        fake.call.side_effect = MissingOverride()
        self.assertEqual(Nvidia.read(fake, "background"), [None, False])
        with self.assertRaises(RuntimeError):
            Nvidia.read(fake, "compile")
        self.assertNotIn("compile", NV_IDS)

    def test_local_pipe_peer_and_nonce(self):
        import os
        import secrets

        import psutil

        w = elevation.win
        nonce = secrets.token_hex(32)
        name = elevation.address(nonce)
        flags = w.PIPE_ACCESS_DUPLEX | w.FILE_FLAG_FIRST_PIPE_INSTANCE | w.FILE_FLAG_OVERLAPPED
        mode = w.PIPE_TYPE_MESSAGE | w.PIPE_READMODE_MESSAGE | 8
        with elevation.PipeConnection(
            w.CreateNamedPipe(name, flags, mode, 1, 4096, 4096, 0, 0)
        ) as parent:
            pending = w.ConnectNamedPipe(parent.fileno(), overlapped=True)
            handle = w.CreateFile(
                name,
                w.GENERIC_READ | w.GENERIC_WRITE,
                0,
                0,
                w.OPEN_EXISTING,
                w.FILE_FLAG_OVERLAPPED | 0x110000,
                0,
            )
            with elevation.PipeConnection(handle) as child:
                w.SetNamedPipeHandleState(handle, w.PIPE_READMODE_MESSAGE, None, None)
                self.assertEqual(pending.GetOverlappedResult(True)[1], 0)
                with patch("sys.executable", psutil.Process().exe()):
                    elevation.peer(parent, os.getpid(), server=False)
                    elevation.peer(child, os.getpid(), server=True)
                    with self.assertRaises(PermissionError):
                        elevation.peer(child, os.getpid() + 1, server=True)
                child.send_bytes(elevation.encode(nonce))
                self.assertEqual(elevation.receive(parent, 1), nonce)
                parent.send_bytes(elevation.encode({"verb": "scan", "items": []}))
                self.assertEqual(elevation.validate(elevation.receive(child, 1)), ("scan", []))

    def test_service_delay_exact_restore(self):
        with (
            patch("machine.execute") as command,
            patch("machine.service_state", return_value=[2, 0]),
            patch("machine.write_dword") as store,
        ):
            machine.service_change("DiagTrack", [2, 1])
            self.assertEqual(command.call_args.args[-1], "delayed-auto")
            store.assert_called_once_with((machine.SERVICES + "\\DiagTrack", "DelayedAutoStart"), 1)

    def test_driver_fallback_only_on_access_denied(self):
        import vendor

        s = vendor.DriverSetting("base", "background", 30)
        s.read = Mock(return_value=[None, False])
        s.write_checked = Mock(side_effect=PermissionError("denied"))
        target = Fake("simulator", scope="machine")
        target.id, target.mode, target.target = s.id, s.mode, s.target
        target.current = [None, False]
        channel = self.fake_transport(target)
        (r,) = api.apply_batch(self.history, [api.review(s)])
        self.assertEqual(channel.call_count, 1)
        self.assertEqual(target.current, s.target)
        self.assertEqual(r.state, "restart pending")

    def test_reconcile_does_not_write_external_state(self):
        a = Fake("a")
        (r,) = api.apply_batch(self.history, [api.review(a)])
        self.history.update(self.history.rows[0], state="pending", verification="failed")
        a.write = Mock(side_effect=AssertionError("Do not write"))
        with patch("engine.resolve", return_value=a):
            self.assertEqual(api.reconcile(self.history, r.uid).state, "restart pending")
            a.current = 3
            self.assertEqual(api.reconcile(self.history, r.uid).state, "externally changed")
            a.current = 0
            self.assertEqual(api.reconcile(self.history, r.uid).state, "restored")
        a.write.assert_not_called()

    def test_reconcile_disconnected_helper(self):
        a = Fake("a", scope="machine")
        with patch("elevation.exchange", return_value=[]), self.assertRaises(ConnectionError):
            api.apply_batch(self.history, [api.review(a)])
        self.fake_transport(a)
        uid = self.history.rows[0]["uid"]
        self.assertEqual(api.reconcile(self.history, uid).state, "failed")
        self.assertEqual(self.history.rows[0]["state"], "restored")
        self.assertEqual(a.current, 0)
        self.assertFalse(self.machine.rows)

    def test_pending_signout_expires_on_logon_change(self):
        with patch("engine.logon_id", return_value=1):
            api.apply_batch(self.history, [api.review(Fake("test"))])
            self.assertEqual(len(api.pending_restarts(self.history)), 1)
        with patch("engine.logon_id", return_value=2):
            self.assertEqual(api.pending_restarts(self.history), [])

    def test_runtime_late_change_before_storage(self):
        s = engine.Setting(
            "MenuShowDelay", "Test", "Speed", "", "", "", "registry", ("fake", "name"), [1, "120"]
        )
        with (
            patch.object(s, "read", return_value=None),
            patch("engine.reg.CreateKeyEx") as writer,
            patch("desktop.snapshot", return_value=(None, None, 0)),
            self.assertRaises(ValueError),
        ):
            self.history.apply(s, None)
        writer.assert_not_called()

    def test_fake_driver_discrete_values(self):
        from driver_api import Nvidia

        driver = Mock()

        def enum(code, key, count, data):
            count._obj.value = 2
            data[1], data[3], data[1028], data[2053] = 2, 0, 1, 2

        driver.call.side_effect = enum
        self.assertTrue(Nvidia.allowed(driver, "threads", 0))
        self.assertTrue(Nvidia.allowed(driver, "threads", 2))
        self.assertFalse(Nvidia.allowed(driver, "threads", 3))

    def test_dns_application_uses_protected_machine_snapshot(self):
        import netlab

        config = dict(
            guid="bb420cc8-2833-4861-b169-80030a083ae0",
            address="192.0.2.2",
            gateway="192.0.2.1",
            physical=True,
            managed=False,
            static=[],
            servers=["192.0.2.1"],
        )
        resolver = netlab.Resolver(config["guid"], "1.1.1.1", config)
        self.fake_transport()

        def simulate(script):
            stored = [] if "-ResetServerAddresses" in script else resolver.target
            config.update(static=stored, servers=stored or ["192.0.2.1"])

        with (
            patch("netlab.adapter", return_value=config),
            patch("netlab.powershell", side_effect=simulate),
            patch("netlab.lookup", return_value=4),
            patch("netlab.windows_lookup", return_value=True),
            patch("netlab.elevated", side_effect=AssertionError("No raw elevation")),
            patch("netlab.time.sleep"),
        ):
            (result,) = api.apply_batch(self.history, [api.review(resolver)])
            self.assertEqual(result.state, "stored", result.message)
            self.assertEqual(config["static"], resolver.target)
            self.assertEqual(self.machine.rows[0]["before"], [])
            self.assertEqual(api.undo_item(self.history, result.uid)[0].state, "restored")
            self.assertEqual(config["static"], [])

    def test_service_read_and_restore_while_disabled(self):
        item = machine.Machine("service", "DiagTrack", "DiagTrack", [4, None], "Test", "cost")
        self.assertEqual(item.wanted([4, 1]), [4, 1])
        for name in ("shpamsvc", "wuauserv", "HPUnknown"):
            with patch("machine.execute") as call, self.assertRaises(ValueError):
                machine.service_change(name, [4, None])
            call.assert_not_called()
