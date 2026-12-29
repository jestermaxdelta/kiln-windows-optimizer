"""Recovery and command tests with fake state. No real system edits or elevation."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import engine
import machine as m
import netlab
import oem
import tuning
import vendor
import workflows


def machine(mode, key, target):
    return m.Machine(mode, key, key, target, "Test", "fixture")


def prop(**changes):
    return dict(
        dict(
            key="*RSS",
            guid=tuning.SAVER,
            version="A",
            pnp="PCI-A",
            name="Ethernet",
            speed=10**9,
            wired=True,
            value="1",
            choices=["0", "1"],
        ),
        **changes,
    )


def inventory(
    *,
    restore=False,
    devices=(),
    desktop=True,
    all_services=False,
    requested=None,
    client=True,
    build=26100,
):
    pc = dict(
        desktop=desktop,
        ac=True,
        small=False,
        ram=16 * 2**30,
        managed=False,
        client=client,
        build=build,
    )
    services = [
        SimpleNamespace(name=lambda k=k: k, display_name=lambda k=k: k)
        for k in (
            m.SERVICE
            if all_services
            else (
                "CDPUserSvc_123",
                "BcastDVRUserService_456",
                "OneSyncSvc_99",
                "TrkWks",
                "Spooler",
                "DiagTrack",
            )
        )
    ]
    blocked = {}
    with (
        patch("machine.psutil.win_service_iter", return_value=services),
        patch("oem.facts", oem_facts),
        patch("oem.windows", return_value="C:\\Windows"),
        patch("oem.resolved", side_effect=lambda path: path),
        patch("machine.registry_items", return_value=[]),
        patch("machine.display_items", return_value=[]),
        patch("machine.nic_data", return_value=devices),
        patch("machine.service_state", return_value=[2, 1]),
        patch("machine.hibernation", return_value=None),
        patch("machine.tcp_state", return_value="Normal"),
        patch("machine.memory_state", return_value=dict(MemoryCompression=True, PageCombining=True)),
        patch("machine.dword", return_value=0),
        patch(
            "machine.ps",
            return_value={"items": [dict(FeatureName=n, state="Enabled") for n in m.FEATURE]},
        ),
        patch("machine.boot_state", return_value=dict(id="fixture", value=None)),
    ):
        return {
            s.id: s
            for s in m.discover(pc, blocked, privileged=True, restoring=restore, requested=requested)
        }, blocked


class FocusedDiscovery(unittest.TestCase):
    def test_requested_controls_match_full_discovery(self):
        for undo in (True, False):
            full, _ = inventory(restore=undo, all_services=True)
            for key in full:
                with self.subTest(key=key, undo=undo):
                    items, _ = inventory(restore=undo, all_services=True, requested={key})
                    self.assertEqual(list(items), [key])
                    self.assertEqual(items[key].tier, full[key].tier)
                    self.assertEqual(items[key].observed, full[key].observed)

    def test_manual_feature_only_queries_allowlisted_name(self):
        pc = dict(desktop=True, small=False, ram=16 * 2**30, build=26100, client=True)
        data = {"items": [dict(FeatureName="TelnetClient", state="Enabled")]}
        with patch("machine.ps", return_value=data) as probe:
            for key in ("feature:NotAllowed", "feature:TelnetClient"):
                list(m.discover(pc, {}, privileged=True, requested={key}))
            probe.assert_called_once()
            self.assertIn("-FeatureName 'TelnetClient'", probe.call_args.args[0])

    def test_service_edit_keeps_gates_and_skips_unrelated_probes(self):
        import elevation

        svc = SimpleNamespace(name=lambda: "DiagTrack", display_name=lambda: "DiagTrack")
        with (
            patch(
                "machine.capabilities",
                return_value=dict(desktop=True, small=False, ram=16 * 2**30, build=26100),
            ),
            patch("machine.psutil.win_service_iter", return_value=[svc]),
            patch("machine.service_state", return_value=[2, 0]),
            patch("machine.powershell", side_effect=AssertionError("unexpected unrelated discovery")),
            patch("machine.dword", side_effect=AssertionError("unexpected registry discovery")),
            patch("tuning.admin_drivers", side_effect=AssertionError("unexpected driver discovery")),
        ):
            items, _ = elevation.inventory(False, {"service:DiagTrack", "service:NoSuchService"})
            self.assertEqual(list(items), ["service:DiagTrack"])

    def test_policy_checks_still_run(self):
        import elevation

        with (
            patch(
                "machine.capabilities",
                return_value=dict(desktop=False, small=False, ram=16 * 2**30, build=26100),
            ),
            patch(
                "tuning.network_capabilities", side_effect=lambda pc, blocked: pc.update(managed=True)
            ) as policy,
            patch("machine.dword", return_value=None),
        ):
            items, blocked = elevation.inventory(False, {"hklm:telemetry"})
            policy.assert_called_once()
            self.assertEqual(items, {})
            self.assertIn("management", blocked["hklm:telemetry"])


class Recovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.journal = engine.Journal(self.root / "history")
        self.enterContext(patch("elevation.authorized", return_value=True))
        self.enterContext(patch("elevation.launch", side_effect=AssertionError("No UAC")))
        self.execute = self.enterContext(patch("machine.execute"))
        self.ps = self.enterContext(patch("machine.powershell"))
        self.store = self.enterContext(patch("machine.write_dword"))

    def reload(self):
        self.journal = engine.Journal(self.root / "history")
        return self.journal.rows[0]

    def test_driver_updated_after_review_and_after_apply(self):
        s = vendor.DriverSetting("base", "background", 30)
        state = [0, False]
        name = "NVIDIA A"

        def driver(edit=None):
            if edit:
                self.assertEqual(edit[:3], ("base", "background", state))
                state[:] = edit[3]
            return [("base", "background", state.copy(), name)]

        s._query = driver
        before = s.read()
        name = "NVIDIA B"
        with self.assertRaisesRegex(ValueError, "driver changed"):
            self.journal.apply(s, before)
        name = "NVIDIA A"
        r = self.journal.apply(s, before)
        name = "NVIDIA B"
        self.assertEqual(self.journal.reconcile(s, r), "stored")
        state[0] = 60
        with self.assertRaisesRegex(ValueError, "outside"):
            self.journal.undo(s, r)
        state[0] = 30
        self.journal.undo(s, r)
        self.assertEqual(state, before)

    def test_plans_resolve_and_verify_through_api(self):
        self.assertIsNone(engine.resolve("plan:invalid", []))
        s = engine.resolve("plan:" + tuning.BALANCED, [])
        state = tuning.SAVER

        def execute(*args):
            nonlocal state
            if len(args) == 3:
                self.assertEqual(args[:2], ("powercfg.exe", "/setactive"))
                state = args[-1]
            return state

        with (
            patch("engine.execute", execute),
            patch("engine.plans", return_value={tuning.BALANCED: "B", tuning.SAVER: "S"}),
        ):
            for key in ("uid", "batch"):
                r = self.journal.apply(s, state)
                self.assertEqual(workflows.reconcile(self.journal, r["uid"]).state, "effective")
                undo = workflows.undo_item if key == "uid" else workflows.undo_batch
                self.assertEqual(undo(self.journal, r[key])[0].state, "restored")
                self.assertEqual(state, tuning.SAVER)

    def test_servicing_gate_keeps_recovery(self):
        key = "feature:Client-ProjFS"
        for requested in (None, {key}):
            items, blocked = inventory(client=False, requested=requested)
            self.assertNotIn(key, items)
            self.assertIn("refuse to restore", blocked[key])
            self.assertIn(key, inventory(client=False, requested=requested, restore=True)[0])
            self.assertIn(key, inventory(client=False, build=20348, requested=requested)[0])
            self.assertNotIn(key, inventory(client=True, build=26200, requested=requested)[0])
            self.assertIn(key, inventory(client=True, build=26200, requested=requested, restore=True)[0])
        self.assertIn("feature:WorkFolders-Client", inventory(client=False)[0])

    def test_servicing_restart_flag_overrides_final_state(self):
        item = machine("feature", "TelnetClient", "Disabled")
        state = "Enabled"

        def change(command, timeout):
            nonlocal state
            state = "Disabled" if "=Disable-WindowsOptionalFeature" in command else "Enabled"
            return "WARNING: restart suppressed\r\nKilnRestart=1\r\n"

        item.read = lambda: state
        self.ps.side_effect = change
        row = self.journal.apply(item, state)
        self.assertEqual(row["verification"], "restart pending")
        self.journal.undo(item, row)
        self.assertTrue(row["restore_pending"])

    def test_feature_pending_both_directions(self):
        s = machine("feature", "TelnetClient", "Disabled")
        state = "Enabled"

        def change(command, timeout):
            nonlocal state
            self.assertEqual(timeout, 300)
            verb = "Disable" if state == "Enabled" else "Enable"
            self.assertIn(
                verb + "-WindowsOptionalFeature -Online -FeatureName 'TelnetClient' -NoRestart", command
            )
            self.assertIn("$result.RestartNeeded", command)
            state = verb + "Pending"
            return "KilnRestart=1"

        s.read = lambda: state
        self.ps.side_effect = change
        r = self.journal.apply(s, state)
        self.assertEqual(self.journal.reconcile(s, r), "restart pending")
        self.journal.undo(s, r)
        self.assertEqual(state, "EnablePending")
        self.assertEqual(r["state"], "restored")
        self.assertIn(r, workflows.pending_restarts(self.journal))
        with patch("workflows.psutil.boot_time", return_value=r["restore_pending"] + 1):
            self.assertNotIn(r, workflows.pending_restarts(self.journal))
        self.journal.update(r, state="pending")
        self.assertEqual(self.journal.reconcile(s, r), "restored")
        state = "Disabled"
        with self.assertRaises(ValueError):
            s.verify("Enabled")

    def test_interrupted_service_and_second_restore(self):
        state = [2, 1]
        s = machine("service", "DiagTrack", [4, None])
        self.execute.side_effect = lambda *a: state.__setitem__(0, 4 if a[-1] == "disabled" else 2)
        self.store.side_effect = OSError("power loss")
        with patch("machine.service_state", lambda name: state.copy()):
            with self.assertRaises(OSError):
                self.journal.apply(s, state.copy())
            self.assertEqual(state, [4, 1])
            r = self.reload()
            self.assertIn(state, r["intermediate"])
            self.assertEqual(self.journal.reconcile(s, r), "failed")
            self.journal.undo(s, r)
            self.assertEqual(state, [2, 1])
            self.assertEqual(
                self.execute.call_args_list,
                [
                    call("sc.exe", "config", "DiagTrack", "start=", "disabled"),
                    call("sc.exe", "config", "DiagTrack", "start=", "delayed-auto"),
                ],
            )
            self.store.side_effect = lambda key, val: state.__setitem__(1, val)
            r = self.journal.apply(s, state.copy())
            state[1] = 1
            with self.assertRaises(ValueError):
                self.journal.undo(s, r)
            state[1] = None
            self.store.side_effect = OSError("power loss on undo")
            with self.assertRaises(OSError):
                self.journal.undo(s, r)
            self.assertEqual(state, [2, None])
            self.store.side_effect = lambda key, val: state.__setitem__(1, val)
            r = self.reload()
            self.journal.undo(s, r)
            self.assertEqual(state, [2, 1])

    def test_hibernation_types_and_crash(self):
        for kind, size in [(1, 0), (2, 75)]:
            caps = SimpleNamespace(hiber_file=True, hiber_type=kind)
            with (
                patch("power_tuning._capabilities", return_value=caps),
                patch("machine.dword", side_effect=[1, size]),
            ):
                self.assertEqual(m.hibernation(), [kind, size])
            s = machine("hibernate", "off", None)
            state = [kind, size]
            s.read = lambda: state

            def run(*args):
                nonlocal state
                if args[-1] == "off":
                    state = None
                elif args[-1] == "on":
                    state = [2, 0]
                elif args[-1] == "reduced":
                    state = [1, 0]
                elif args[-2] == "/size":
                    state = [2, int(args[-1])]

            self.execute.reset_mock()
            self.execute.side_effect = run
            row = self.journal.apply(s, state)

            def fail(*args):
                run(*args)
                if args[-1] == "on":
                    raise OSError("power loss")

            self.execute.side_effect = fail
            with self.assertRaises(OSError):
                self.journal.undo(s, row)
            row = self.reload()
            self.assertIn(state, row["intermediate"])
            self.execute.side_effect = run
            self.journal.undo(s, row)
            self.assertEqual(state, [kind, size])

            def command(*args):
                return call("powercfg.exe", "/hibernate", *args)

            tail = (
                [command("/size", "0"), command("/type", "reduced")]
                if kind == 1
                else [command("/type", "full"), command("/size", "75")]
            )
            self.assertEqual(
                self.execute.call_args_list, [command("off"), command("on"), command("on"), *tail]
            )

    def test_exact_commands_and_guards(self):
        s = machine("bcd", "fixture", True)
        for val, expected, cmd in [
            (True, False, ("/set", "{current}", "disabledynamictick", "yes")),
            (False, True, ("/set", "{current}", "disabledynamictick", "no")),
            (None, True, ("/deletevalue", "{current}", "disabledynamictick")),
        ]:
            s.read = Mock(return_value=expected)
            s.write_checked(val, expected)
            self.execute.assert_called_with("bcdedit.exe", *cmd)
        with patch("machine.ps") as ps:
            m.boot_state()
            text = ps.call_args.args[0]
            self.assertIn("$_.VolumeStatus -ne 'FullyDecrypted' -or $_.ProtectionStatus -ne 'Off'", text)
            self.assertIn("{throw 'Encryption status blocks this experiment'}", text)
            self.assertIn("if (Confirm-SecureBootUEFI) {throw 'Secure Boot is enabled'}", text)
            self.assertIn("Type -eq 0x260000A5", text)
            self.assertIn("Invoke-CimMethod -InputObject $store.Store -MethodName OpenObject", text)
            self.assertIn(
                "Invoke-CimMethod -InputObject $loader.Object -MethodName EnumerateElements", text
            )
            self.assertIn("$e[0].Boolean -isnot [bool]", text)
        for mode, key, desired, original, command in [
            ("ntfs", "lastaccess", 1, 2, ("fsutil.exe", "behavior", "set", "disablelastaccess", "1")),
            ("mma", "PageCombining", False, True, ("Disable-MMAgent -PageCombining",)),
            (
                "tcp",
                "Internet",
                "Restricted",
                "Normal",
                (
                    "Set-NetTCPSetting -SettingName Internet -AutoTuningLevelLocal Restricted -Confirm:$false",
                ),
            ),
        ]:
            setting = machine(mode, key, desired)
            setting.read = Mock(return_value=original)
            setting.write_checked(desired, original)
            (self.execute if mode == "ntfs" else self.ps).assert_called_with(*command)

    def test_guard_and_policies(self):
        with (
            patch.dict(m.SERVICE, {"WinDefend": "dummy"}),
            patch("machine.dword", side_effect=AssertionError("read")),
        ):
            with self.assertRaises(ValueError):
                m.service_state("WinDefend")
            with self.assertRaises(ValueError):
                m.service_change("WinDefend", [4, None])
            self.execute.assert_not_called()
        items, blocked = inventory()
        self.assertEqual(items["service:Spooler"].tier, "manual")
        self.assertEqual(items["service:DiagTrack"].tier, "max")
        self.assertIn("service:TrkWks", blocked)
        for key in m.USER_TEMPLATES:
            self.assertIn("service:" + key, blocked)
        self.assertIn("feature:TelnetClient", items)
        for parent in ("IIS-WebServerRole", "MediaPlayback", "WAS-WindowsActivationService"):
            self.assertIn("feature:" + parent, blocked)
            self.assertNotIn("feature:" + parent, items)
        self.assertIn("Secure Boot", next(s.cost for s in items.values() if s.mode == "bcd"))
        self.assertTrue(any(s.mode == "bcd" for s in inventory(restore=True, desktop=False)[0].values()))

    def test_all_machine_targets_and_tiers(self):
        import json

        expected = json.loads(Path(__file__).with_name("machine-controls.json").read_text("utf8"))
        items, _ = inventory(
            all_services=True,
            build=20348,
            devices=[prop(key=k, labels=["Disabled", "Enabled"]) for k in expected["network"]],
        )
        for name in expected["services"]:
            key = "service:" + name
            if name in expected["templates"] or name == "TrkWks":
                self.assertNotIn(key, items)
                continue
            item = items[key]
            tier = (
                "experimental" if name == "SysMain" else "max" if name in expected["low"] else "manual"
            )
            self.assertEqual(
                (item.where, item.target, item.tier, item.scope), (name, [4, None], tier, "machine")
            )
        for name in expected["offered"]:
            item = items["feature:" + name]
            self.assertEqual(
                (item.where, item.target, item.tier, item.scope), (name, "Disabled", "manual", "machine")
            )
        network = {s.where[1]: s for s in items.values() if s.mode == "nic"}
        self.assertEqual(sorted(network), expected["network"])
        for name, item in network.items():
            self.assertIs(type(item.target), int)
            self.assertEqual(
                (item.target, item.tier, item.scope),
                (int(name in expected["buffers"]), "experimental", "machine"),
            )
        for key, where, value, tier in [
            ("ntfs:lastaccess", "lastaccess", 1, "experimental"),
            ("hibernate:off", "hibernate", None, "manual"),
            ("tcp:restricted", "Internet", "Restricted", "experimental"),
            ("mma:MemoryCompression", "MemoryCompression", False, "manual"),
            ("mma:PageCombining", "PageCombining", False, "experimental"),
        ]:
            item = items[key]
            self.assertIs(type(item.target), type(value))
            self.assertEqual(
                (item.where, item.target, item.tier, item.scope), (where, value, tier, "machine")
            )
        bcd = next(s for s in items.values() if s.mode == "bcd")
        self.assertIs(bcd.target, True)
        self.assertEqual(bcd.tier, "manual")

    def test_adapter_restore_without_link_after_update(self):
        def nic(device, restore):
            return next(
                (s for s in inventory(restore=restore, devices=[device])[0].values() if s.mode == "nic"),
                None,
            )

        s = nic(prop(), False)
        for speed in (None, 0, 2500000000):
            device = prop(version="B", speed=speed, value="0")
            self.assertIsNone(nic(device, False))
            restored = nic(device, True)
            self.assertEqual(s.id, restored.id)
            with patch("machine.nic_data", return_value=[device]):
                with self.assertRaises(ValueError):
                    s.read()
                restored.write_checked(1, 0)
                script = self.ps.call_args.args[0]
                self.assertIn("RegistryKeyword -eq '*RSS'", script)
                self.assertIn("RegistryValue[0] -ne '0') {throw 'Property changed'}", script)
                self.assertIn(
                    "Set-NetAdapterAdvancedProperty -RegistryValue '1' -NoRestart -Confirm:$false",
                    script,
                )
                device["choices"] = ["0"]
                with self.assertRaises(ValueError):
                    restored.write_checked(1, 0)
        self.assertNotEqual(nic(prop(pnp="PCI-B"), True).id, s.id)

    def test_gpu_restore_with_ups_and_different_slot(self):
        def get(slot, desktop, instance, restore):
            pc = dict(desktop=desktop, display_slots=[slot], display_instances={slot: instance})
            with (
                patch("machine.reg.OpenKey"),
                patch("machine.reg.QueryInfoKey", return_value=(1, 0, 0)),
                patch("machine.reg.EnumKey", return_value=slot),
                patch("machine.reg.QueryValueEx", return_value=(r"PCI\VEN_10DE&DEV_1", 1)),
            ):
                return next(m.display_items(pc, restoring=restore), None)

        orig = get("0000", True, "pc1", False)
        self.assertIsNone(get("0001", False, "pc1", False))
        self.assertEqual(orig.id, get("0001", False, "pc1", True).id)
        self.assertNotEqual(orig.id, get("0001", False, "pc2", True).id)

    def test_legacy_desktop_before_signout(self):
        s = engine.Setting(
            "MenuShowDelay", "Test", "Delay", "", "", "", "registry", ("fake", "name"), [1, "120"]
        )
        previous = [1, "400"]
        row = dict(id=s.id, title="Delay", state="applied", when=1, before=previous, after=s.target)
        self.journal.insert(row)
        with (
            patch.object(s, "read", side_effect=[s.target, s.target, s.target, s.target, previous]),
            patch("engine.reg.CreateKeyEx"),
            patch("engine.reg.SetValueEx") as writer,
            patch("desktop.snapshot", return_value=(None, None, 400)),
            patch("desktop.spi", side_effect=AssertionError("already live")),
        ):
            self.journal.undo(s, row)
            self.assertEqual(writer.call_args.args[1:], ("name", 0, 1, "400"))

    def test_wrong_readback_is_not_success(self):
        s = machine("hklm", "key", 1)
        r = dict(id=s.id, title=s.title, when=1, before=0, after=1, scope="machine", state="applied")
        self.journal.insert(r)
        s.read = Mock(return_value=1)
        with self.assertRaisesRegex(ValueError, "verify restoration"):
            self.journal.undo(s, r)
        self.assertEqual(r["state"], "applied")
        s.read = Mock(return_value=3)
        with self.assertRaisesRegex(ValueError, "outside"):
            self.journal.check_undo(s, r)

    def test_offline_recovery(self):
        with (
            patch("netlab.adapter", side_effect=ValueError("offline")),
            patch("netlab.powershell") as ps,
        ):
            dns = netlab.Resolver(tuning.BALANCED, "Automatic")
            dns.recovering = True
            ps.return_value = "192.0.2.5"
            self.assertEqual(dns.read(), ["192.0.2.5"])
            self.assertIn("Interfaces\\'+$n[0].InterfaceGuid", ps.call_args.args[0])
            for key, value in [("rss", "Enabled"), ("tcp", "Normal")]:
                s = netlab.StackSetting(key)
                s.recovering = True
                ps.return_value = value
                self.assertEqual(s.read(), value)
                self.assertNotIn("Get-NetRoute", ps.call_args.args[0])
                self.assertIn("Get-DnsClientNrptPolicy", ps.call_args.args[0])
            s.legacy = True
            with patch("netlab.execute_reviewed") as write, self.assertRaisesRegex(ValueError, "2.3.1"):
                s.write_checked("Restricted", "Normal")
            write.assert_not_called()

    def test_configured_ac_value_not_effective_override(self):
        item = tuning.Overlay()
        with (
            patch("power_tuning._power") as api,
            patch("machine.capabilities", return_value=dict(ac=True)),
            patch("power_tuning._active", return_value=tuning.BALANCED),
        ):
            api.PowerGetUserConfiguredACPowerMode.return_value = 0
            api.PowerSetUserConfiguredACPowerMode.return_value = 0
            before = item.read()
            item.write_checked(item.target, before)
            api.PowerGetEffectiveOverlayScheme.assert_not_called()
            api.PowerSetUserConfiguredACPowerMode.assert_called_once()
            self.assertEqual(item.target, "ded574b5-45a0-4f42-8737-46345c09c238")
def oem_facts(name):
    """The registry entry the maker's installer leaves. Five helpers live in a driver package."""
    package, file = oem.PACKAGED.get(name.casefold(), ("", ""))
    home = rf"C:\Windows{oem.DRIVER_STORE}{package}_amd64_0123456789abcdef\{file}"
    return dict(ImagePath=home if package else rf"C:\Program Files\{name}\{name}.exe", Type=16)
