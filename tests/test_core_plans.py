"""Deterministic review of representative PCs. No hardware, registry or helper writes."""

import hashlib
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import elevation
import engine
import power_tuning as power
import tuning
import workflows
from ui import model

GIB = 2**30
LAUNCHERS = {
    "Steam": r'"C:\Program Files (x86)\Steam\steam.exe" -silent',
    "Epic": r'"C:\Epic Games\EpicGamesLauncher.exe" -silent',
    "Battle.net": r'"C:\Battle.net\Battle.net.exe" --autostart',
    "GOG Galaxy": r'"C:\GOG Galaxy\GalaxyClient.exe" /launchViaAutoStart',
    "Riot": r'"C:\Riot Games\RiotClientServices.exe" --launch-product=riotclient',
    "Work sync": r'"C:\Apps\Sync.exe" /background',
}
PCS = {
    "8 GiB HDD laptop": dict(ram=8, desktop=False, spinning=True),
    "16 GiB NVIDIA gaming": dict(ram=16, nv=True, startup=LAUNCHERS),
    "64 GiB AMD X3D": dict(ram=64, x3d=True),
    "16 GiB office": dict(ram=16),
}
VISUALS = {"MinAnimate", "EnableTransparency", "TaskbarAnimations"}
COMMON = {
    "MenuShowDelay",
    "aspm",
    "service:DiagTrack",
    "service:PcaSvc",
}
DESKTOP = COMMON | VISUALS | {"min:AC:100", "epp:AC:0"}
# Never part of a preset, whatever the PC: they fight Game Boost, break devices or gain nothing measurable.
NEVER = {"hklm:power", "hklm:split", "usb"}
EXPECTED = {
    "8 GiB HDD laptop": (
        VISUALS | {"overlay:ac"},
        COMMON,
        {"storage", "background"},
    ),
    "16 GiB NVIDIA gaming": (
        set(),
        DESKTOP | {"parking", "driver:base:power:1"},
        {"startup"},
    ),
    "64 GiB AMD X3D": (set(), DESKTOP, set()),
    "16 GiB office": (set(), DESKTOP | {"parking"}, set()),
}


