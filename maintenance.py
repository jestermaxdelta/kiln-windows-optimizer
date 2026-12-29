"""Explicit, separate maintenance actions outside the settings journal."""

import ctypes as c
import stat
import time
from ctypes import wintypes as wt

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


def _delete_verified(path, previous):
    # DELETE + FILE_READ_ATTRIBUTES. Deny writers, rename and replacement until close.
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wt.HANDLE
    raw = kernel.CreateFileW(str(path), 0x10080, 1, None, 3, 0x200000, None)
    if raw == wt.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    handle = wt.HANDLE(raw)
    try:
        # BY_HANDLE_FILE_INFORMATION comprises thirteen DWORDs.
        info = (wt.DWORD * 13)()
        if not kernel.GetFileInformationByHandle(handle, info):
            raise c.WinError(c.get_last_error())
        mark = (
            info[11] << 32 | info[12],
            ((info[6] << 32 | info[5]) - 116444736000000000) * 100,
            info[8] << 32 | info[9],
        )
        if (
            mark != previous
            or info[10] != 1
            or info[0] & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_DIRECTORY)
        ):
            raise ValueError("The reviewed file was replaced.")
        delete = wt.BOOL(True)
        if not kernel.SetFileInformationByHandle(handle, 4, c.byref(delete), c.sizeof(delete)):
            raise c.WinError(c.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def delete_files(entries):
    freed = skipped = 0
    for path, previous in entries:
        try:
            if fingerprint(path) != previous:
                raise ValueError("Changed since scan")
            _delete_verified(path, previous)
            freed += previous[2]
        except (ValueError, OSError):
            skipped += 1
    done = len(entries) - skipped
    text = f"{done} file{'' if done == 1 else 's'} deleted, {freed / 1024**2:,.1f} MB."
    return text + f" Skipped {skipped} that changed or were in use."


def large_files(folder, cancel=None):
    """Read file metadata only. Do not descend through links or cloud placeholders."""
    import heapq
    import os
    from itertools import islice
    from pathlib import Path

    root = Path(folder)
    if (
        not root.is_absolute()
        or root.drive.startswith("\\")
        or c.windll.kernel32.GetDriveTypeW(root.anchor) not in (2, 3, 6)
    ):
        raise ValueError("Choose a local folder.")
    if root.resolve() != root:
        raise ValueError("Choose a local folder without junctions.")
    deadline = time.monotonic() + 20

    def walk():
        todo = [root]
        visited = 0
        while todo:
            if visited >= 10000 or time.monotonic() >= deadline or cancel and cancel.is_set():
                raise ValueError("Scan stopped at its safety limit. Select a smaller folder.")
            visited += 1
            base = todo.pop()
            try:
                if base.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                with os.scandir(base) as entries:
                    for entry in entries:
                        if (
                            len(todo) >= 10000
                            or time.monotonic() >= deadline
                            or cancel
                            and cancel.is_set()
                        ):
                            raise ValueError(
                                "Scan stopped at its safety limit. Select a smaller folder."
                            )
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
