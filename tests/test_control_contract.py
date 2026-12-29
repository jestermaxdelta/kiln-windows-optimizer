"""Compare actual controls to checked-in literals. Each line is one typed control.

Columns in controls.jsonl are id, mode, address, type, target, and tiers in
the profiles below. A dash means the control does not apply. Dynamic IDs use
fixed example devices, commands and paths. Separate tests exercise readback,
transitions and every command boundary.
"""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import catalog
import driver_api
import engine
import machine
import netlab
import power_tuning as power
import senders
import tuning
import vendor

EXPECTED = Path(__file__).with_name("controls.jsonl")
PLAN = "11111111-2222-3333-4444-555555555555"
BASE = dict(
    build=26100,
    desktop=True,
    ac=True,
    x3d=False,
    small=False,
    ram=16 * 2**30,
    client=True,
    managed=False,
)
PROFILES = {
    "desktop": BASE,
    "laptop": dict(BASE, desktop=False, small=True, ram=8 * 2**30, touchpad=True),
    "battery": dict(BASE, ac=False, desktop=False),
    "x3d": dict(BASE, x3d=True),
    "unknown": dict(BASE, x3d=None),
    "managed": dict(BASE, managed=True, small=True, ram=8 * 2**30),
    "detected": dict(
        BASE, vrr=True, capture=True, slow_link=True, hags_supported=True, cooling_confirmed=True
    ),
    "win10": dict(BASE, build=19045),
    "win11": dict(BASE, build=22000),
    "22h2": dict(BASE, build=22621),
    "23h2": dict(BASE, build=22631),
}


def controls(pc):
    with (
        patch("catalog.LOCAL", Path(r"C:\Local")),
        patch("catalog.ROAM", Path(r"C:\Roaming")),
        patch("catalog.startup", return_value={"Example": "0" * 64}),
        patch("catalog.sys", getwindowsversion=lambda: SimpleNamespace(build=pc["build"])),
        patch(
            "catalog.senders.settings",
            return_value=[senders.make_item(n) for n in (*senders.NAMES, "FirefoxToast-12345678")],
        ),
        patch.object(Path, "exists", return_value=True),
    ):
        for item in catalog.catalog(
            {
                PLAN: "OEM",
                tuning.BALANCED: "Balanced",
                tuning.SAVER: "Saver",
                "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": "High",
                "e9a42b02-d5df-448d-aa00-03f14749eb61": "Ultimate",
            }
        ):
            yield tuning.classify(item, pc)
    yield from tuning.user_extras(pc)
    yield tuning.Overlay()
    yield from machine.registry_items(pc)
    for key in tuning.INDEX:
        yield tuning.classify(tuning.Index(PLAN, key), pc)
    for key, control in power._CONTROLS.items():
        for source in ("AC", "DC"):
            for value in control.choices(source):
                yield tuning.classify(power.PowerSetting(PLAN, key, source, value), pc)
    for key in netlab.STACK:
        yield netlab.StackSetting(key)
    for key in [*(ip for pair in netlab.PAIRS.values() for ip in pair), "Automatic"]:
        yield netlab.Resolver(PLAN, key)
    for choice in ("1", "2"):
        yield engine.gpu_item(r"C:\Games\Test.exe", choice)
    rows = [
        ("base", key, [512, True] if key == "cache" else [None, False], "fixture") for key in vendor.NV
    ]
    lib = MagicMock()
    (lib / "nvapi64.dll").is_file.return_value = True
    with (
        patch("engine.SYSTEM", lib),
        patch("vendor.query", return_value=rows),
        patch("vendor.shutil.disk_usage", return_value=SimpleNamespace(free=256 * 2**30)),
    ):
        yield from tuning.drivers(pc, {})
    for key in vendor.AMD:
        for value in (0, 1):
            yield vendor.DriverSetting("0" * 20, key, value)


def matrix():
    result = {}
    for index, pc in enumerate(PROFILES.values()):
        for item in controls(pc):
            address = item.where
            if item.mode == "power":
                control = power._CONTROLS[item.where[1]]
                address = (control.group, control.guid, item.where[2])
            if item.mode == "index":
                address = (item.control.group, item.control.guid, "AC")
            if item.mode == "driver":
                address = (item.key, driver_api.NV_IDS.get(item.key, driver_api.AMD_SLOTS.get(item.key)))
            kind = type(item.target).__name__
            if item.mode in ("registry", "gpu", "startup") and isinstance(item.target, list):
                kind = {1: "REG_SZ", 3: "REG_BINARY", 4: "REG_DWORD"}[item.target[0]]
            if item.mode == "hklm":
                kind = "REG_DWORD"
            key = json.dumps(
                [item.id, item.mode, address, kind, item.target], default=str, ensure_ascii=False
            )
            tiers = result.setdefault(key, ["-"] * len(PROFILES))
            if item.applies(pc):
                tiers[index] = item.tier
    return [json.loads(k) + [v] for k, v in sorted(result.items())]


class Controls(unittest.TestCase):
    def test_literal_matrix(self):
        data = [json.loads(line) for line in EXPECTED.read_text("utf8").splitlines()]
        actual = matrix()
        self.assertEqual(len(data), len(actual))
        for expected, observed in zip(data, actual):
            self.assertEqual(json.dumps(expected), json.dumps(observed), expected[0])

    def test_drivers(self):
        self.assertEqual(
            driver_api.NV_IDS,
            dict(
                cache=0x00AC8497,
                texture=0x00CE2691,
                refresh=0x0064B541,
                threads=0x20C1221E,
                limit=0x10835002,
                background=0x10835016,
                power=0x1057EB71,
                vsync=0x00A879CF,
            ),
        )
        self.assertEqual(
            driver_api.AMD_SLOTS,
            dict(lag=(3, 5), chill=(4, 8), boost=(5, 7), sharpen=(6, 7), sync=(7, 5)),
        )
        self.assertIn("Idle application", vendor.NV["background"][0])
        self.assertNotIn("compile", vendor.NV)
        self.assertEqual(tuning.INDEX["usb"][2], 0)

    def test_machine_inventory(self):
        expected = json.loads(EXPECTED.with_name("machine-controls.json").read_text("utf8"))
        self.assertEqual(sorted(machine.NEVER), expected["never"])
        self.assertEqual(sorted(machine.FEATURE), expected["features"])
        self.assertEqual(sorted(machine.LEAVES), expected["offered"])
        self.assertEqual(sorted(machine.NIC), expected["network"])
        self.assertEqual(sorted(machine.BUFFERS), expected["buffers"])
        self.assertEqual(sorted(machine.SERVICE), expected["services"])
        self.assertEqual(sorted(machine.LOW), expected["low"])
        self.assertEqual(sorted(machine.USER_TEMPLATES), expected["templates"])
        self.assertEqual(
            {key: list(value[1:3]) for key, value in netlab.STACK.items()}["tcp"][0], "Normal"
        )
        self.assertEqual(netlab.PAIRS, expected["dns"])
        self.assertEqual({k: [v[1], list(v[2])] for k, v in netlab.STACK.items()}, expected["stack"])
