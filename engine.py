"""Local, per-user settings. Each edit has a compare-and-swap inverse."""

import ctypes
import functools
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
import winreg as reg
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

import psutil

import desktop
import helper_bootstrap

LOCAL = Path(os.environ["LOCALAPPDATA"])
ROAM = Path(os.environ["APPDATA"])
HOME = LOCAL / "Kiln"
SYSTEM = Path(os.environ["SystemRoot"]) / "System32"
CV = r"Software\Microsoft\Windows\CurrentVersion"
RUN = CV + r"\Run"
APPROVED = CV + r"\Explorer\StartupApproved\Run"
GRAPHICS = r"Software\Microsoft\DirectX\UserGpuPreferences"
GUID = r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}"


def execute(program, *args, timeout=12, encoding="oem"):
    result = subprocess.run(
        [str(SYSTEM / program), *args],
        capture_output=True,
        env=helper_bootstrap.child_environment(),
        timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise RuntimeError(
            (result.stderr or result.stdout).decode(encoding, "replace")[:450]
            or f"{program} failed ({result.returncode})"
        )
    return result.stdout.decode(encoding, "replace")


def powershell(code, timeout=25):
    return execute(
        r"WindowsPowerShell\v1.0\powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        "$ErrorActionPreference='Stop'; $env:PSModulePath=$PSHOME+'\\Modules'; [Console]::OutputEncoding="
        "[Text.UTF8Encoding]::new($false); " + code,
        timeout=timeout,
        encoding="utf-8",
    )


def plans():
    data = execute("powercfg.exe", "/list")
    return {guid.lower(): name for guid, name in re.findall(r"(" + GUID + r")\s+\((.*)\)", data)}


def atomic(path, data, original=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fp:
        tmp = Path(fp.name)
        fp.write(data)
        fp.flush()
        os.fsync(fp.fileno())
    try:
        if original is not None and path.read_bytes() != original:
            raise ValueError("File changed during review. Refresh and try again.")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def registry(key, name):
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, key) as handle:
            value, kind = reg.QueryValueEx(handle, name)
            return [kind, value.hex() if kind == reg.REG_BINARY else value]
    except FileNotFoundError:
        return None


def startup():
    result = {}
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN) as key:
            for i in range(reg.QueryInfoKey(key)[1]):
                name, value, kind = reg.EnumValue(key, i)
                if name and kind in (reg.REG_SZ, reg.REG_EXPAND_SZ):
                    raw = value.encode()
                    result[name] = hashlib.sha256(bytes([kind]) + raw).hexdigest()
    except FileNotFoundError:
        pass
    return result


def pref(path, desired=..., expected=...):
    discord = path.suffix == ".json"
    key = "enableHardwareAcceleration" if discord else "ui.hardware_acceleration"
    raw = path.read_bytes()
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    text = raw.decode("utf-8-sig")
    if discord:

        def unique(items):
            if len(items) != len(dict(items)):
                raise ValueError("Duplicate preferences")
            return dict(items)

        obj = json.loads(text, object_pairs_hook=unique)
        if type(obj) is not dict or (key in obj and type(obj[key]) is not bool):
            raise ValueError("Unexpected Discord settings format")
        if expected is not ... and obj.get(key) != expected:
            raise ValueError("Preference changed during review.")
        if desired is ...:
            return obj.get(key)
        if desired is None:
            obj.pop(key, None)
        else:
            obj[key] = desired
        text = json.dumps(obj, ensure_ascii=False, indent=2)
    else:
        lines = text.splitlines(keepends=True)
        hits = [i for i, line in enumerate(lines) if line.strip().startswith(key)]
        if len(hits) > 1 or hits and lines[hits[0]].strip() not in (key + "=false", key + "=true"):
            raise ValueError("Unexpected Spotify preferences format")
        current = lines[hits[0]].strip().endswith("true") if hits else None
        if expected is not ... and current != expected:
            raise ValueError("Preference changed during review.")
        if desired is ...:
            return current
        if hits:
            i = hits[0]
            if desired is None:
                lines.pop(i)
            else:
                lines[i] = re.sub("true|false", str(desired).lower(), lines[i])
        elif desired is not None:
            nl = "\r\n" if "\r\n" in text else "\n"
            lines.insert(0, key + "=" + str(desired).lower() + nl)
        text = "".join(lines)
    atomic(path, bom + text.encode("utf8"), raw)


