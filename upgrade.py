"""Import only recognised local records from earlier releases, once per user."""

import hashlib
import os
import shutil
import stat
import tempfile
from pathlib import Path

PROFILE_FORMAT = "kiln.settings.1"

# Fingerprints identify the previous on-disk folder and profile schema exactly.
# Never load records from another utility just because its filenames match.
PREVIOUS_DIRECTORY = "881c294e127c379a1e86b5f04ba2975348bd58552bd9ad659c2cc68f35a7bc8d"
PREVIOUS_PROFILE = "04914a4e161b5347aecdeb6a68c88caedd398e0287a3e38e3826f238dee62788"


def fingerprint(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def valid_format(value):
    return isinstance(value, str) and (
        value == PROFILE_FORMAT or fingerprint(value) == PREVIOUS_PROFILE
    )


def regular(path, kind):
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    return kind(info.st_mode)


def prepare_home(home, lock_factory):
    """Stage the entire copy before first use. Never merge or replace a current journal."""
    if home.exists():
        if not regular(home, stat.S_ISDIR):
            raise OSError("Invalid data directory")
        return
    parent = home.parent
    previous = next(
        (p for p in parent.iterdir() if fingerprint(p.name.casefold()) == PREVIOUS_DIRECTORY),
        None,
    )
    if previous is None:
        home.mkdir()
        return
    if not regular(previous, stat.S_ISDIR):
        raise OSError("Invalid previous data directory")

    lock = lock_factory(str(previous / "session.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        raise OSError("Another session is active")
    try:
        with tempfile.TemporaryDirectory(dir=parent, prefix="Kiln-upgrade-") as temp:
            stage = Path(temp) / "Kiln"
            stage.mkdir()
            for name in ("changes.json", "samples.json"):
                source = previous / name
                if os.path.lexists(source):
                    if not regular(source, stat.S_ISREG):
                        raise OSError("Invalid record")
                    shutil.copyfile(source, stage / name)
            receipts = previous / "removals"
            if os.path.lexists(receipts):
                if not regular(receipts, stat.S_ISDIR):
                    raise OSError("Invalid receipt directory")
                (stage / "removals").mkdir()
                for source in receipts.iterdir():
                    if source.suffix.casefold() == ".json":
                        if not regular(source, stat.S_ISREG):
                            raise OSError("Invalid receipt")
                        shutil.copyfile(source, stage / "removals" / source.name)
            # Windows rename refuses a destination created by another session.
            stage.rename(home)
    finally:
        lock.unlock()
