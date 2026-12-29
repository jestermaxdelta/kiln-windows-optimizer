"""Rules run on made-up readings. The live test only reads."""

import copy
import re
import threading
import time
import unittest
from unittest.mock import patch

import boost
import engine
import hwcheck as hw
import netlab
import power_tuning
import vendor

GIB = hw.GIB
PLAN = "381b4222-f694-41f0-9685-ff5bb260df2e"


def module(**changes):
    return {
        "speed": 3200,
        "running": 3200,
        "size": 8 * GIB,
        "part": "X",
        "type": 26,
        "form": 8,
        **changes,
    }


def adapter(**changes):
    return {
        "name": "NVIDIA GeForce RTX 3060", "vendor": 4318, "device": 1, "subsystem": 1, "video": 12 * GIB,
        "luid": 7, "bar": 16 * GIB, "scheduling": (True, True), "msi": 1, **changes,
    }  # fmt: skip


def app(name, **changes):
    return {
        "name": name, "category": boost.OTHER, "locked": False, "processes": 1, "cpu": 0.0, "private": 0,
        "written": 0.0, "encode": 0.0, "gpu": 0.0, **changes,
    }  # fmt: skip


HEALTHY = {
    "displays": [
        {"device": "\\\\.\\DISPLAY1", "adapter": "x", "primary": True, "width": 1920, "height": 1080,
         "hertz": 144, "rates": [60, 143, 144]}
    ],
    "memory": {"modules": [module(), module()], "model": "Desk"},
    "commit": {"commit": 10 * GIB, "limit": 30 * GIB, "peak": 12 * GIB, "total": 16 * GIB, "available": 8 * GIB},
    "graphics": {"adapters": [adapter()], "saving": 7},
    "preferences": {"games": {}, "windowed": 1, "game_mode": 1},
    "power": {"plan": PLAN, "overlay": None, "plugged": True, "battery": False, "saver": False,
              "maximum": {"AC": 100, "DC": 100}},
    "storage": {"free": 200 * GIB, "total": 500 * GIB, "spinning": False},
    "security": {"memory_integrity": True},
    "leftovers": {"boot": ["NOEXECUTE=OPTIN"], "sysmain": 2, "cache": 0, "paging": 0, "trim": 0, "nvme": []},
    "tcp": {"level": 3, "managed": False},
    "firmware": {"date": "2024-01-08", "cpu": "AMD Ryzen 5 5600X 6-Core Processor", "tpm": True},
    "startup": [],
    "tasks": {"signin": [], "optimise": True},
    "activity": {"seconds": 5.0, "apps": {}, "games": [], "counters": True},
    "driver": {"vsync": None, "limit": 141, "vrr": True},
}  # fmt: skip


