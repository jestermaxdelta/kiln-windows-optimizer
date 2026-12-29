import copy
import json
import unittest
from unittest.mock import patch

import debloat

MS = "8wekyb3d8bbwe"
VCLIBS = f"Microsoft.VCLibs.140.00_14.0.33519.0_x64__{MS}"


def pkg(name, version="1.2.3.0", publisher=MS, signature="Store", deps=(), **extra):
    row = {
        "Name": name,
        "FullName": f"{name}_{version}_x64__{publisher}",
        "Family": f"{name}_{publisher}",
        "Version": version,
        "Publisher": "CN=Test",
        "PublisherId": publisher,
        "Architecture": "X64",
        "Signature": signature,
        "NonRemovable": False,
        "Framework": False,
        "Location": "C:\\Program Files\\WindowsApps\\" + name,
        "Dependencies": list(deps),
    }
    row.update(extra)
    return row


class FakeHost:
    """Stands in for PowerShell: answers the inventory query and records removals."""

    def __init__(self, rows, removes=True):
        self.rows, self.removes, self.calls = rows, removes, []

    def __call__(self, code, timeout=25):
        self.calls.append(code)
        if "Remove-AppxPackage" in code:
            full = code.split("'")[1]
            if self.removes:
                self.rows = [r for r in self.rows if r["FullName"] != full]
            return ""
        if "Get-AppxPackage" in code:
            return json.dumps(self.rows)
        raise AssertionError("unexpected command: " + code)

    def removed(self):
        return [c for c in self.calls if "Remove-AppxPackage" in c]


def host_rows():
    return [
        pkg("Microsoft.BingNews", deps=[VCLIBS]),
        pkg("Microsoft.WindowsCalculator"),
        pkg("Microsoft.VCLibs.140.00", "14.0.33519.0", Framework=True),
        pkg("Microsoft.WindowsStore"),
        pkg("Microsoft.Windows.ShellExperienceHost", signature="System", NonRemovable=True),
        pkg("Microsoft.Xbox.TCUI"),
        pkg("Microsoft.HEIFImageExtension"),
        pkg("Microsoft.ZuneVideo", signature="Developer"),
        pkg("Microsoft.People", publisher="abcdefghjkmnp"),
        pkg("Contoso.Unknown", publisher="abcdefghjkmnp"),
        pkg("SpotifyAB.SpotifyMusic", publisher="zpdnekdrzrea0"),
        pkg("Microsoft.BingWeather"),
        pkg("Contoso.Plugin", deps=[f"Microsoft.BingWeather_1.2.3.0_x64__{MS}"]),
    ]


DESKTOP = [
    {
        "Key": "{A}",
        "Scope": "machine",
        "DisplayName": "7-Zip",
        "DisplayVersion": "24.08",
        "Publisher": "Igor Pavlov",
        "EstimatedSize": 5120,
    },
    {
        "Key": "{B}",
        "Scope": "machine (32-bit)",
        "DisplayName": "7-Zip",
        "DisplayVersion": "24.08",
        "Publisher": "Igor Pavlov",
    },
    {"Key": "{C}", "Scope": "machine", "DisplayName": "Runtime", "SystemComponent": 1},
    {"Key": "{D}", "Scope": "machine", "DisplayName": "Patch", "ParentKeyName": "Office"},
    {"Key": "KB500", "Scope": "machine", "DisplayName": "Hotfix"},
    {"Key": "{E}", "Scope": "machine", "DisplayName": "Update 1", "ReleaseType": "Update"},
    {"Key": "{F}", "Scope": "user", "DisplayVersion": "1.0"},
    {"Key": "Game", "Scope": "user", "DisplayName": "Game", "WindowsInstaller": 1},
]