_expected = ContextVar("expected", default=...)
_operation = ContextVar("operation", default=None)
_mutations = threading.RLock()


def serialized(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _mutations:
            return fn(*args, **kwargs)

    return wrapper


@dataclass
class Setting:
    id: str
    group: str
    title: str
    why: str
    effect: str
    icon: str
    mode: str
    where: object
    target: object
    note: str = "Sign out and back in if Windows does not refresh immediately."

    tier: str = "experimental"
    scope: str = "user"
    activation: str = "sign out"
    cost: str = ""
    evidence: tuple = (
        "preference",
        "https://learn.microsoft.com/windows/apps/develop/settings/settings-windows-11",
    )
    gate: object = None
    impact: int = 0

    def __post_init__(self):
        if not self.cost:
            self.cost = self.why
        if self.id in desktop.FIELDS or self.mode == "plan":
            self.activation = "immediate"
        elif self.mode in ("pref", "driver", "gpu"):
            self.activation = "relaunch"

    @property
    def needs_reboot(self):
        return self.activation == "reboot"

    @property
    def needs_sign_out(self):
        return self.activation == "sign out"

    def applies(self, pc):
        return self.id != "TaskbarDa" and (not self.gate or self.gate(pc))

    def verify(self, value):
        if self.read() != value:
            raise ValueError("Verification failed. Check History before retrying.")
        if self.mode in ("plan", "overlay") or (_operation.get() or {}).get("live_verified"):
            return "effective"
        return "restart pending" if self.needs_reboot or self.needs_sign_out else "stored"

    def read(self):
        if self.mode == "plan":
            return re.search(GUID, execute("powercfg.exe", "/getactivescheme"))[0].lower()
        if self.mode == "pref":
            return pref(self.where)
        if self.mode == "startup":
            command = registry(RUN, self.where[1])
            if not command or command[0] not in (reg.REG_SZ, reg.REG_EXPAND_SZ):
                raise ValueError("The launch command changed or was removed.")
            raw = command[1].encode()
            if not getattr(self, "legacy", False):
                raw = bytes([command[0]]) + raw
            if hashlib.sha256(raw).hexdigest() != self.id.split(":")[1]:
                raise ValueError("The launch command changed or was removed.")
        return registry(*self.where)

    def wanted(self, before):
        if self.id == "MenuShowDelay" and before and before[0] == reg.REG_SZ:
            if not re.fullmatch("[0-9]{1,10}", before[1]):
                raise ValueError("Unknown menu delay.")
            if int(before[1]) <= int(self.target[1]):
                return before
        if self.id in {
            "extra:input-sticky-keys-shortcut",
            "extra:input-filter-keys-shortcut",
            "extra:input-toggle-keys-shortcut",
        }:
            # SKF / FKF / TKF_HOTKEYACTIVE. Preserve accessibility preferences.
            if (
                not before
                or before[0] != reg.REG_SZ
                or not re.fullmatch("[0-9]{1,10}", before[1])
                or int(before[1]) > 0xFFFFFFFF
            ):
                raise ValueError("Review the shortcut directly in Windows accessibility settings.")
            return [reg.REG_SZ, str(int(before[1]) & ~4)]
        if self.mode == "gpu":
            if before and before[0] != reg.REG_SZ:
                raise ValueError("Unsupported graphics preference")
            parts = [
                s
                for s in (before[1] if before else "").split(";")
                if s and not s.lower().startswith("gpupreference=")
            ]
            return [reg.REG_SZ, ";".join(parts + ["GpuPreference=" + self.target, ""])]
        if self.mode == "startup":
            if before and (
                before[0] != reg.REG_BINARY
                or len(before[1]) != 24
                or before[1][:2] not in ("02", "03", "06", "07")
            ):
                raise ValueError("Managed or unknown startup state")
            if before and before[1][:2] in ("06", "07"):
                return [reg.REG_BINARY, ("07" if before[1][:2] == "06" else "06") + before[1][2:]]
            if before and before[1][:2] == "03":
                return [reg.REG_BINARY, "020000000000000000000000"]
        if self.mode == "registry" and before and before[0] != self.target[0]:
            raise ValueError("Unexpected registry type")
        return self.target

    def describe(self, value):
        if self.mode == "plan":
            return value
        if value is None:
            return "Default (unset)"
        if self.mode == "pref":
            return "Acceleration on" if value else "Acceleration off"
        if self.mode == "startup":
            return "Disabled" if value[1][:2] in ("03", "07") else "Enabled"
        return str(value[1])

    def location(self):
        if self.mode == "pref":
            return str(self.where)
        if self.mode == "plan":
            return "Windows power plan • powercfg /setactive"
        return "HKCU\\" + "\\".join(self.where)

    def ready(self):
        if self.mode == "pref":
            app = "Discord" if self.where.suffix == ".json" else "Spotify"
            if any(
                (p.info["name"] or "").lower() == app.lower() + ".exe"
                for p in psutil.process_iter(["name"])
            ):
                raise ValueError(f"Quit {app} completely, including the tray icon, and try again.")

    def write_checked(self, value, expected):
        if self.read() != expected:
            raise ValueError("Setting changed during review.")
        token = _expected.set(expected)
        try:
            self.write(value)
        finally:
            _expected.reset(token)

    def write(self, value):
        expected = _expected.get()
        self.ready()
        if self.mode == "plan":
            if value not in plans():
                raise ValueError("That power plan no longer exists.")
            if expected is not ... and self.read() != expected:
                raise ValueError("Power plan changed during review.")
            execute("powercfg.exe", "/setactive", value)
        elif self.mode == "pref":
            pref(self.where, value, expected)
        else:
            key, name = self.where
            row = _operation.get()
            if expected is not ... and self.read() != expected:
                raise ValueError("Setting changed before the write.")
            if row and self.id in desktop.FIELDS:
                undo = value == row["before"]
                live = desktop.snapshot(self.id)[2]
                if undo and "live_before" not in row and value is not None:
                    # Version one wrote storage only. The previous session may still be live.
                    row["live_before"] = desktop.field(self.id, value)
                if (
                    undo
                    and live not in (desktop.field(self.id, expected), row.get("live_before"))
                    and not ("live_before" not in row and value is None)
                ):
                    raise ValueError("Live desktop setting changed before restore.")
                if not undo and (
                    live != row.get("live_before") or self.id == "MenuShowDelay" and live < int(value[1])
                ):
                    raise ValueError("The live preference changed or is already faster.")
            with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, key, 0, reg.KEY_SET_VALUE) as handle:
                if value is None:
                    reg.DeleteValue(handle, name)
                else:
                    kind, data = value
                    reg.SetValueEx(
                        handle, name, 0, kind, bytes.fromhex(data) if kind == reg.REG_BINARY else data
                    )
            if row is not None and self.id in desktop.FIELDS:
                undo = value == row["before"]
                live = row.get("live_before")
                if not undo or live is not None or value is not None:
                    target = live if undo and live is not None else desktop.field(self.id, value)
                    previous = desktop.field(self.id, expected) if undo else live
                    desktop.activate(self.id, target, previous)
                    row["live_verified"] = True
            if self.mode == "startup":
                ctypes.windll.shell32.SHChangeNotify(0x8000000, 0, None, None)


    def in_use(self, row):
        """Does Windows use row["before"] right now, and not just store it? None when that cannot be read."""
        if self.id in desktop.FIELDS:
            before = None if row["before"] is None else desktop.field(self.id, row["before"])
            session = row.get("live_before", before)
            if session is None:
                return None  # Version one did not record what the session used without a stored value.
            live = desktop.snapshot(self.id)[2]
            # Signing in again loads the stored value, also when the session had used another one.
            return live == session or live == before != desktop.field(self.id, row["after"])
        # A plan index only works after the plan is applied again, and nothing says whether that happened.
        return False if self.mode in ("power", "index") else None

    def settle(self, row):
        """The stored value is back already. Make Windows use it too, or raise."""
        if self.id in desktop.FIELDS:
            session = row.get("live_before")
            if session is None:
                session = desktop.field(self.id, row["before"])
            desktop.activate(self.id, session, desktop.field(self.id, row["after"]))
        elif self.mode in ("power", "index"):
            import power_tuning

            power_tuning.reapply(self.where[0])
            return
        if self.in_use(row) is False:
            raise ValueError(NOT_LIVE)


