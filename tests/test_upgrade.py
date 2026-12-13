import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import upgrade


class Upgrade(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "Kiln"
        self.previous = self.home.with_name("Earlier")
        self.lock = Mock()
        self.factory = Mock(return_value=self.lock)
        directory = patch.object(upgrade, "PREVIOUS_DIRECTORY", upgrade.fingerprint("earlier"))
        directory.start()
        self.addCleanup(directory.stop)

    def test_new_install(self):
        upgrade.prepare_home(self.home, self.factory)
        self.assertEqual(list(self.home.iterdir()), [])
        self.factory.assert_not_called()

    def test_preserves_originals_and_never_overwrites_newer_data(self):
        self.previous.mkdir()
        (self.previous / "removals").mkdir()
        files = ["changes.json", "samples.json", "removals/receipt.json"]
        for name in files + ["other.txt", "removals/ignore.exe"]:
            (self.previous / name).write_bytes(name.encode())
        upgrade.prepare_home(self.home, self.factory)
        self.lock.unlock.assert_called_once()
        for name in files:
            self.assertEqual((self.home / name).read_bytes(), name.encode())
            self.assertTrue((self.previous / name).is_file())
        self.assertFalse((self.home / "other.txt").exists())
        self.assertFalse((self.home / "removals/ignore.exe").exists())
        current = self.home / "changes.json"
        current.write_bytes(b"updated")
        upgrade.prepare_home(self.home, self.factory)
        self.assertEqual(current.read_bytes(), b"updated")
        self.factory.assert_called_once()

    def test_in_use_or_interrupted_copy_can_retry(self):
        self.previous.mkdir()
        (self.previous / "samples.json").write_bytes(b"{")
        self.lock.tryLock.return_value = False
        with self.assertRaises(OSError):
            upgrade.prepare_home(self.home, self.factory)
        self.assertFalse(self.home.exists())
        self.lock.tryLock.return_value = True
        with patch("upgrade.shutil.copyfile", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                upgrade.prepare_home(self.home, self.factory)
        self.assertFalse(self.home.exists())
        self.lock.unlock.assert_called_once()
        upgrade.prepare_home(self.home, self.factory)
        self.assertEqual((self.home / "samples.json").read_bytes(), b"{")

    def test_schema_only_accepts_current_and_exact_previous_identifier(self):
        self.assertTrue(upgrade.valid_format("kiln.settings.1"))
        with patch.object(upgrade, "PREVIOUS_PROFILE", upgrade.fingerprint("old.settings.1")):
            self.assertTrue(upgrade.valid_format("old.settings.1"))
            self.assertFalse(upgrade.valid_format("other.settings.1"))
            self.assertFalse(upgrade.valid_format(None))
