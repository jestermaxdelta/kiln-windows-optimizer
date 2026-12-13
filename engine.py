"""Local, per-user settings. Each edit has a compare-and-swap inverse."""

import ctypes
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import uuid
import winreg as reg
from dataclasses import dataclass
from pathlib import Path

import psutil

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
        "$ErrorActionPreference='Stop'; [Console]::OutputEncoding="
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
                    result[name] = hashlib.sha256(value.encode()).hexdigest()
    except FileNotFoundError:
        pass
    return result


def pref(path, desired=...):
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
        if desired is ...:
            return lines[hits[0]].strip().endswith("true") if hits else None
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

    def read(self):
        if self.mode == "plan":
            return re.search(GUID, execute("powercfg.exe", "/getactivescheme"))[0].lower()
        if self.mode == "pref":
            return pref(self.where)
        if self.mode == "startup" and startup().get(self.where[1]) != self.id.split(":")[1]:
            raise ValueError("The launch command changed or was removed.")
        return registry(*self.where)

    def wanted(self, before):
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
            if before and before[1][:2] in ("03", "07"):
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
        self.write(value)

    def write(self, value):
        self.ready()
        if self.mode == "plan":
            if value not in plans():
                raise ValueError("That power plan no longer exists.")
            execute("powercfg.exe", "/setactive", value)
        elif self.mode == "pref":
            pref(self.where, value)
        else:
            key, name = self.where
            with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, key, 0, reg.KEY_SET_VALUE) as handle:
                if value is None:
                    reg.DeleteValue(handle, name)
                else:
                    kind, data = value
                    reg.SetValueEx(
                        handle, name, 0, kind, bytes.fromhex(data) if kind == reg.REG_BINARY else data
                    )
            if self.mode == "startup":
                ctypes.windll.shell32.SHChangeNotify(0x8000000, 0, None, None)


class Journal:
    def __init__(self, path=HOME / "changes.json"):
        self.path = path
        self.rows = json.loads(path.read_text("utf8")) if path.exists() else []
        if not isinstance(self.rows, list):
            raise ValueError("Invalid history file")

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic(self.path, json.dumps(self.rows, indent=2).encode())

    def apply(self, setting, before, batch=None, batch_size=None):
        after = setting.wanted(before)
        if before == after:
            raise ValueError("Already set.")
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
            uid=uuid.uuid4().hex,
            batch=batch,
            batch_size=batch_size,
            control=control_key(setting),
        )
        self.rows.insert(0, row)
        self.save()
        if setting.read() != before:
            raise ValueError("The value changed. Review History.")
        setting.write_checked(after, before)
        if setting.read() != after:
            raise ValueError("Verification failed. Check History before retrying.")
        row["state"] = "applied"
        try:
            self.save()
        except OSError:
            # Retain the durable pending state in the UI if the final write failed.
            row["state"] = "pending"
            raise

    def check_undo(self, setting, row):
        if row["id"] != setting.id or row["state"] == "restored":
            raise ValueError("This entry cannot be restored.")
        if any(
            r["state"] != "restored"
            and (
                (r.get("control") == control_key(setting))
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
        current = setting.read()
        if current != row["before"]:
            if current != row["after"]:
                raise ValueError(
                    "Changed outside this edit. Undo newer changes first. Nothing overwritten."
                )
            setting.ready()
        return current

    def undo(self, setting, row):
        current = self.check_undo(setting, row)
        if current != row["before"]:
            if setting.read() != current:
                raise ValueError("The setting changed during restore.")
            setting.write_checked(row["before"], current)
            if setting.read() != row["before"]:
                raise ValueError("Could not verify restoration.")
        row["state"] = "restored"
        self.save()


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


def control_key(item):
    if item.mode == "plan":
        return "plan"
    return item.mode + ":" + str(item.where).casefold()


def resolve(key, items):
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
        _, digest, name = key.split(":", 2)
        return startup_item(name, digest)
    if key.startswith("gpu:"):
        _, mode, path = key.split(":", 2)
        return gpu_item(path, mode)
    return next((item for item in items if item.id == key), None)