NOT_LIVE = "Stored preference restored, session still differs."


class StorageError(OSError):
    """The durable history could not be updated. Stop the entire batch."""


def logon_id():
    # TOKEN_STATISTICS starts with TokenId, AuthenticationId, both LUIDs.
    handle = ctypes.c_void_p()
    if not ctypes.windll.advapi32.OpenProcessToken(ctypes.c_void_p(-1), 8, ctypes.byref(handle)):
        return None
    try:
        stats = (ctypes.c_uint64 * 16)()
        size = ctypes.c_ulong()
        if ctypes.windll.advapi32.GetTokenInformation(
            handle, 10, stats, ctypes.sizeof(stats), ctypes.byref(size)
        ):
            return stats[1]
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)
    return None


HISTORY_LIMIT = 16 * 1024**2


def valid_row(r):
    """Every field that any page or the undo code reads must have the type it expects."""
    return (
        isinstance(r, dict)
        and all(isinstance(r.get(k), str) and r[k] for k in ("id", "title"))
        and type(r.get("when")) is int
        and 0 <= r["when"] <= 32503680000
        and r.get("state") in ("pending", "applied", "restored")
        and all(k in r for k in ("before", "after"))
        and (
            not r["id"].startswith("plan:")
            or all(isinstance(r[k], str) and re.fullmatch(GUID, r[k]) for k in ("before", "after"))
        )
        and all(
            r.get(k) is None or isinstance(r[k], str)
            for k in ("uid", "control", "batch", "verification", "error", "driver")
        )
        and all(isinstance(r.get(k, ""), str) for k in ("activation", "tier", "scope"))
        and (r.get("batch_size") is None or type(r["batch_size"]) is int and r["batch_size"] > 0)
        and type(r.get("version", 1)) is int
        and (r.get("logon") is None or type(r["logon"]) is int)
        and (
            r.get("restore_pending") is None
            or type(r["restore_pending"]) is int
            and r["restore_pending"] >= 0
        )
        and isinstance(r.get("intermediate", []), list)
    )