class Rules(unittest.TestCase):
    def ids(self, **changes):
        """Finding ids for a healthy PC with some readings replaced, without the status lines."""
        facts = copy.deepcopy(HEALTHY)
        for name, change in changes.items():
            facts[name] = {**facts[name], **change} if isinstance(change, dict) else change
        found, problems = hw.assess(facts)
        self.assertEqual(problems, [])
        for f in found:
            self.assertTrue(f.title and f.detail and f.measured and f.gain, f.id)
            self.assertTrue(f.source.startswith("https://"), f.id)
            self.assertIn(f.severity, hw.LEVELS)
            self.assertTrue(hw.valid_action(f.action), f"{f.id} {f.action}")
        self.found = {f.id: f for f in found}
        return [f.id for f in found if f.severity != "info"]

    def test_healthy_pc_has_nothing_to_fix(self):
        self.assertEqual(self.ids(), [])
        self.assertEqual(set(self.found), {"memory-integrity", "gpu-msi"})

    def test_unknown_is_never_a_problem(self):
        self.assertEqual(hw.assess({}), ([], []))
        self.assertEqual(hw.assess(dict.fromkeys(HEALTHY)), ([], []))
        blank = module(speed=0, running=0, part=None, size=None, form=None, type=None)
        self.assertEqual(
            self.ids(
                memory={"modules": [blank, blank]},
                graphics={"adapters": [adapter(bar=None, scheduling=None, msi=None)], "saving": None},
                preferences={"windowed": None, "game_mode": None},
                power={"plugged": None, "maximum": {"AC": 50, "DC": 50}, "overlay": None},
                storage={"spinning": None},
                leftovers=dict(boot=[], sysmain=None, cache=None, paging=None, trim=None, nvme=[]),
                tcp={"level": 9},
                tasks={"optimise": None},
                activity=None,
                startup=None,
                driver={"vsync": None, "limit": None, "vrr": None},
                displays=[{**HEALTHY["displays"][0], "hertz": 1, "rates": []}],
            ),
            [],
        )

    def test_refresh_rate(self):
        def at(hertz, *rates):
            screen = {**HEALTHY["displays"][0], "hertz": hertz, "rates": list(rates)}
            return self.ids(displays=[screen], driver=None)

        self.assertEqual(at(60, 60, 144), ["display-refresh:display1"])
        finding = self.found["display-refresh:display1"]
        self.assertEqual(finding.severity, "high")
        self.assertIn("6.9 ms instead of 16.7 ms", finding.gain)
        self.assertEqual(at(59, 59, 60), [])
        self.assertEqual(at(143, 143, 144), [])
        self.assertEqual(at(144, 60, 144), [])

    def test_ram_speed(self):
        def two(**changes):
            return self.ids(memory={"modules": [module(**changes), module(**changes)]})

        self.assertEqual(two(speed=3600, running=2133), ["ram-speed"])
        self.assertIn("may run", self.found["ram-speed"].title)
        # Firmware often repeats the running speed. The part number still names the kit.
        self.assertEqual(two(speed=2133, running=2133, part="CMK16GX4M2E3200C16"), ["ram-speed"])
        self.assertEqual(two(speed=4800, running=4800, part="KF560C36BBEK2-32"), ["ram-speed"])
        self.assertEqual(two(speed=2666, running=2666, part="F4-3600C16-8GVKC"), ["ram-speed"])
        self.assertEqual(two(speed=3200, running=1600), [])  # Clock reported instead of data rate
        self.assertEqual(two(speed=3200, running=0), [])
        self.assertEqual(two(speed=8533, running=6400, type=35), [])  # Soldered
        self.assertEqual(
            self.ids(memory={"modules": [module(speed=3600, running=2133)], "model": "VMware"}), []
        )

    def test_no_memory_modules_is_unknown(self):
        self.assertEqual(self.ids(memory={"modules": []}), [])

    def test_ram_amount(self):
        self.assertEqual(self.ids(memory={"modules": [module()]}), ["ram-single"])
        self.assertEqual(self.ids(memory={"modules": [module(type=35, form=0)]}), [])
        self.assertEqual(self.ids(commit={"total": 8 * GIB, "available": 4 * GIB}), ["ram-low"])
        self.assertEqual(self.ids(commit={"commit": 29 * GIB}), ["ram-pressure"])
        self.assertEqual(self.ids(commit={"commit": 20 * GIB, "available": GIB}), ["ram-pressure"])
        self.assertEqual(self.ids(commit={"limit": 16 * GIB, "pagefiles": []}), ["repair-pagefile"])
        # A tiny page file is not a missing one, and an unknown one is not a finding.
        for files in ([r"C:\pagefile.sys"], None):
            self.assertEqual(self.ids(commit={"limit": 16.06 * GIB, "pagefiles": files}), [])

    def test_page_files_are_read_not_guessed(self):
        for lists, expected in (
            ([[""], None], []),
            ([[], []], []),
            ([[r"?:\pagefile.sys"], None], [r"?:\pagefile.sys"]),
            ([[""], [r"\??\D:\pagefile.sys"]], [r"\??\D:\pagefile.sys"]),
            ([None, None], None),
        ):
            with patch("hwcheck.value", side_effect=lists):
                self.assertEqual(hw.page_files(), expected)
        with patch("hwcheck.value", side_effect=PermissionError):
            self.assertIsNone(hw.page_files())

    def test_resizable_bar(self):
        def card(name, bar=hw.CLASSIC_BAR):
            return self.ids(graphics={"adapters": [adapter(name=name, bar=bar)]})

        for name in ("NVIDIA GeForce RTX 4070 Ti", "AMD Radeon RX 6800 XT", "Intel(R) Arc(TM) A770 Graphics",
                     "Intel(R) Arc(TM) B580 Graphics", "NVIDIA GeForce RTX 5060 Laptop GPU"):  # fmt: skip
            self.assertEqual(card(name), ["gpu-rebar"], name)
            self.assertEqual(card(name, 16 * GIB), [])
            self.assertEqual(card(name, None), [])
        for name in ("NVIDIA GeForce GTX 1660", "NVIDIA GeForce RTX 2070", "AMD Radeon RX 580 Series",
                     "AMD Radeon RX Vega 11 Graphics", "AMD Radeon(TM) Graphics", "Intel(R) Arc(TM) Graphics",
                     "Intel(R) Arc(TM) 140V GPU (16GB)", "Intel(R) UHD Graphics 770"):  # fmt: skip
            self.assertEqual(card(name), [], name)

    def test_wrong_gpu(self):
        pair = {"adapters": [adapter(), adapter(name="AMD Radeon(TM) Graphics", luid=9)], "saving": 9}
        path = r"D:\steamapps\common\Hades\Hades.exe"
        chosen = {"games": {path: 1}}
        self.assertEqual(self.ids(graphics=pair, preferences=chosen), [f"gpu-choice:{path.lower()}"])
        action = self.found[f"gpu-choice:{path.lower()}"].action
        self.assertEqual(engine.resolve(action.target, []).id, action.target)
        self.assertEqual(self.ids(preferences=chosen), [])  # One adapter
        self.assertEqual(self.ids(graphics=pair, preferences={"games": {path: 2}}), [])
        for luid, gpu, expected in ((9, 60, 1), (7, 60, 0), (9, 1, 0), (None, 0, 0)):
            game = {"name": "Hades.exe", "path": path, "luid": luid, "gpu": gpu}
            self.assertEqual(len(self.ids(graphics=pair, activity={"games": [game]})), expected)
        # Seen on the fast card, so an old power saving choice proves nothing.
        game = {"name": "Hades.exe", "path": path, "luid": 7, "gpu": 90}
        self.assertEqual(self.ids(graphics=pair, preferences=chosen, activity={"games": [game]}), [])
        # Never seen running: Kiln may only say what is set.
        self.ids(graphics=pair, preferences=chosen)
        self.assertIn("is set to use", self.found[f"gpu-choice:{path.lower()}"].title)

    def test_power(self):
        self.assertEqual(self.ids(power={"maximum": {"AC": 85, "DC": 100}}), ["cpu-cap"])
        target = self.found["cpu-cap"].action.target
        self.assertEqual(power_tuning.resolve(target).id, target)
        self.assertEqual(self.ids(power={"plan": hw._SAVER_PLAN}), ["power-saver"])
        self.assertEqual(self.ids(power={"overlay": hw._SAVER_MODE}), ["power-saver"])
        self.assertEqual(self.ids(power={"saver": True}), ["power-saver"])
        self.assertEqual(self.ids(power={"saver": True, "plugged": False}), [])

    def test_storage_order(self):
        self.assertEqual(
            self.ids(storage={"spinning": True, "free": 4 * GIB}), ["system-hdd", "disk-space"]
        )
        self.assertEqual(self.ids(storage={"free": 15 * GIB}), ["disk-space"])
        self.assertEqual(self.found["disk-space"].severity, "medium")

    def test_security_is_only_ever_information(self):
        for on in (True, False):
            self.assertEqual(self.ids(security={"memory_integrity": on}), [])
            finding = self.found["memory-integrity"]
            self.assertEqual((finding.severity, finding.action.kind), ("info", "page"))
            self.assertIn("never changes", finding.detail)

    def test_windows_game_settings(self):
        self.assertEqual(self.ids(preferences={"game_mode": 0}), ["game-mode"])
        self.assertEqual(self.ids(preferences={"windowed": 0}), ["windowed-games"])
        off = {"adapters": [adapter(scheduling=(True, False))]}
        self.assertEqual(self.ids(graphics=off), ["hags"])
        self.assertEqual(self.ids(graphics={"adapters": [adapter(scheduling=(False, False))]}), [])

    def test_startup_counts_optional_entries_once(self):
        def entry(name, on=True, exe=""):
            return {"name": name, "source": "Your Run key", "on": on, "exe": exe}

        entries = [entry("Steam", exe="steam.exe"), entry("Steam", exe="steam.exe"), entry("Firefox"),
                   entry("Off", False), entry("LGHUB", exe="lghub.exe"), entry("SecurityHealth")]  # fmt: skip
        self.assertEqual(self.ids(startup=entries), [])
        task = {"signin": [{"name": "Updater", "on": True, "run": r"C:\X\up.exe"}], "optimise": True}
        apps = {"up.exe": app("up.exe", private=2 * GIB)}
        self.assertEqual(
            self.ids(startup=entries, tasks=task, activity={"apps": apps}), ["startup-load"]
        )
        finding = self.found["startup-load"]
        self.assertIn("3 optional", finding.title)
        self.assertIn("1 of the optional ones is running now, using 2,048 MB", finding.measured)
        self.assertEqual(finding.severity, "medium")

    def test_startup_leaves_protected_software_out(self):
        names = ("Discord.exe", "obs64.exe", "EasyAntiCheat.exe", "vgtray.exe", "MsMpEng.exe", "iCUE.exe",
                 "voicemeeter8x64.exe", "tailscale-ipn.exe", "parsecd.exe")  # fmt: skip
        entries = [{"name": n, "source": "Your Run key", "on": True, "exe": n.lower()} for n in names]
        self.assertEqual(self.ids(startup=entries), [])

    def test_background_use_must_be_observed(self):
        idle = {n: app(n) for n in ("obs64.exe", "medal.exe", "rtss.exe", "overwolf.exe", "chrome.exe")}
        self.assertEqual(self.ids(activity={"apps": idle}), [])
        busy = {
            "chrome.exe": app("chrome.exe", cpu=9.0),
            "dwm.exe": app("dwm.exe", cpu=9.0, category=boost.WINDOWS),
        }
        self.assertEqual(self.ids(activity={"apps": busy}), ["background-load"])
        self.assertIn("1 background app is", self.found["background-load"].title)
        game = [{"name": "chrome.exe", "path": "x", "luid": None, "gpu": 0}]
        self.assertEqual(self.ids(activity={"apps": busy, "games": game}), [])
        used = {"chrome.exe": app("chrome.exe", cpu=9.0, front=True)}  # You are looking at it.
        self.assertEqual(self.ids(activity={"apps": used}), [])
        encoding = {n: app(n, encode=3.0) for n in ("obs64.exe", "medal.exe")}
        self.assertEqual(self.ids(activity={"apps": encoding}), ["duplicate-recorders"])
        said = self.found["duplicate-recorders"]
        self.assertNotIn("recording", said.title)  # Encoding can also be a call or a stream.
        self.assertIn("may be", said.detail)

    def test_overlays_need_a_game_and_stay_a_possibility(self):
        game = [{"name": "game.exe", "path": "x", "luid": None, "gpu": 0}]
        drawing = {n: app(n, gpu=1.0) for n in ("rtss.exe", "overwolf.exe")}
        self.assertEqual(self.ids(activity={"apps": drawing}), [])
        self.assertEqual(self.ids(activity={"apps": drawing, "games": game}), ["duplicate-overlays"])
        self.assertIn("may be", self.found["duplicate-overlays"].title)
        panels = {n: app(n, cpu=0.6) for n in ("msiafterburner.exe", "radeonsoftware.exe")}
        self.assertEqual(self.ids(activity={"apps": panels, "games": game}), [])

    def test_sync_settings(self):
        on = {"vsync": 0x47814940, "vrr": False, "limit": 0}
        self.assertEqual(self.ids(driver=on), ["vsync-forced"])
        target = self.found["vsync-forced"].action.target
        self.assertEqual(vendor.resolve(target).id, target)
        self.assertEqual(self.ids(driver={**on, "vrr": None}), [])
        self.assertEqual(self.ids(driver={"vrr": True, "limit": 0}), ["vrr-cap"])
        self.assertIn("near 139 FPS", self.found["vrr-cap"].action.steps[0])
        self.assertEqual(self.ids(driver={"vrr": True, "limit": 144}), ["vrr-cap"])  # Same as the screen
        self.assertEqual(self.ids(driver={"vrr": True, "limit": 141}), [])
        self.assertEqual(self.ids(driver={"vrr": False, "limit": 0}), [])

    def test_ftpm_never_suggests_turning_it_off(self):
        old = {"date": "2021-08-10"}
        self.assertEqual(self.ids(firmware=old), ["amd-ftpm"])
        finding = self.found["amd-ftpm"]
        self.assertIn("Do not turn the TPM off", finding.detail)
        self.assertFalse(re.search("(disable|turn off).*TPM", " ".join(finding.action.steps), re.I))
        self.assertEqual(self.ids(firmware={**old, "tpm": False}), [])
        self.assertEqual(self.ids(firmware={"date": "2022-08-01"}), [])  # New enough to hold the fix
        for cpu, expected in (
            ("AMD Ryzen 7 5800X3D 8-Core Processor", True),
            ("AMD Ryzen 7 2700X", True),
            ("AMD Ryzen 7 5800H with Radeon Graphics", False),
            ("AMD Ryzen 7 1700X", False),
            ("AMD Ryzen 7 7800X3D 8-Core Processor", False),
            ("AMD Ryzen Threadripper 3970X", False),
            ("Intel(R) Core(TM) i7-9700K", False),
        ):
            self.assertEqual(hw.affected_ryzen(cpu), expected, cpu)

    def test_repairs(self):
        self.assertEqual(self.ids(leftovers={"sysmain": 4}), [])  # An SSD with enough RAM barely changes
        self.assertEqual(
            self.ids(leftovers={"sysmain": 4}, storage={"spinning": True}),
            ["system-hdd", "repair-sysmain"],
        )
        self.assertEqual(self.ids(leftovers={"trim": 1}), ["repair-trim"])
        self.assertEqual(self.ids(leftovers={"trim": 1}, storage={"spinning": None}), [])
        self.assertEqual(self.ids(leftovers={"trim": 1}, storage=None), [])
        self.assertEqual(self.ids(leftovers={"cache": 1}), ["repair-system-cache"])
        self.assertEqual(self.ids(leftovers={"nvme": ["735209102"]}), ["repair-nvme-override"])
        self.assertEqual(self.ids(leftovers={"paging": 1}), [])
        self.assertEqual(self.ids(tasks={"optimise": False}), ["repair-optimise"])
        self.assertEqual(self.ids(leftovers={"boot": ["DISABLEDYNAMICTICK", "USEPLATFORMCLOCK=NO"]}),
                         ["repair-boot-clock"])  # fmt: skip
        finding = self.found["repair-boot-clock"]
        self.assertTrue(finding.repair)
        self.assertIn("Run: bcdedit /deletevalue disabledynamictick", finding.action.steps)
        self.assertNotIn("useplatformclock", " ".join(finding.action.steps))
        self.ids(leftovers={"boot": ["USEPLATFORMCLOCK=YES"]})
        self.assertEqual(self.found["repair-boot-clock"].severity, "medium")

    def test_tcp_window(self):
        for level, severity in ((0, "high"), (1, "medium"), (2, "low")):
            self.assertEqual(self.ids(tcp={"level": level}), ["repair-tcp-window"])
            self.assertEqual(self.found["repair-tcp-window"].severity, severity)
        self.assertIn("168 Mbps", self.found["repair-tcp-window"].gain)
        self.assertEqual(self.ids(tcp={"level": 0, "managed": True}), [])
        self.assertIsNotNone(netlab.resolve("stack:tcp"))

    def test_one_broken_rule_does_not_hide_the_rest(self):
        facts = copy.deepcopy(HEALTHY)
        facts["displays"] = [{"nonsense": 1}]
        facts["storage"]["spinning"] = True
        found, problems = hw.assess(facts)
        self.assertIn("system-hdd", [f.id for f in found])
        self.assertIn("refresh: KeyError", problems)


