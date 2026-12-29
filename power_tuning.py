"""Reversible Windows plan indices. Discovery and history resolution never activate a plan."""

import ctypes as ct
import re
from dataclasses import dataclass
from uuid import UUID

import engine

_CPU = "54533251-82be-4824-96c1-47b60b740d00"
_VIDEO = "7516b95f-f776-4464-8c53-06167f40cc99"
_SLEEP = "238c9fa8-0aad-41ed-83f4-97be242c8f20"
_AUTONOMOUS = "8baa4a8a-14c6-4451-8e8b-14bdbd197537"
_STANDBY = "abfc2519-3608-4c2a-94ea-171b0ed546ab"
_SOURCES = {"AC": "Plugged in", "DC": "On battery"}


@dataclass(frozen=True)
class _Control:
    group: str
    guid: str
    title: str
    icon: str
    why: str
    ac: tuple[int, ...]
    dc: tuple[int, ...]

    def choices(self, source):
        return self.ac if source == "AC" else self.dc

    def describe(self, value):
        if self.group == _CPU:
            return f"{value}%"
        if not value:
            return "Never"
        minutes, seconds = divmod(value, 60)
        return f"{minutes} min" if not seconds else f"{value} sec"


# Native units are percentages and seconds. Only these targets may be staged.
_CONTROLS = {
    "min": _Control(
        _CPU,
        "893dee8e-2bef-41e0-89c6-b55d0929964c",
        "Minimum CPU state",
        "cpu",
        "A lower floor lets the CPU slow down at light load. A higher floor may increase idle power.",
        (5, 15, 100),
        (5, 10),
    ),
    "max": _Control(
        _CPU,
        "bc5038f7-23e0-4960-96da-33abaf5935ec",
        "Maximum CPU state",
        "gauge",
        "A lower ceiling may reduce heat and peak speed. 100% lets Windows use the full range.",
        (85, 100),
        (75, 90, 100),
    ),
    "epp": _Control(
        _CPU,
        "36687f9e-e3a5-4dbf-b1dc-15eb381c6863",
        "CPU energy preference",
        "zap",
        "Lower values favor performance. Higher values favor efficiency on supported autonomous CPUs.",
        (0, 25, 50, 75),
        (50, 75),
    ),
    "display": _Control(
        _VIDEO,
        "3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e",
        "Turn off display after",
        "monitor",
        "Turn off the screen after inactivity. The computer can keep working until it sleeps.",
        (600, 1200),
        (180, 300),
    ),
    "sleep": _Control(
        _SLEEP,
        "29f6c1db-86da-48c5-9fdb-f2b67b1f44da",
        "Sleep after",
        "moon",
        "Sleep after inactivity to save power. Downloads and other background work may pause.",
        (1800, 3600),
        (600, 1200),
    ),
    "hibernate": _Control(
        _SLEEP,
        "9d7815a6-7ee4-497e-8888-515a05f02364",
        "Hibernate after sleep",
        "power",
        "Save the sleeping session to disk and power down. Resuming may take longer.",
        (3600, 10800),
        (1800, 3600),
    ),
}


class _Capabilities(ct.Structure):
    # SYSTEM_POWER_CAPABILITIES in the Windows 10/11 SDK, including unused fields.
    _fields_ = [
        ("buttons", ct.c_ubyte * 3),
        ("s1_to_s3", ct.c_ubyte * 3),
        ("s4", ct.c_ubyte),
        ("s5", ct.c_ubyte),
        ("hiber_file", ct.c_ubyte),
        ("other", ct.c_ubyte * 11),
        ("modern_standby", ct.c_ubyte),
        ("disk_spin_down", ct.c_ubyte),
        ("hiber_type", ct.c_ubyte),
        ("reserved", ct.c_ubyte * 7),
        ("battery", ct.c_ubyte),
        ("short_term", ct.c_ubyte),
        ("battery_scales_and_wake_states", ct.c_uint32 * 11),
    ]