class Journal:
    def __init__(self, path=HOME / "changes.json"):
        self.path = path
        if path.exists() and path.stat().st_size > HISTORY_LIMIT:
            raise ValueError("The history file is larger than 16 MiB")
        self.raw = path.read_bytes() if path.exists() else None
        try:
            self.rows = json.loads(self.raw) if self.raw is not None else []
        except RecursionError as exc:
            raise ValueError("Invalid history file") from exc
        self.error = ""
        if not isinstance(self.rows, list) or not all(map(valid_row, self.rows)):
            raise ValueError("Invalid history file")

        for i, row in enumerate(self.rows):
            if not row.get("uid"):
                row["uid"] = hashlib.sha256(f"{i}:{row}".encode()).hexdigest()[:32]
        if len({r["uid"] for r in self.rows}) != len(self.rows):
            raise ValueError("Duplicate history identifier")

    @classmethod
    def recover(cls, path=HOME / "changes.json"):
        try:
            return cls(path)
        except (ValueError, OSError) as exc:
            j = cls.__new__(cls)
            j.path, j.rows = path, []
            j.error = f"History is read-only. Preserve and repair {path}. {exc}"
            return j

    def save(self):
        if self.error:
            raise StorageError(self.error)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.raw is None and self.path.exists():
            raise StorageError("History appeared on disk. Reload first.")
        data = json.dumps(self.rows, indent=2, allow_nan=False).encode()
        atomic(self.path, data, self.raw)
        self.raw = data

    def insert(self, row):
        self.rows.insert(0, row)
        try:
            self.save()
        except Exception as exc:
            self.rows.pop(0)
            raise StorageError(str(exc)) from exc

    def update(self, row, **changes):
        old = row.copy()
        row.update(changes)
        try:
            self.save()
        except Exception as exc:
            row.clear()
            row.update(old)
            raise StorageError(str(exc)) from exc

    def available(self, setting):
        if self.error:
            raise StorageError(self.error)
        if any(
            r["state"] == "pending"
            and (r["id"] == setting.id or row_control(r) == control_key(setting))
            for r in self.rows
        ):
            raise ValueError("Resolve the pending change in History first.")

    @serialized
    def apply(self, setting, before, batch=None, batch_size=None, *, uid=None):
        self.available(setting)
        if setting.scope == "machine":
            from elevation import authorized

            if not authorized():
                raise PermissionError("Machine changes require the administrator batch.")
        if setting.id == "TaskbarDa":
            raise ValueError("Use Windows Taskbar settings. This value can be protected.")
        if setting.tier == "manual" and (batch or batch_size):
            raise ValueError("Review this change individually.")
        after = setting.wanted(before)
        if before == after:
            raise ValueError("Already set.")
        if setting.mode in ("dns", "stack", "nic"):
            setting.recovering = False
        if setting.mode == "stack":
            setting.legacy = False
        setting.ready()
        if setting.read() != before:
            raise ValueError("This setting changed during review. Refresh and try again.")
        row = dict(
            id=setting.id,
            title=setting.title,
            when=int(time.time()),
            before=before,
            after=after,
            state="pending",
            uid=uid or uuid.uuid4().hex,
            batch=batch or uuid.uuid4().hex,
            batch_size=batch_size or 1,
            tier=setting.tier,
            scope=setting.scope,
            activation=setting.activation,
            version=2,
            logon=logon_id() if setting.needs_sign_out else None,
            control=control_key(setting),
        )
        if hasattr(setting, "driver"):
            row["driver"] = setting.driver
        if setting.mode in ("service", "hibernate"):
            row["intermediate"] = setting.intermediate(before, after)
        if setting.id in desktop.FIELDS:
            row["live_before"] = desktop.snapshot(setting.id)[2]
        self.insert(row)
        token = _operation.set(row.copy())
        try:
            if setting.read() != before:
                raise ValueError("The value changed. Review History.")
            setting.write_checked(after, before)
            status = setting.verify(after)
        except StorageError:
            raise
        except Exception as exc:
            changes = dict(verification="failed", error=str(exc)[:500])
            if self._untouched(setting, row, exc):
                changes.update(state="restored", intermediate=[])  # Nothing to undo
            self.update(row, **changes)
            raise
        finally:
            _operation.reset(token)
        self.update(row, state="applied", verification=status, intermediate=[])
        return row

    @staticmethod
    def _untouched(setting, row, exc):
        """True only when a failed write provably left the old value in place."""
        if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
            return False  # The command may still finish later.
        try:
            if setting.read() != row["before"]:
                return False
            return setting.id not in desktop.FIELDS or desktop.snapshot(setting.id)[2] == row["live_before"]
        except Exception:
            return False

    @serialized
    def reconcile(self, setting, row):
        """Re-read an interrupted change. Never write a Windows setting here."""
        if (
            row["id"] != setting.id
            or row["state"] == "restored"
            or row.get("scope", "user") != setting.scope
        ):
            raise ValueError("Invalid history entry.")
        self._recovering(setting, row)
        current = setting.read()
        if self._matches(setting, current, row["before"]):
            if setting.in_use(row) is False:
                raise ValueError(NOT_LIVE)
            self._restored(row, current == "EnablePending")
        elif self._matches(setting, current, row["after"]):
            status = setting.verify(row["after"])
            if setting.id in desktop.FIELDS:
                if desktop.snapshot(setting.id)[2] != desktop.field(setting.id, current):
                    raise ValueError("Stored preference differs from the current session.")
                status = "effective"
            self.update(row, state="applied", verification=status, intermediate=[])
        elif current in row.get("intermediate", ()):
            self.update(row, verification="failed", error="Interrupted change. Retry Undo.")
        else:
            self.update(row, verification="externally changed")
        return row["verification"]

    def _restored(self, row, pending):
        self.update(
            row,
            state="restored",
            verification="restored",
            intermediate=[],
            restore_pending=int(time.time()) if pending else None,
        )

    @staticmethod
    def _matches(setting, current, expected):
        if setting.mode == "feature":
            return current == expected or (expected, current) in (
                ("Enabled", "EnablePending"),
                ("Disabled", "DisablePending"),
            )
        return current == expected

    @staticmethod
    def _recovering(setting, row):
        if setting.mode in ("dns", "stack", "nic", "driver"):
            setting.recovering = True
        if setting.mode == "stack":
            setting.legacy = row.get("version", 1) < 2
        if setting.mode == "nic":
            setting.target = row["after"]
        if setting.mode == "driver":
            # A new driver must still expose this exact device, option and reviewed value.
            setting.__dict__.pop("driver", None)

    def check_undo(self, setting, row):
        if row.get("scope", "user") != setting.scope:
            raise ValueError("Use the protected restore path.")
        if row["id"] != setting.id or row["state"] == "restored":
            raise ValueError("This entry cannot be restored.")
        if any(
            r["state"] != "restored"
            and (
                (row_control(r) == control_key(setting))
                or (r["id"] == setting.id)
                or (setting.mode == "plan" and r["id"].startswith("plan:"))
                or (
                    setting.mode == "gpu"
                    and r["id"].startswith("gpu:")
                    and r["id"].split(":", 2)[2].casefold() == setting.where[1].casefold()
                )
                or (
                    setting.mode == "pref"
                    and r["id"].removesuffix("True").removesuffix("False")
                    == setting.id.removesuffix("True").removesuffix("False")
                )
            )
            for r in self.rows[: self.rows.index(row)]
        ):
            raise ValueError("Restore newer changes to the same control first.")
        if setting.mode == "startup" and row.get("version", 1) < 2:
            setting.legacy = True
        self._recovering(setting, row)
        current = setting.read()
        if not self._matches(setting, current, row["before"]):
            if not self._matches(setting, current, row["after"]) and current not in row.get(
                "intermediate", ()
            ):
                raise ValueError(
                    "Changed outside this edit. Undo newer changes first. Nothing overwritten."
                )
            setting.ready()
        return current

    @serialized
    def undo(self, setting, row):
        if self.error:
            raise StorageError(self.error)
        if setting.scope == "machine":
            from elevation import authorized

            if not authorized():
                raise PermissionError("Machine restores require the administrator batch.")
        current = self.check_undo(setting, row)
        pending = setting.mode == "feature" and current == "EnablePending"
        if not self._matches(setting, current, row["before"]):
            if setting.mode in ("service", "hibernate"):
                states = setting.intermediate(current, row["before"])
                if current in row.get("intermediate", ()) and current not in states:
                    states.append(current)
                self.update(row, intermediate=states)
            if setting.read() != current:
                raise ValueError("The setting changed during restore.")
            token = _operation.set(row.copy())
            try:
                setting.write_checked(row["before"], current)
            finally:
                _operation.reset(token)
            if setting.mode == "feature":
                pending = setting.verify(row["before"]) == "restart pending"
            elif setting.read() != row["before"]:
                raise ValueError("Could not verify restoration.")
        elif setting.in_use(row) is False:
            # An earlier try stored the old value, but did not get Windows to use it.
            setting.settle(row)
            if setting.read() != row["before"]:
                raise ValueError("Could not verify restoration.")
        self._restored(row, pending)
        return row


