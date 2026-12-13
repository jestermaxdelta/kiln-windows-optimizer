import ctypes
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import driver_api as api
import engine
import vendor as v

TOKEN = api.identity(b"sample gpu")


class DriverTests(unittest.TestCase):
    def test_abi_and_choices(self):
        self.assertEqual(ctypes.sizeof(api.NVValue), 12320)
        self.assertEqual(set(api.NV_IDS), set(v.NV))
        self.assertEqual(set(api.AMD_SLOTS), set(v.AMD))
        for key in (*v.AMD, *v.NV):
            for choice in v.choices(key):
                item = v.DriverSetting(TOKEN if key in v.AMD else "base", key, int(choice))
                self.assertEqual(engine.resolve(item.id, []).target, item.target)
                self.assertTrue(item.describe(item.target))

    def test_reject_unsupported(self):
        for key in (
            "driver:base:lag:1",
            "driver:base:vsync:0",
            "driver:base:limit:999",
            "driver:base:threads:3",
            "driver:base:nope:0",
        ):
            self.assertIsNone(engine.resolve(key, []))
        for key, value in [
            ("chill", 1),
            ("limit", [True, False]),
            ("power", [5, 1]),
            ("limit", [-1, True]),
        ]:
            self.assertFalse(v.valid(key, value))

    def test_journal_driver_changes(self):
        for args, initial in [
            (("base", "threads", 0), [2, True]),
            ((TOKEN, "boost", 1), False),
            (("base", "limit", 120), [157, False]),
        ]:
            entry = v.DriverSetting(*args)
            current = initial

            def query(brand, edit=None):
                nonlocal current
                if edit:
                    device, option, prior, new = edit
                    self.assertEqual((device, option), entry.where)
                    self.assertEqual(prior, current)
                    current = new
                return [(*entry.where, current, "GPU")]

            with TemporaryDirectory() as d, patch.object(v, "query", side_effect=query):
                journal = engine.Journal(Path(d) / "journal.json")
                journal.apply(entry, initial)
                self.assertEqual(current, entry.target)
                journal = engine.Journal(journal.path)
                journal.undo(engine.resolve(entry.id, []), journal.rows[0])
                self.assertEqual(current, initial)

    def test_amd_conflict(self):
        fake = MagicMock()
        fake.read.return_value = True
        with self.assertRaisesRegex(ValueError, "conflict"):
            api.Radeon.write(fake, "gpu", "chill", True)
        fake.feature.assert_not_called()

    def test_nv_default_restore(self):
        fake = MagicMock()
        api.Nvidia.write(fake, "threads", [2, True])
        self.assertEqual([c.args[0] for c in fake.call.call_args_list], [0x53F0381E, 0xFCBC7E14])

    @patch("driver_api.Nvidia")
    def test_nv_drift(self, nv):
        session = nv.return_value.open.return_value.__enter__.return_value
        session.read.return_value = [1, False]
        with self.assertRaisesRegex(ValueError, "changed"):
            api.inspect_driver("nv", ("base", "threads", [2, False], [0, False]))
        session.write.assert_not_called()

    @patch("driver_api.Radeon")
    def test_amd_device_replaced(self, amd):
        session = amd.return_value.open.return_value.__enter__.return_value
        session.devices.return_value = [(1, "other", "Radeon")]
        with self.assertRaisesRegex(ValueError, "no longer"):
            api.inspect_driver("amd", (TOKEN, "boost", False, True))
        session.write.assert_not_called()

    @patch("vendor.query")
    def test_malformed_undo(self, query):
        item = v.DriverSetting("base", "limit", 60)
        with self.assertRaises(ValueError):
            item.write_checked([99999, False], item.target)
        query.assert_not_called()
