"""Explicit, separate maintenance actions outside the settings journal."""

import stat
import time

from engine import LOCAL

TEMP = LOCAL / "Temp"


def fingerprint(path, root=TEMP):
    if path.parent != root or path.suffix.lower() != ".tmp" or root.resolve() != root:
        raise ValueError("Outside the local temp folder")
    data = path.lstat()
    if (
        not stat.S_ISREG(data.st_mode)
        or data.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or data.st_nlink != 1
        or data.st_mtime > time.time() - 7 * 86400
        or not data.st_size
    ):
        raise ValueError("Not an old temporary file")
    return data.st_ino, data.st_mtime_ns, data.st_size


def old_files():
    found = []
    for path in TEMP.glob("*.tmp"):
        try:
            found.append((path, fingerprint(path)))
        except (ValueError, OSError):
            pass
    return sorted(found, key=lambda f: f[1][2], reverse=True)


def delete_files(entries):
    freed = skipped = 0
    for path, previous in entries:
        try:
            if fingerprint(path) != previous:
                raise ValueError("Changed since scan")
            path.unlink()
            freed += previous[2]
        except (ValueError, OSError):
            skipped += 1
    return f"Deleted {freed / 1024**2:,.2f} MiB. Skipped {skipped} changed or unavailable files."


def large_files(folder):
    """Read file metadata only. Do not descend through links or cloud placeholders."""
    import heapq
    import os
    from itertools import islice
    from pathlib import Path

    def walk():
        todo = [Path(folder)]
        while todo:
            base = todo.pop()
            try:
                if base.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                with os.scandir(base) as entries:
                    for entry in entries:
                        try:
                            data = entry.stat(follow_symlinks=False)
                            if data.st_file_attributes & (
                                stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE
                            ):
                                continue
                            if stat.S_ISDIR(data.st_mode):
                                todo.append(Path(entry.path))
                            elif stat.S_ISREG(data.st_mode):
                                yield data.st_size, entry.path
                        except OSError:
                            continue
            except OSError:
                continue

    # Keep a bounded scan even when pointed at a developer workspace.
    return heapq.nlargest(20, islice(walk(), 100000))
