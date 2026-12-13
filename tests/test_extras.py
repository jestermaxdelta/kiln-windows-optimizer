import unittest
import winreg as reg
from pathlib import Path
from unittest.mock import patch

import catalog
import extras
from engine import Setting

ASSETS = Path(__file__).resolve().parent.parent / "assets"
ALLOWED_GROUPS = set(catalog.GROUPS) | {"Input", "Focus"}
TEST_BUILDS = [17763, 18362, 19041, 19045, 22000, 22621, 22631, 26100]


def _norm_where(where):
    return (where[0].casefold(), where[1].casefold())


class ExtrasTests(unittest.TestCase):
    def test_contract_and_invariants_across_builds(self):
        svg_icons = {p.stem for p in ASSETS.glob("*.svg")}
        for group, (icon_name, desc) in extras.EXTRA_GROUPS.items():
            self.assertIn(group, {"Input", "Focus"})
            self.assertIn(icon_name, svg_icons)
            self.assertTrue(desc.strip())

        for build in TEST_BUILDS:
            items = extras.settings(build)
            self.assertIsInstance(items, list)
            if build >= 19045:
                self.assertGreaterEqual(len(items), 35, f"build {build} returned only {len(items)}")

            seen_ids = set()
            seen_where = set()
            groups_present = set()
            for item in items:
                self.assertIsInstance(item, Setting)
                self.assertEqual(item.mode, "registry")
                self.assertIsInstance(item.id, str)
                self.assertTrue(item.id.startswith("extra:"), item.id)
                self.assertNotIn(item.id, seen_ids, f"duplicate id {item.id} on build {build}")
                seen_ids.add(item.id)

                self.assertIn(item.group, ALLOWED_GROUPS, f"invalid group {item.group} on {item.id}")
                groups_present.add(item.group)

                self.assertIn(item.icon, svg_icons, f"missing asset icon {item.icon} on {item.id}")
                self.assertTrue(item.title.strip(), item.id)
                self.assertTrue(item.why.strip(), item.id)
                self.assertTrue(item.effect.strip(), item.id)
                self.assertTrue(item.note.strip(), item.id)

                self.assertIsInstance(item.where, tuple)
                self.assertEqual(len(item.where), 2)
                key, name = item.where
                self.assertTrue(isinstance(key, str) and key and not key.startswith("\\"), item.id)
                self.assertTrue(isinstance(name, str) and name, item.id)
                key_cf = key.casefold()
                self.assertFalse(key_cf.startswith(("hkcu\\", "hklm\\", "hkey_")), item.id)
                self.assertNotIn("\\policies\\", f"\\{key_cf}\\", f"policy key disallowed: {item.id}")

                norm = _norm_where(item.where)
                self.assertNotIn(norm, seen_where, f"duplicate registry target {item.where} on {build}")
                seen_where.add(norm)

                self.assertIsInstance(item.target, list)
                self.assertEqual(len(item.target), 2)
                kind, data = item.target
                self.assertIn(kind, (reg.REG_DWORD, reg.REG_SZ), item.id)
                if kind == reg.REG_DWORD:
                    self.assertIs(type(data), int, item.id)
                else:
                    self.assertIs(type(data), str, item.id)

                if item.where[1] == "Flags":
                    with self.assertRaises(ValueError):
                        item.wanted(None)
                    for flags in [511, 127, 63, 0, 1, 4, 8]:
                        self.assertEqual(
                            item.wanted([reg.REG_SZ, str(flags)]), [reg.REG_SZ, str(flags & ~4)]
                        )
                else:
                    self.assertEqual(item.wanted(None), item.target)
                self.assertTrue(item.location().startswith("HKCU\\"))
                self.assertEqual(item.describe(item.target), str(data))

            self.assertIn("Input", groups_present)
            self.assertIn("Focus", groups_present)
            self.assertIn("Windows", groups_present)
            self.assertIn("Privacy", groups_present)
            self.assertIn("Graphics", groups_present)
            self.assertIn("Apps", groups_present)

    def test_no_overlap_with_existing_catalog(self):
        added_for_build = extras.settings
        with (
            patch("catalog.startup", return_value={}),
            patch("catalog.extras.settings", return_value=[]),
        ):
            for win11, build in [(False, 19045), (True, 22000), (True, 22621), (True, 26100)]:
                with patch("catalog.WIN11", win11):
                    base = catalog.catalog({})
                base_ids = {s.id for s in base}
                base_where = {_norm_where(s.where) for s in base if s.mode == "registry"}

                added = added_for_build(build)
                self.assertGreater(len(added), 35)
                for item in added:
                    self.assertNotIn(item.id, base_ids, f"ID collides with catalog: {item.id}")
                    self.assertNotIn(
                        _norm_where(item.where),
                        base_where,
                        f"Registry target duplicates catalog: {item.id} -> {item.where}",
                    )

    def test_build_gates_win10_vs_win11(self):
        def ids_for(build):
            return {s.id for s in extras.settings(build)}

        win10_old = ids_for(17763)
        win10_1903 = ids_for(18362)
        win10_2004 = ids_for(19041)
        win10_22h2 = ids_for(19045)
        win11_21h2 = ids_for(22000)
        win11_22h2 = ids_for(22621)
        win11_23h2 = ids_for(22631)
        win11_24h2 = ids_for(26100)

        # Older Win10 gates
        self.assertNotIn("extra:privacy-msa-cloud-search-off", win10_old)
        self.assertIn("extra:privacy-msa-cloud-search-off", win10_1903)
        self.assertNotIn("extra:apps-restart-on-signin-off", win10_1903)
        self.assertIn("extra:apps-restart-on-signin-off", win10_2004)
        self.assertNotIn("extra:windows-alttab-windows-only", win10_2004)
        self.assertIn("extra:windows-alttab-windows-only", win10_22h2)

        # Win10-only controls
        win10_only = {
            "extra:focus-win10-start-suggestions-off",
            "extra:windows-win10-news-interests-off",
            "extra:windows-win10-hide-cortana",
            "extra:apps-win10-background-apps-off",
        }
        self.assertIn("extra:privacy-win10-bing-search-off", win10_1903)
        self.assertNotIn("extra:privacy-win10-bing-search-off", win10_2004)
        self.assertTrue(win10_only.issubset(win10_22h2))
        for b_ids in (win11_21h2, win11_22h2, win11_23h2, win11_24h2):
            self.assertTrue(win10_only.isdisjoint(b_ids))

        # Win11 21H2+ controls
        win11_base = {
            "extra:focus-win11-taskbar-flashing-off",
            "extra:windows-win11-explorer-compact",
            "extra:windows-win11-taskbar-left",
            "extra:windows-win11-snap-hover-off",
            "extra:windows-win11-explorer-cloud-off",
            "extra:privacy-win11-consent-borderless-capture",
        }
        self.assertTrue(win11_base.isdisjoint(win10_22h2))
        for b_ids in (win11_21h2, win11_22h2, win11_23h2, win11_24h2):
            self.assertTrue(win11_base.issubset(b_ids))

        # Chat button existed only on Win11 21H2/22H2
        self.assertNotIn("extra:windows-win11-hide-chat", win10_22h2)
        self.assertIn("extra:windows-win11-hide-chat", win11_21h2)
        self.assertIn("extra:windows-win11-hide-chat", win11_22h2)
        self.assertNotIn("extra:windows-win11-hide-chat", win11_23h2)

        # Win11 22H2+ controls
        win11_22h2_only = {
            "extra:focus-win11-start-account-notices-off",
            "extra:windows-win11-snap-top-bar-off",
            "extra:windows-win11-start-more-pins",
            "extra:windows-win11-explorer-recommended-off",
        }
        self.assertTrue(win11_22h2_only.isdisjoint(win11_21h2))
        self.assertTrue(win11_22h2_only.issubset(win11_22h2))
        self.assertTrue(win11_22h2_only.issubset(win11_23h2))

        # Win11 23H2+ controls
        win11_23h2_only = {
            "extra:focus-win11-start-promotions-off",
            "extra:windows-win11-taskbar-end-task",
        }
        self.assertTrue(win11_23h2_only.isdisjoint(win11_22h2))
        self.assertTrue(win11_23h2_only.issubset(win11_23h2))
        self.assertTrue(win11_23h2_only.issubset(win11_24h2))
        self.assertIn("extra:windows-win11-hide-copilot", win11_23h2)
        self.assertNotIn("extra:windows-win11-hide-copilot", win11_24h2)

        # TaskbarGlomLevel works on Win10 and Win11 23H2+, ignored on Win11 21H2/22H2
        self.assertIn("extra:windows-taskbar-never-combine", win10_22h2)
        self.assertNotIn("extra:windows-taskbar-never-combine", win11_21h2)
        self.assertNotIn("extra:windows-taskbar-never-combine", win11_22h2)
        self.assertIn("extra:windows-taskbar-never-combine", win11_23h2)

    def test_pure_definitions_no_machine_access(self):
        with (
            patch("winreg.OpenKey", side_effect=AssertionError("must not read registry")),
            patch("winreg.CreateKeyEx", side_effect=AssertionError("must not write registry")),
            patch("winreg.SetValueEx", side_effect=AssertionError("must not write registry")),
            patch("winreg.DeleteValue", side_effect=AssertionError("must not delete registry")),
            patch("sys.getwindowsversion", side_effect=AssertionError("must use build argument")),
        ):
            self.assertGreaterEqual(len(extras.settings(19045)), 35)
            self.assertGreaterEqual(len(extras.settings(26100)), 35)

    def test_wanted_rejects_mismatched_registry_type(self):
        for item in extras.settings(26100):
            wrong_kind = reg.REG_SZ if item.target[0] == reg.REG_DWORD else reg.REG_DWORD
            with self.assertRaises(ValueError):
                item.wanted([wrong_kind, "bad" if wrong_kind == reg.REG_SZ else 0])


if __name__ == "__main__":
    unittest.main()