def simulate(
    *,
    ram=16,
    desktop=True,
    spinning=False,
    x3d=False,
    nv=False,
    startup=None,
    active=tuning.BALANCED,
    ac=True,
    managed=False,
    slow=False,
    cap=100,
    cache=10240,
    free=120,
    prefs=None,
    paging=0,
    client=True,
    maximum=False,
    boost=2,
    then=lambda plan: plan,
):
    pc = dict(
        build=26100,
        client=client,
        ram=ram * GIB,
        small=ram <= 8,
        desktop=desktop,
        ac=ac,
        managed=managed,
        slow_link=slow,
        x3d=x3d,
        storage=dict(spinning=spinning),
    )
    startup = startup or {}
    hashes = {
        name: hashlib.sha256(b"\x01" + command.encode()).hexdigest() for name, command in startup.items()
    }
    values = {
        "MinAnimate": [1, "1"],
        "EnableTransparency": [4, 1],
        "TaskbarAnimations": [4, 1],
        "MenuShowDelay": [1, "400"],
        "AppCaptureEnabled": [4, 1],
        "GameDVR_Enabled": [4, 1],
        **(prefs or {}),
    }

    def registry(path, name):
        return [1, startup[name]] if path == engine.RUN else values.get(name)

    indices = dict(parking=10, aspm=1, usb=1, boost=boost, idle=0)

    def index(item):
        if item.key not in indices:
            raise ValueError("No class 1 controls")
        return indices[item.key]

    def limits(plan, code, source, caps):
        if code not in ("min", "max", "epp") or source == "DC" and desktop:
            raise ValueError("Unavailable")
        return range(101)

    def read(plan, group, guid, source):
        return {power._CONTROLS[k].guid: v for k, v in {"max": cap, "min": 5, "epp": 50}.items()}[guid]

    services = dict(DiagTrack=2, PcaSvc=2, TrkWks=2, PhoneSvc=3, Fax=3, SysMain=2)

    def dword(path, name):
        if name == "Start":
            return services[path.rsplit("\\", 1)[1]]
        return {
            "Type": 16,
            "HiberbootEnabled": 1,
            "DisablePagingExecutive": paging,
            "NtfsDisableLastAccessUpdate": 2,
        }.get(name)

    driver = MagicMock()
    (driver / "nvapi64.dll").is_file.return_value = nv
    with ExitStack() as stack:

        def fake(name, value):
            stack.enter_context(patch(name, return_value=value))

        fake("machine.capabilities", pc)
        fake("tuning.network_capabilities", None)
        fake("engine.plans", {tuning.BALANCED: "Balanced", tuning.SAVER: "Power saver"})
        fake("engine.execute", active)
        fake("catalog.startup", hashes)
        fake("catalog.senders.settings", [])
        fake("engine.pref", None)
        fake("power_tuning._active", active)
        fake("power_tuning._capabilities", None)
        fake("tuning.Overlay.read", "00000000-0000-0000-0000-000000000000")
        fake("machine.display_items", [])
        fake("machine.nic_data", [])
        fake("machine.tcp_state", "Normal")
        fake("machine.hibernation", [1, 40])
        fake(
            "machine.psutil.win_service_iter",
            [SimpleNamespace(name=lambda k=k: k, display_name=lambda k=k: k) for k in services],
        )
        fake(
            "vendor.query",
            [
                ("base", k, [v, True] if v is not None else [None, False], "600.00")
                for k, v in dict(cache=cache, background=0, power=5).items()
            ],
        )
        fake("vendor.shutil.disk_usage", SimpleNamespace(free=free * GIB))
        stack.enter_context(patch("engine.SYSTEM", driver))
        stack.enter_context(patch("catalog.sys", getwindowsversion=lambda: SimpleNamespace(build=26100)))
        stack.enter_context(
            patch("desktop.snapshot", lambda k: (None, None, 400 if k == "MenuShowDelay" else 1))
        )
        stack.enter_context(patch("engine.registry", registry))
        stack.enter_context(patch("machine.dword", dword))
        stack.enter_context(patch("power_tuning._limits", limits))
        stack.enter_context(patch("power_tuning._read", read))
        stack.enter_context(patch("tuning.Index.read", index))
        return then(workflows.scan_plan(maximum=maximum))  # While the readers are still replaced


def selected(plan):
    return {
        c.setting.id.split(":", 2)[2] if c.setting.mode in ("power", "index") else c.setting.id
        for c in plan.choices
        if c.checked
    }


