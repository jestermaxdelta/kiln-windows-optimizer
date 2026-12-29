"""Intel and HP services: found by name, explained or warned about, and locked when the PC may need them."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import machine
import oem

APPS = "C:\\Program Files\\"
STORE = "C:\\Windows\\System32\\DriverStore\\FileRepository\\"


def info(path=APPS + "Maker\\tool.exe", **more):
    return {"ImagePath": path, "Type": 16, **more}


class Names(unittest.TestCase):
    def test_words(self):
        for name, display in (
            ("DSAService", "Intel(R) Driver & Support Assistant"), ("IntelAudioService", "Audio Service"), ("jhi_service", "Intel(R) Dynamic Application Loader"),
            ("HPAppHelperCap", "HP App Helper HSA Service"), ("x", "HP Print Scan Doctor Service"), ("hp-tool", "Tool"), ("myHPService", "Helper"),
            ("x", "Hewlett-Packard Support"), ("INTEL_HELPER", "Helper"), ("Intel(R) TPM Provisioning Service", "Provisioning"),
        ):  # fmt: skip
            self.assertTrue(oem.named(name, display), (name, display))

    def test_letters_inside_other_names(self):
        for name, display in (
            ("shpamsvc", "Shared PC Account Manager"), ("hpatchmon", "Hotpatch Monitoring Service"), ("PhpService", "PHP FastCGI"), ("x", "Intelligent Scheduler"),
            ("hpc", "HPC Node Manager"), ("ShpTool", "Shipping helper"), ("Whp", "Windows Hypervisor Platform"), ("SynTPEnhService", "Synaptics"), ("x", "HPE Agent"),
            ("intelppm2", "Processor helper"),
        ):  # fmt: skip
            self.assertFalse(oem.named(name, display, APPS + "Other\\x.exe"), (name, display))

    def test_a_joined_hp_name_needs_hps_own_folder(self):
        self.assertTrue(oem.named("HPWMISVC", "Event utility", APPS + "HP\\HP System Event\\HPWMISVC.exe"))
        self.assertFalse(oem.named("HPWMISVC", "Event utility", APPS + "Other\\HPWMISVC.exe"))


class Judging(unittest.TestCase):
    def test_what_must_stay_on(self):
        for name, display, facts, why in (
            ("RstMwService", "Intel(R) Rapid Storage Technology Service", info(), "drives"),
            ("x", "Intel(R) Optane(TM) Memory Service", info(), "drives"),
            ("x", "HP Sure Start Service", info(), "starting the PC"),
            ("x", "Intel(R) PROSet/Wireless Event Log", info(), "network"),
            ("x", "Intel(R) Content Protection HDCP Service", info(), "screen"),
            ("x", "Intel(R) Dynamic Tuning service", info(), "cooling"),
            ("LMS", "Intel(R) Management and Security Application Local Management Service", info(), "security"),
            ("x", "HP Chipset Helper", info(), "drivers"),
            ("x", "HP Helper", info(STORE + "hp.inf\\helper.exe"), "part of a driver"),
            ("x", "HP Helper", info("C:\\Windows\\System32\\helper.exe"), "Windows folder"),
            ("x", "HP Helper", info(LaunchProtected=1), "protects"),
            ("x", "HP Helper", info(ErrorControl=3), "to start"),
            ("x", "HP Helper", info(Type=0x50), "every user"),
            ("x", "HP Helper", {}, "enough"),
        ):  # fmt: skip
            with self.subTest(display, facts=facts), patch.dict("os.environ", SystemRoot="C:\\Windows"):
                self.assertIn(why, oem.judge(name, display, facts))
        self.assertIn("Other services need it: Fax", oem.judge("x", "HP Helper", info(), ["Fax"]))

    def test_reviewed_names_do_not_override_machine_safety(self):
        for name, display, facts in (
            ("DSAService", "Intel Driver & Support Assistant", info(STORE + "a.exe")),
            ("DSAService", "Intel Rapid Storage", info()),
            ("IntelVMDService", "IntelVMDService", info()),
            ("HPHelper", "HP Helper", info(APPS + r"HP\Storage\a.exe")),
            ("HPHelper", "HP Helper", info(Group="SCSI Miniport")),
            ("HPHelper", "HP Helper", info(ErrorControl=2)),
            ("HPHelper", "HP Helper", info(Type=1)),
        ):
            with self.subTest(name=name, facts=facts):
                self.assertTrue(oem.judge(name, display, facts))

    def test_makers_own_driver_folder_does_not_lock_a_reviewed_helper(self):
        """HP and Intel install these helpers there on real PCs. Anything else in a driver folder stays locked."""
        hp, intel = STORE + "hpcustomcapcomp.inf_amd64_1f\\x64\\", STORE + "igcc_dch.inf_amd64_54\\"
        for name, display, path in (
            ("HPAppHelperCap", "HP App Helper HSA Service", hp + "AppHelperCap.exe"),
            ("HPDiagsCap", "HP Diagnostics HSA Service", hp + "DiagsCap.exe"),
            ("HPNetworkCap", "HP Network HSA Service", hp + "NetworkCap.exe"),
            ("HPSysInfoCap", "HP System Info HSA Service", hp + "SysInfoCap.exe"),
            ("igccservice", "Intel(R) Graphics Command Center Service", intel + "OneApp.IGCC.WinService.exe"),
        ):
            with self.subTest(name):
                self.assertEqual(oem.judge(name, display, info(path)), "")
                self.assertTrue(oem.judge(name, display, info(path, ErrorControl=2)))
                self.assertTrue(oem.judge(name, display, info(path), ["Fax"]))
                self.assertIn("part of a driver", oem.judge(name, display, info(STORE + "other.inf_amd64_1\\x.exe")))
        self.assertIn("part of a driver", oem.judge("HPNew", "HP New Service", info(hp + "New.exe")))

    def test_last_check_blocks_a_dependency_missing_from_the_scan(self):
        svc = oem.Service("DSAService", "Companion", True)
        with (
            patch("oem.scan", return_value=[svc]),
            patch("oem.check_dependents", side_effect=PermissionError("No service access")),
            patch("machine.execute") as execute,
        ):
            with self.assertRaises(PermissionError):
                machine.service_change(svc.name, [4, None])
            execute.assert_not_called()
            self.assertEqual(oem.check(svc.name, off=False), svc)

    def test_known_and_unknown_may_be_offered(self):
        self.assertEqual(oem.judge("DSAService", "Intel Driver & Support Assistant", info()), "")
        self.assertEqual(oem.judge("HPTechPulse", "HP TechPulse Core", info()), "")

    def test_every_known_service_says_what_it_does_and_what_stops(self):
        for name, (does, stops) in oem.KNOWN.items():
            self.assertTrue(does.endswith(".") and stops.endswith("."), name)
            self.assertNotRegex(does + stops, r"(?i)vendor|dependenc|this windows service")
        self.assertEqual(len({stops for _, stops in oem.KNOWN.values()}), len(oem.KNOWN))


class Scan(unittest.TestCase):
    SERVICES = {
        "DSAService": "Intel Driver & Support Assistant", "HPTechPulse": "HP TechPulse Core", "RstMwService": "Intel(R) Rapid Storage Technology Service",
        "HPWMISVC": "Event utility", "shpamsvc": "Shared PC Account Manager", "Spooler": "Print Spooler", "Broken": "HP Broken Service", "Client": "Some client",
        "HPNeeded": "HP Needed Service",
    }  # fmt: skip

    @staticmethod
    def read(name):
        if name == "Broken":
            raise PermissionError
        more = dict(DependOnService=["hpneeded"]) if name == "Client" else {}
        return info(APPS + ("HP\\x.exe" if name == "HPWMISVC" else "x.exe"), **more)

    def test_every_match_is_listed(self):
        found = {s.name: s for s in oem.scan(self.SERVICES, self.read)}
        self.assertEqual(set(found), {"DSAService", "HPTechPulse", "RstMwService", "HPWMISVC", "Broken", "HPNeeded"})
        self.assertEqual({n for n, s in found.items() if not s.reason}, {"DSAService", "HPTechPulse", "HPWMISVC"})
        self.assertEqual([n for n, s in found.items() if s.known], ["DSAService"])
        self.assertIn("Some client", found["HPNeeded"].reason)
        self.assertRegex(found["HPTechPulse"].id, "^service:oem-[0-9a-f]{24}$")

    def test_the_engine_offers_locks_and_refuses(self):
        """Discovery and the last check before the write agree, also inside the administrator helper."""
        services = [SimpleNamespace(name=lambda n=n: n, display_name=lambda d=d: d) for n, d in self.SERVICES.items()]
        pc, blocked = dict(desktop=True, ac=True, small=False, ram=2**34, managed=False, build=26100, client=True), {}
        states = {n: 2 for n in self.SERVICES}
        with (
            patch("machine.psutil.win_service_iter", return_value=services),
            patch("oem.psutil.win_service_iter", return_value=services),
            patch("oem.facts", self.read),
            patch("machine.dword", lambda path, name: {"Start": states.get(path.rpartition("\\")[2]), "Type": 16}.get(name)),
            patch("machine.registry_items", return_value=[]), patch("machine.display_items", return_value=[]), patch("machine.nic_data", return_value=[]),
            patch("machine.hibernation", return_value=None), patch("machine.tcp_state", return_value="Normal"),
        ):  # fmt: skip
            items = {s.where: s for s in machine.discover(pc, blocked) if s.mode == "service"}
            offered = {"DSAService", "HPTechPulse", "HPWMISVC"}
            self.assertEqual(set(items) & set(self.SERVICES) - {"Spooler"}, offered)
            for name in offered:
                self.assertEqual((items[name].tier, items[name].scope), ("manual", "machine"))
            self.assertIn(oem.UNKNOWN, items["HPTechPulse"].cost)
            self.assertEqual({s.name for s in pc["locked_services"].values()}, {"RstMwService", "Broken", "HPNeeded"})
            for key, svc in pc["locked_services"].items():
                self.assertIn(svc.reason, blocked[key])
            for name in ("RstMwService", "HPNeeded", "shpamsvc", "Client"):
                with self.assertRaises(ValueError):
                    machine.service_change(name, [4, None])


if __name__ == "__main__":
    unittest.main()
