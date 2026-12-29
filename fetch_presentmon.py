"""Build step. Download the pinned PresentMon release and verify it before anything can ship it.

Run after the tests:  python fetch_presentmon.py [folder]
The default folder, build/presentmon, is ignored by Git. The executable must never be committed.
"""

import sys
import urllib.request
from pathlib import Path

import bench
from engine import atomic


def fetch(folder=None, opener=urllib.request.urlopen):
    """Return the verified executable, downloading it only when needed."""
    folder = Path(folder or Path(__file__).parent / "build" / "presentmon")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "PresentMon.exe"
    if not target.is_file() or bench.digest(target) != bench.PRESENTMON_SHA256:
        with opener(bench.PRESENTMON_URL, timeout=60) as response:
            data = response.read(bench.PRESENTMON_SIZE + 1)
        if (
            len(data) != bench.PRESENTMON_SIZE
            or bench.hashlib.sha256(data).hexdigest() != bench.PRESENTMON_SHA256
        ):
            raise SystemExit("PresentMon download does not match the pinned release. Nothing was saved.")
        atomic(target, data)
    notice = Path(__file__).parent / "notices" / "PresentMon.txt"
    atomic(folder / "LICENSE.txt", notice.read_bytes())
    return target


if __name__ == "__main__":
    print(fetch(*sys.argv[1:2]))