class CorePlans(unittest.TestCase):
    def test_stock_profiles(self):
        for label, pc in PCS.items():
            with self.subTest(label=label):
                plan, maximum = simulate(**pc), simulate(**pc, maximum=True)
                core, extra, advice = EXPECTED[label]
                self.assertEqual(selected(plan), core)
                self.assertEqual(selected(maximum), core | extra)
                self.assertEqual(set(plan.advice), advice)
                offered = {c.setting.id.split(":", 2)[2] if c.setting.mode in ("power", "index") else c.setting.id for c in maximum.choices}
                self.assertFalse(selected(maximum) & NEVER)
                self.assertLessEqual({"usb", "hklm:power"}, offered)  # Still there to try one at a time
                if not pc.get("desktop", True):  # Steady heat costs a laptop its own boost.
                    self.assertFalse(selected(maximum) & {"min:AC:100", "epp:AC:0", "parking", "parking1"})
                checked = [engine.control_key(c.setting) for c in maximum.choices if c.checked]
                self.assertEqual(len(checked), len(set(checked)))
                self.assertFalse(
                    any(
                        c.checked and c.setting.tier in ("manual", "experimental")
                        for c in maximum.choices
                    )
                )

    def test_the_window_ticks_what_the_engine_ticks(self):
        """One scan serves both choices on Home. Nothing the engine ticks may get lost on the way."""

        def shown(plan):
            ticks = {
                m: [c for c in workflows.select(plan, maximum=m) if c.checked] for m in (False, True)
            }
            names = {m: {c.setting.id for c in t} for m, t in ticks.items()}
            picks = {c.setting.id for _, c in model.single(model.inventory(plan), names)}
            return {m: selected(SimpleNamespace(choices=t)) for m, t in ticks.items()}, [
                names[m] - picks for m in names
            ]

        cases = [*PCS.values(), dict(active=tuning.SAVER, cap=85), dict(cap=85), dict(boost=5, ram=8)]
        for number, pc in enumerate(cases):
            with self.subTest(number=number):
                ticks, lost = simulate(**pc, then=shown)
                self.assertEqual(ticks[False], selected(simulate(**pc)))
                self.assertEqual(ticks[True], selected(simulate(**pc, maximum=True)))
                self.assertEqual(lost, [set(), set()])

    def test_signin(self):
        plan = simulate(startup={**LAUNCHERS, "Steam wrapper": r"cmd.exe /c Steam.exe"}, maximum=True)
        rows = [c for c in plan.choices if c.setting.mode == "startup"]
        self.assertEqual(
            {c.setting.title for c in rows if c.setting.impact}, set(LAUNCHERS) - {"Work sync"}
        )
        self.assertFalse(any(c.checked for c in rows))
        self.assertNotIn(
            "startup",
            simulate(startup={"Steam": "Steam.exe"}, prefs={"Steam": [3, "03" + "00" * 11]}).advice,
        )
        self.assertIn(tuning.RESTART_APPS, selected(simulate(ram=8, prefs={"RestartApps": [4, 1]})))
        self.assertNotIn(tuning.RESTART_APPS, selected(simulate(prefs={"RestartApps": [4, 1]})))

    def test_a_fast_menu_is_never_ticked(self):
        for stored in ("0", "20", "120"):
            with self.subTest(stored=stored):
                self.assertNotIn("MenuShowDelay", selected(simulate(prefs={"MenuShowDelay": [1, stored]}, maximum=True)))
        with patch("workflows.desktop.snapshot", lambda k: (None, None, 20)):  # Stored slow, but fast right now
            item = next(c.setting for c in simulate(maximum=True).choices if c.setting.id == "MenuShowDelay")
            with self.assertRaisesRegex(ValueError, "faster"):
                workflows.review(item, maximum=True, before=[1, "400"])

    def test_recording_and_windowed_require_evidence(self):
        prefs = {
            "HistoricalCaptureEnabled": [4, 1],
            "AutoGameModeEnabled": [4, 0],
            "DirectXUserGlobalSettings": [1, "Other=7;SwapEffectUpgradeEnable=0;"],
        }
        plan = simulate(prefs=prefs)
        self.assertEqual(
            selected(plan), {"HistoricalCaptureEnabled", "AutoGameModeEnabled", "dx:windowed"}
        )
        self.assertEqual(
            next(c.after for c in plan.choices if c.setting.id == "dx:windowed"),
            [1, "Other=7;SwapEffectUpgradeEnable=1;"],
        )
        for key in ("AppCaptureEnabled", "GameDVR_Enabled"):
            self.assertFalse(selected(simulate(prefs={key: None, "HistoricalCaptureEnabled": [4, 1]})))
        self.assertFalse(selected(simulate(prefs={"AutoGameModeEnabled": [4, 7]})))

    def test_plan_switch_precedes_controls(self):
        for maximum in (False, True):
            plan = simulate(active=tuning.SAVER, cap=85, maximum=maximum)
            self.assertIn("plan:" + tuning.BALANCED, selected(plan))
            self.assertFalse(
                any(c.checked and c.setting.mode in ("power", "index", "overlay") for c in plan.choices)
            )
        self.assertEqual(selected(simulate(cap=85)), {"max:AC:100"})
        for gate in (dict(ac=False), dict(managed=True)):
            self.assertFalse(selected(simulate(active=tuning.SAVER, cap=85, **gate)))
        self.assertNotIn("boost", selected(simulate(boost=5, maximum=True)))
        self.assertFalse(selected(simulate(active="11111111-1111-1111-1111-111111111111")))

    def test_unplugged_at_apply(self):
        choice = next(c for c in simulate(cap=85).choices if c.checked)
        history = Mock(rows=[])
        with patch("machine.capabilities", return_value={"ac": False}):
            (result,) = workflows.apply_batch(history, [choice])
        history.apply.assert_not_called()
        self.assertEqual(result.state, "externally changed")

    def test_shader_cache(self):
        key = "driver:base:cache:10240"
        self.assertIn(key, selected(simulate(nv=True, cache=1024)))
        self.assertIn(key, selected(simulate(nv=True, cache=5120, maximum=True)))
        for mb in (None, 0, 5120, 10240, 16384, 0xFFFFFFFF):
            self.assertNotIn(key, selected(simulate(nv=True, cache=mb)))
        self.assertNotIn(key, selected(simulate(nv=True, cache=512, free=18, maximum=True)))

    def test_repair_journal_and_restore(self):
        item = next(
            c.setting for c in simulate(ram=8, paging=1).choices if c.setting.id == "hklm:repair-paging"
        )
        cells = {item.where: 1}
        with (
            tempfile.TemporaryDirectory() as root,
            patch("elevation.authorized", return_value=True),
            patch("machine.dword", lambda *key: cells[key]),
            patch("machine.write_dword", cells.__setitem__),
        ):
            journal = engine.Journal(Path(root) / "test")
            entry = dict(id=item.id, uid="1" * 32, review=elevation.fingerprint(item, 1))

            def dispatch(verb, request):
                (result,) = elevation.dispatch(
                    dict(verb=verb, items=[request]), lambda undo: ({item.id: item}, {}), journal
                )
                return result["state"]

            self.assertEqual(dispatch("apply", entry), "restart pending")
            self.assertEqual(cells[item.where], 0)
            entry.pop("review")
            cells[item.where] = 2
            self.assertEqual(dispatch("undo", entry), "failed")
            self.assertEqual(cells[item.where], 2)
            cells[item.where] = 0
            self.assertEqual(dispatch("undo", entry), "restored")
            self.assertEqual(cells[item.where], 1)

    def test_old_pack_and_policy(self):
        key = "hklm:repair-paging"
        plan = simulate(ram=8, paging=1, slow=True)
        self.assertIn(key, selected(plan))
        self.assertFalse(any(k.startswith("hklm:DO") for k in selected(plan)))
        self.assertIn("delivery", plan.advice)
        item = next(c.setting for c in plan.choices if c.setting.id == key)
        self.assertEqual(item.wanted(1), 0)
        self.assertEqual(item.scope, "machine")
        for wrong in (None, 0, 2):
            with self.assertRaises(ValueError):
                item.wanted(wrong)
        for gate in (dict(client=False), dict(managed=True), dict(ram=16), dict(paging=None)):
            self.assertNotIn(key, selected(simulate(**{"ram": 8, "paging": 1, **gate})))


if __name__ == "__main__":
    for label, pc in PCS.items():
        plan = simulate(**pc)
        print(
            label,
            "\n  Optimize",
            sorted(selected(plan)),
            "\n  Maximum adds",
            sorted(selected(simulate(**pc, maximum=True)) - selected(plan)),
            "\n  Advice",
            plan.advice,
            "\n  Review",
            [c.setting.title for c in plan.choices if c.setting.mode == "startup" and c.setting.impact],
        )