class Running(unittest.TestCase):
    def test_probes_fail_alone(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def refuse():
            raise PermissionError("denied")

        def skip():
            raise hw.Unavailable("not here")

        seen = []
        probes = {
            "storage": (lambda: {**HEALTHY["storage"], "spinning": True}, 5),
            "memory": (lambda: release.wait(20) and {"modules": []}, 0.2),
            "tcp": (refuse, 5),
            "boot": (skip, 5),
            "driver": (lambda: None, 5),
        }
        started = time.monotonic()
        report = hw.scan(probes, progress=lambda *a: seen.append(a))
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual([f.id for f in report.findings], ["system-hdd"])
        states = {p.name: p.state for p in report.probes}
        self.assertEqual(states, {"storage": "ok", "memory": "timeout", "tcp": "failed",
                                  "boot": "unavailable", "driver": "unavailable"})  # fmt: skip
        self.assertEqual(len(report.unknown), 4)
        self.assertEqual(sorted(s[0] for s in seen), [1, 2, 3, 4, 5])
        release.set()
        time.sleep(0.05)
        self.assertNotIn("memory", report.facts)

    def test_reading_again_touches_only_what_a_setting_can_change(self):
        first = {**HEALTHY, "tcp": {"level": 1, "managed": False}}
        findings, _ = hw.assess(first)
        probes = tuple(hw.ProbeResult(n, "ok", 0.0) for n in hw.PROBES)
        fixed = {n: ((lambda n=n: HEALTHY[n]), 5) for n in hw.CHANGEABLE if n != "driver"}
        fixed["driver"] = (lambda: None, 5)
        forbidden = {n: (lambda: self.fail("Read without need"), 5) for n in hw.PROBES if n not in fixed}
        with patch.object(hw, "PROBES", {**forbidden, **fixed}):
            report = hw.again(hw.Report(tuple(findings), probes, first))
        self.assertIn("repair-tcp-window", {f.id for f in findings})
        self.assertNotIn("repair-tcp-window", {f.id for f in report.findings})
        self.assertEqual([p.name for p in report.probes], [p.name for p in probes])
        self.assertEqual([p.name for p in report.unknown], ["driver"])
        self.assertNotIn("driver", report.facts)  # Unknown now, so the old answer does not count

    def test_cancel(self):
        cancel, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        cancel.set()
        report = hw.scan({"storage": (lambda: release.wait(20), 60)}, cancel=cancel)
        self.assertEqual(report.probes[0].reason, "Cancelled.")

    def test_start_uses_another_thread(self):
        done, caller = threading.Event(), []

        def finished(report):
            caller.append((threading.current_thread(), report))
            done.set()

        hw.start(finished, probes={"security": (lambda: {"memory_integrity": True}, 5)})
        self.assertTrue(done.wait(5))
        self.assertIsNot(caller[0][0], threading.main_thread())
        self.assertEqual(caller[0][1].findings[0].id, "memory-integrity")

    def test_registry_refusal_is_not_absence(self):
        with (
            patch("hwcheck.reg.OpenKey", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            hw.value(1, "x", "y")
        with patch("hwcheck.reg.OpenKey", side_effect=FileNotFoundError):
            self.assertEqual(hw.value(1, "x", "y", 5), 5)
            self.assertEqual((hw.values(1, "x"), hw.subkeys(1, "x")), ({}, []))

    def test_boot_events_need_admin(self):
        with patch.object(hw.c.windll.shell32, "IsUserAnAdmin", return_value=0):
            with self.assertRaisesRegex(hw.Unavailable, "administrator"):
                hw.boot_events()
        xml = "<Data Name='BootTime'>41250</Data><Data Name='MainPathBootTime'>9000</Data>"
        with (
            patch.object(hw.c.windll.shell32, "IsUserAnAdmin", return_value=1),
            patch("hwcheck.engine.execute", return_value=xml),
        ):
            self.assertEqual(hw.boot_events(), {"milliseconds": [41250]})

    def test_startup_flags(self):
        for flag, on in ((b"\x02" + bytes(11), True), (b"\x06" + bytes(11), True), (None, True),
                         (b"\x03" + bytes(11), False), (b"\x07" + bytes(11), False)):  # fmt: skip
            self.assertEqual(hw._enabled(flag), on)

    def test_live_reads(self):
        """Fast local probes on whatever PC runs the tests, including a bare build machine."""
        names = ("displays", "commit", "graphics", "preferences", "power", "storage", "security", "leftovers",
                 "startup")  # fmt: skip
        with patch("subprocess.Popen", side_effect=AssertionError("No helper process expected")):
            report = hw.scan({n: hw.PROBES[n] for n in names})
        self.assertNotIn("failed", {p.state for p in report.probes}, report.probes)
        self.assertGreater(report.facts["commit"]["limit"], 0)