def startup_item(name, digest):
    return Setting(
        f"startup:{digest}:{name}",
        "Startup",
        name,
        "Change whether this app starts at sign-in. Review the entry before enabling it.",
        "Sign-in",
        "rocket",
        "startup",
        (APPROVED, name),
        [reg.REG_BINARY, "030000000000000000000000"],
        "Enable only trusted entries. Keep essential security, sync, driver and accessibility tools enabled.",
    )


def gpu_item(path, mode="2"):
    if not Path(path).is_absolute() or not path.lower().endswith(".exe"):
        raise ValueError("Choose a Windows executable.")
    label = "High performance" if mode == "2" else "Power saving"
    return Setting(
        f"gpu:{mode}:{path}",
        "Graphics",
        f"{Path(path).name} · {label}",
        "Request the dedicated or efficient adapter on a multi-GPU PC. The driver or app may override it.",
        "Adapter",
        "gpu",
        "gpu",
        (GRAPHICS, path),
        mode,
        "Restart the app. High performance can increase heat and battery drain.",
    )


TCP = "stack:tcp"  # One control with two names: the experiment and the repair set the same value


def control_key(item):
    if item.mode == "plan":
        return "plan"
    if item.mode == "tcp":
        return TCP
    return item.mode + ":" + str(item.where).casefold()


