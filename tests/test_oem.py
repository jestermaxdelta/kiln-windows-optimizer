"""Intel and HP services: found by name, explained or warned about, and locked when the PC may need them."""

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import machine
import oem

APPS = "C:\\Program Files\\"
STORE = "C:\\Windows\\System32\\DriverStore\\FileRepository\\"


HP, INTEL = STORE + "hpcustomcapcomp.inf_amd64_0123456789abcdef\\", STORE + "igcc_dch.inf_amd64_0123456789abcdef\\"
HELPERS = {
    "HPAppHelperCap": HP + "x64\\AppHelperCap.exe",
    "HPDiagsCap": HP + "x64\\DiagsCap.exe",
    "HPNetworkCap": HP + "x64\\NetworkCap.exe",
    "HPSysInfoCap": HP + "x64\\SysInfoCap.exe",
    "igccservice": INTEL + "OneApp.IGCC.WinService.exe",
}
DISPLAYS = ("HP App Helper HSA Service", "HP Diagnostics HSA Service", "HP Network HSA Service", "HP System Info HSA Service", "Intel(R) Graphics Command Center Service")


@contextmanager
def real(found=None):
    """Windows lives in C:\\Windows and every path leads to itself, apart from the ones in `found`."""

    def resolved(path):
        answer = found.get(path, path) if isinstance(found, dict) else path
        if isinstance(answer, Exception):
            raise answer
        return answer

    with patch("oem.windows", return_value="C:\\Windows", create=True), patch("oem.resolved", side_effect=resolved, create=True), patch.dict("os.environ", SystemRoot="C:\\Windows"):
        yield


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
        for (name, path), display in zip(HELPERS.items(), DISPLAYS, strict=True):
            for written in (path, f'"{path}"', path.upper(), path.replace("C:\\Windows", "%SystemRoot%"), path.replace("C:\\Windows", "\\SystemRoot")):
                with self.subTest(written), real():
                    self.assertEqual(oem.judge(name, display, info(written)), "")
            with real():
                self.assertTrue(oem.judge(name, display, info(path, ErrorControl=2)))
                self.assertTrue(oem.judge(name, display, info(path), ["Fax"]))

    def test_the_exemption_is_for_one_exact_file(self):
        hp, intel = HP + "x64\\", INTEL
        for name, path in HELPERS.items():
            file = path.rpartition("\\")[2]
            folder = path.removesuffix(file)
            bad = [
                folder + "Other.exe",  # Another program in the right package
                *(p for n, p in HELPERS.items() if n != name),  # The program of another service
                APPS + "Other\\" + file, "C:\\Windows\\" + file, "C:\\Windows\\System32\\" + file,
                APPS + path[3:],  # The folder text below another root
                "D:" + path[2:],
                "C:\\Windows\\System32\\svchost.exe " + path, "C:\\Windows\\System32\\cmd.exe /c " + path, f'"C:\\Windows\\System32\\cmd.exe" /c "{path}"',
                path + " -k", f'"{path}" /service', f'"{path}', f'{path}"', f'""{path}""', f" {path}", f'" {path}"',
                folder + "..\\..\\other.inf_amd64_0123456789abcdef\\" + file, folder + "..\\x64\\" + file, folder + ".\\" + file, folder + "\\" + file,
                path + ":stream", path + ".", path + " ", path.replace("\\", "/"), "\\\\?\\" + path, "\\??\\" + path, "\\\\localhost\\C$" + path[2:],
                path.replace("_amd64_", "_x86_"), path.replace("_amd64_", "_amd64"), path.replace("0123456789abcdef", "54"), path.replace("0123456789abcdef", "0123456789abcdeg"),
                path.replace(".inf_", ".inf_x.inf_"), path.replace("FileRepository", "Temp"), path.replace("DriverStore", "DRIVER~1"),
                hp + "sub\\" + file, intel + "sub\\" + file, HP + "x86\\" + file, HP + file if name != "igccservice" else intel + "x64\\" + file,
                "%ProgramData%" + path[2:], "%OTHER%\\" + file, "System32" + path.partition("System32")[2], "", None, ["x"], 5,
            ]  # fmt: skip
            for value in bad:
                with self.subTest(name, path=value), real(value):
                    self.assertTrue(oem.judge(name, name, info(value)))

    def test_the_entry_has_to_be_an_ordinary_program(self):
        for name, path in HELPERS.items():
            for more in (dict(ServiceDll=path), dict(ServiceDll=APPS + "x.dll"), dict(ServiceDll=""), dict(Type=0x20), dict(Type=0x30), dict(Type=0x110), dict(Type=0x50), dict(Type="16"), dict(Type=None)):
                with self.subTest(name, **more), real():
                    self.assertTrue(oem.judge(name, name, info(path, **more)))

    def test_the_file_has_to_be_there_for_real(self):
        """A link or a moved folder can make the right text lead to another file."""
        for name, path in HELPERS.items():
            for found in (APPS + "x.exe", path.replace("0123456789abcdef", "fedcba9876543210"), "C:\\Moved" + path[10:], OSError("gone"), ValueError("no answer")):
                with self.subTest(name, found=found), real({path: found}):
                    self.assertTrue(oem.judge(name, name, info(path)))

    def test_a_windows_folder_that_is_a_link(self):
        """The driver store may lead elsewhere as a whole. Then the file has to be inside that same place."""
        moved = lambda p: "E:\\W" + p[10:]  # noqa: E731
        with patch("oem.windows", return_value="C:\\Windows", create=True), patch("oem.resolved", side_effect=moved, create=True):
            self.assertEqual(oem.judge("HPDiagsCap", "x", info(HELPERS["HPDiagsCap"])), "")

    def test_a_new_name_in_the_right_folder_stays_locked(self):
        with real():
            self.assertIn("part of a driver", oem.judge("HPNew", "HP New Service", info(HP + "x64\\New.exe")))
            self.assertIn("part of a driver", oem.judge("HPNew", "HP New Service", info(HELPERS["HPDiagsCap"])))

    def test_the_helper_looks_again_right_before_it_writes(self):
        name, path = "HPDiagsCap", HELPERS["HPDiagsCap"]
        service = SimpleNamespace(name=lambda: name, display_name=lambda: "HP Diagnostics HSA Service")
        with (
            patch("oem.psutil.win_service_iter", return_value=[service]), patch("oem.facts", lambda _: info(path)), patch("oem.check_dependents"),
            patch("machine.execute") as execute, patch("machine.service_state", return_value=[4, None]),
        ):  # fmt: skip
            with real({path: APPS + "x.exe"}), self.assertRaises(ValueError):
                machine.service_change(name, [4, None])
            execute.assert_not_called()
            with real():
                machine.service_change(name, [4, None])
            execute.assert_called_once()
            with real({path: APPS + "x.exe"}):
                machine.service_change(name, [2, None])  # Turning it back on is always allowed
            self.assertEqual(execute.call_count, 2)

    def test_real_paths_come_from_windows(self):
        folder = oem.windows()
        self.assertEqual(oem.resolved(folder + "\\System32\\..\\System32\\cmd.exe").casefold(), oem.resolved(folder).casefold() + "\\system32\\cmd.exe")
        with self.assertRaises(OSError):
            oem.resolved(folder + "\\System32\\no such file.exe")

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