_power = ct.WinDLL("powrprof.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
_power.GetPwrCapabilities.restype = ct.c_ubyte
_free = ct.WinDLL("kernel32.dll").LocalFree
_free.argtypes = [ct.c_void_p]
_free.restype = ct.c_void_p


def _guid(value):
    return (ct.c_uint32 * 4).from_buffer_copy(UUID(value).bytes_le)


def _check(status):
    if status:
        raise ct.WinError(status)


def _active():
    ptr = ct.c_void_p()
    _check(_power.PowerGetActiveScheme(None, ct.byref(ptr)))
    if not ptr.value:
        raise ValueError("Windows did not return an active plan.")
    try:
        return str(UUID(bytes_le=ct.string_at(ptr, 16)))
    finally:
        _free(ptr)


def _capabilities():
    caps = _Capabilities()
    if not _power.GetPwrCapabilities(ct.byref(caps)):
        raise OSError("Windows power capabilities are unavailable.")
    return caps


def _read(plan, group, guid, source):
    index = ct.c_uint32()
    read = _power.PowerReadACValueIndex if source == "AC" else _power.PowerReadDCValueIndex
    _check(read(None, _guid(plan), _guid(group), _guid(guid), ct.byref(index)))
    return index.value


def _write(plan, control, source, value):
    write = _power.PowerWriteACValueIndex if source == "AC" else _power.PowerWriteDCValueIndex
    _check(write(None, _guid(plan), _guid(control.group), _guid(control.guid), ct.c_uint32(value)))


def _limits(plan, code, source, caps):
    """Read policy, hardware prerequisites and the installed range for one index."""
    control = _CONTROLS[code]
    if source == "DC" and (not caps.battery or caps.short_term):
        raise ValueError("No system battery detected.")
    if code == "epp" and _read(plan, _CPU, _AUTONOMOUS, source) != 1:
        raise ValueError("Autonomous CPU performance control is disabled.")
    if control.group == _SLEEP:
        if not caps.modern_standby and (
            not any(caps.s1_to_s3) or _read(plan, _SLEEP, _STANDBY, source) != 1
        ):
            raise ValueError("Standby is unavailable on this plan.")
        if code == "hibernate" and (
            caps.modern_standby or not caps.s4 or not caps.hiber_file or caps.hiber_type != 2
        ):
            raise ValueError("Timed hibernation is unavailable.")

    group, guid = _guid(control.group), _guid(control.guid)
    _check(_power.PowerSettingAccessCheck(16, _guid(plan)))  # ACCESS_SCHEME
    _check(_power.PowerSettingAccessCheck(19, None))  # ACCESS_ACTIVE_SCHEME
    _check(_power.PowerSettingAccessCheck(0 if source == "AC" else 1, guid))

    def bound(read):
        value = ct.c_uint32()
        _check(read(None, group, guid, ct.byref(value)))
        return value.value

    low = bound(_power.PowerReadValueMin)
    high = bound(_power.PowerReadValueMax)
    step = bound(_power.PowerReadValueIncrement)
    if not step or high < low or (control.group == _CPU and high > 100):
        raise ValueError("Unexpected power setting range.")
    allowed = range(low, high + 1, step)
    if code in ("min", "max"):
        other = _CONTROLS["max" if code == "min" else "min"]
        limit = _read(plan, _CPU, other.guid, source)
        if not 0 <= limit <= 100:
            raise ValueError("Unexpected CPU state.")
        if code == "min":
            high = min(high, limit)
        else:
            low = max(low, limit)
        # Preserve Windows' increment even when the other CPU limit is off that grid.
        return tuple(index for index in allowed if low <= index <= high)
    return allowed


def _require_active(plan):
    if _active() != plan:
        raise ValueError(
            f"Power plan {plan} is inactive. Select it and refresh before editing or restoring."
        )


def _available(where, caps):
    plan, code, source = where
    control = _CONTROLS[code]
    allowed = _limits(*where, caps)
    current = _read(plan, control.group, control.guid, source)
    if current not in allowed:
        raise ValueError("The current power value is outside the supported range.")
    return current, allowed


class PowerSetting(engine.Setting):
    def __init__(self, plan, code, source, target):
        control = _CONTROLS[code]
        label = control.describe(target)
        if code == "epp":
            preference = {0: "Favor performance", 25: "Favor speed", 50: "Balanced", 75: "Favor efficiency"}[target]
            label = f"{preference} ({label})"
        super().__init__(
            f"power:{plan}:{code}:{source}:{target}",
            "Processor & RAM",
            f"{control.title} · {label} · {_SOURCES[source]}",
            control.why,
            source,
            control.icon,
            "power",
            (plan, code, source),
            target,
            "Updates this plan only. Windows power mode, firmware and apps can affect actual behavior.",
        )

    def read(self):
        plan, code, source = self.where
        _require_active(plan)
        control = _CONTROLS[code]
        return _read(plan, control.group, control.guid, source)

    def wanted(self, before):
        maximum = 100 if _CONTROLS[self.where[1]].group == _CPU else 0xFFFFFFFF
        if type(before) is not int or not 0 <= before <= maximum:
            raise ValueError("Invalid power value.")
        return self.target

    def describe(self, value):
        return _CONTROLS[self.where[1]].describe(value)

    def location(self):
        plan, code, source = self.where
        return f"Windows power plan {plan} · {_CONTROLS[code].title} · {source}"

    def _validate(self, value):
        plan, code, source = self.where
        if (
            type(self.target) is not int
            or source not in _SOURCES
            or code not in _CONTROLS
            or self.target not in _CONTROLS[code].choices(source)
            or self.id != f"power:{plan}:{code}:{source}:{self.target}"
        ):
            raise ValueError("Invalid power target.")
        _require_active(plan)
        current, allowed = _available(self.where, _capabilities())
        if type(value) is not int or value not in allowed:
            if code in ("min", "max"):
                raise ValueError("Unsupported CPU state. Check the current minimum and maximum.")
            raise ValueError("Unsupported power value. Refresh the active plan.")
        # A custom original index can only be restored over this choice's own target.
        if value != self.target and current != self.target:
            raise ValueError("The power setting changed. Refresh before restoring.")

    def ready(self):
        self._validate(self.target)

    def write(self, value):
        plan, code, source = self.where
        self._validate(value)
        _require_active(plan)
        _write(plan, _CONTROLS[code], source, value)
        # Windows requires reapplying the plan. Never deliberately switch back
        # if a different plan became active between checking and writing.
        _require_active(plan)
        _check(_power.PowerSetActiveScheme(None, _guid(plan)))
        if self.read() != value:
            raise ValueError("Power setting verification failed. Check History before retrying.")


def discover():
    """Return choices for the current plan, skipping unavailable indices independently."""
    items = []
    try:
        plan = _active()
        caps = _capabilities()
        for source in _SOURCES:
            for code, control in _CONTROLS.items():
                try:
                    _, allowed = _available((plan, code, source), caps)
                except (OSError, ValueError):
                    continue
                for target in control.choices(source):
                    if target in allowed:
                        items.append(PowerSetting(plan, code, source, target))
        _require_active(plan)
    except (OSError, ValueError):
        return []
    return items


def resolve(key):
    """Rebuild a known choice without substituting today's active scheme for the original."""
    if not isinstance(key, str) or len(key) > 80:
        return None
    match = re.fullmatch(rf"power:({engine.GUID}):([a-z]+):(AC|DC):([0-9]{{1,5}})", key)
    if not match:
        return None
    plan, code, source, raw = match.groups()
    control = _CONTROLS.get(code)
    if not control or int(raw) not in control.choices(source):
        return None
    choice = PowerSetting(plan.lower(), code, source, int(raw))
    return choice if choice.id == key else None