def row_control(row):
    """The control of a History row, also when an earlier Kiln stored it under its old name."""
    return TCP if row["id"] == "tcp:restricted" else row.get("control")


def resolve(key, items):
    if key.startswith("plan:"):
        guid = key[5:]
        if not re.fullmatch(GUID, guid):
            return None
        return Setting(
            key, "Processor & RAM", guid, "Switch installed plans.", "Power", "zap", "plan", guid, guid
        )
    if key.startswith(("dns:", "stack:", "driver:")):
        try:
            if key.startswith("driver:"):
                from vendor import resolve as driver_resolve

                return driver_resolve(key)
            from netlab import resolve as network_resolve

            return network_resolve(key)
        except (KeyError, ValueError, TypeError):
            return None
    if key.startswith("power:"):
        import power_tuning

        try:
            return power_tuning.resolve(key)
        except (ValueError, RuntimeError, OSError):
            return None
    if key.startswith("startup:"):
        if key.count(":") < 2:
            return None
        _, digest, name = key.split(":", 2)
        return startup_item(name, digest)
    if key.startswith("gpu:"):
        try:
            _, mode, path = key.split(":", 2)
            return gpu_item(path, mode) if mode in ("1", "2") else None
        except ValueError:
            return None
    if key.startswith(("dx:", "shell:", "index:", "overlay:")):
        import tuning

        try:
            return tuning.resolve(key)
        except (KeyError, TypeError, ValueError):
            return None
    if key.startswith("toast:"):
        from senders import make_item

        return make_item(key[6:])
    found = next((item for item in items if item.id == key), None)
    if found:
        return found
    import catalog

    return next((s for s in catalog.catalog({}, historical=True) if s.id == key), None)