class Tests(unittest.TestCase):
    def setUp(self):
        self.host = FakeHost(host_rows())
        for target, value in [
            ("debloat.powershell", self.host),
            ("debloat._registry_rows", lambda: copy.deepcopy(DESKTOP)),
        ]:
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)

    def by_package(self):
        return {e["package"]: e for e in debloat.inventory() if e["kind"] == "store"}

    def test_catalog_is_curated_and_consistent(self):
        self.assertGreaterEqual(len(debloat.CATALOG), 140)
        cats = set()
        for name, spec in debloat.CATALOG.items():
            self.assertIn(spec["tier"], ("light", "review"), name)
            self.assertTrue(spec["display"] and spec["description"] and spec["consequence"], name)
            self.assertNotIn(name, debloat.PROTECTED_APPS)
            self.assertFalse(name.startswith(debloat.PROTECTED_PREFIXES), name)
            self.assertRegex(name, r"^[A-Za-z0-9.\-]{3,50}$")
            cats.add(spec["category"])
        self.assertGreaterEqual(len(cats), 8)
        self.assertEqual(debloat.CATALOG["Microsoft.BingNews"]["publisher_id"], MS)
        self.assertIsNone(debloat.CATALOG["SpotifyAB.SpotifyMusic"]["publisher_id"])

    def test_inventory_contract(self):
        items = debloat.inventory()
        self.assertEqual(len({e["id"] for e in items}), len(items))
        for e in items:
            for key in ("id", "name", "package", "version", "category", "tier", "reason", "kind"):
                self.assertIsInstance(e[key], str, key)
            self.assertIsInstance(e["removable"], bool)
            self.assertIn(e["tier"], ("light", "review", "protected"))
            self.assertIn(e["kind"], ("store", "desktop"))
        self.assertEqual([e["kind"] for e in items], sorted((e["kind"] for e in items), reverse=True))
        self.assertTrue(all("Get-AppxPackage" in c for c in self.host.calls))
        self.assertFalse(self.host.removed())

    def test_store_classification(self):
        apps = self.by_package()
        news = apps["Microsoft.BingNews"]
        self.assertEqual(
            (news["tier"], news["removable"], news["name"]), ("light", True, "Microsoft News")
        )
        self.assertEqual(news["dependencies"], [VCLIBS])
        calc = apps["Microsoft.WindowsCalculator"]
        self.assertEqual((calc["tier"], calc["removable"]), ("review", True))
        self.assertTrue(apps["SpotifyAB.SpotifyMusic"]["removable"])
        vclibs = apps["Microsoft.VCLibs.140.00"]
        self.assertEqual((vclibs["tier"], vclibs["category"]), ("protected", "Framework"))
        self.assertEqual(vclibs["required_by"], ["Microsoft.BingNews"])
        for name in [
            "Microsoft.WindowsStore",
            "Microsoft.Windows.ShellExperienceHost",
            "Microsoft.Xbox.TCUI",
            "Microsoft.HEIFImageExtension",
        ]:
            self.assertEqual((apps[name]["tier"], apps[name]["removable"]), ("protected", False), name)
        weather = apps["Microsoft.BingWeather"]
        self.assertEqual((weather["tier"], weather["removable"]), ("protected", False))
        self.assertIn("Contoso.Plugin", weather["reason"])
        for name, word in [
            ("Microsoft.ZuneVideo", "outside"),
            ("Microsoft.People", "Publisher"),
            ("Contoso.Unknown", "curated"),
        ]:
            self.assertFalse(apps[name]["removable"], name)
            self.assertEqual(apps[name]["tier"], "review")
            self.assertIn(word, apps[name]["reason"])
        self.assertFalse(apps["Contoso.Unknown"]["known"])

    def test_single_object_and_empty_output(self):
        with patch("debloat.powershell", lambda c, timeout=0: json.dumps(host_rows()[0])):
            self.assertEqual([e["package"] for e in debloat.store_apps()], ["Microsoft.BingNews"])
        with patch("debloat.powershell", lambda c, timeout=0: ""):
            with self.assertRaises(debloat.DebloatError):
                debloat.store_apps()

    def test_desktop_inventory_is_review_only(self):
        apps = [e for e in debloat.inventory() if e["kind"] == "desktop"]
        self.assertEqual([a["name"] for a in apps], ["7-Zip", "7-Zip", "Game"])
        self.assertTrue(all(not a["removable"] and a["tier"] == "review" for a in apps))
        self.assertEqual(apps[0]["package"], "Igor Pavlov")
        self.assertEqual(apps[0]["size_mb"], 5.0)
        self.assertTrue(apps[2]["msi"])
        self.assertEqual(apps[0]["action"], "ms-settings:appsfeatures")
        self.assertFalse(any(e["kind"] == "desktop" for e in debloat.inventory(desktop=False)))

    def test_remove_happy_path(self):
        news = self.by_package()["Microsoft.BingNews"]
        self.assertIsNone(debloat.remove(news))
        self.assertEqual(self.host.removed(), [f"Remove-AppxPackage -Package '{news['full_name']}'"])
        self.assertNotIn("Microsoft.BingNews", self.by_package())

    def test_remove_refuses_drift(self):
        news = self.by_package()["Microsoft.BingNews"]
        for key, value in [
            ("version", "9.9.9.9"),
            ("publisher_id", "abcdefghjkmnp"),
            ("signature", "Developer"),
            ("family", "x"),
            ("architecture", "Arm64"),
        ]:
            with self.subTest(key=key), self.assertRaises(debloat.DebloatError):
                debloat.remove(dict(news, **{key: value}))
        self.host.rows[0]["Version"] = "1.2.3.1"  # updated in place, same full name
        with self.assertRaisesRegex(debloat.DebloatError, "changed"):
            debloat.remove(news)
        self.host.rows = [r for r in self.host.rows if r["Name"] != "Microsoft.BingNews"]
        with self.assertRaisesRegex(debloat.DebloatError, "no longer"):
            debloat.remove(news)
        self.assertFalse(self.host.removed())

    def test_remove_refuses_unlisted_protected_and_forged(self):
        apps = self.by_package()
        for name in [
            "Microsoft.WindowsStore",
            "Microsoft.VCLibs.140.00",
            "Contoso.Unknown",
            "Microsoft.BingWeather",
            "Microsoft.ZuneVideo",
            "Microsoft.People",
        ]:
            with self.subTest(name=name), self.assertRaises(debloat.DebloatError):
                debloat.remove(apps[name])
        news = apps["Microsoft.BingNews"]
        forged = [
            dict(news, kind="desktop"),
            dict(news, package="Microsoft.BingWeather"),
            dict(news, id="store:Microsoft.BingNews"),
            dict(news, full_name=news["full_name"] + "' ; Remove-Item C:\\ ;'"),
            dict(news, full_name="Microsoft.BingWeather" + news["full_name"][18:]),
            [news],
        ]
        for bad in forged:
            with self.assertRaises(debloat.DebloatError):
                debloat.remove(bad)
        for e in debloat.inventory():
            if e["kind"] == "desktop":
                with self.assertRaises(debloat.DebloatError):
                    debloat.remove(e)
        self.assertFalse(self.host.removed())

    def test_remove_verification_failure(self):
        self.host.removes = False
        news = self.by_package()["Microsoft.BingNews"]
        with self.assertRaisesRegex(debloat.DebloatError, "still reports"):
            debloat.remove(news)
        self.assertEqual(len(self.host.removed()), 1)

    def test_remove_propagates_powershell_failure(self):
        news = self.by_package()["Microsoft.BingNews"]

        def failing(code, timeout=25):
            if "Remove-AppxPackage" in code:
                raise RuntimeError("0x80073CFA removal failed")
            return json.dumps(self.host.rows)

        with patch("debloat.powershell", failing), self.assertRaisesRegex(RuntimeError, "80073CFA"):
            debloat.remove(news)


if __name__ == "__main__":
    unittest.main()
