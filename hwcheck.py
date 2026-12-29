"""Read-only check of this PC. Finds likely slowdowns, ranks them and links the evidence.

Probes only read. Each one runs on its own thread with its own timeout, so a slow or failing probe
never hides the others. A value Windows would not report stays unknown and is never a finding.
"""

import ctypes as c
import json
import multiprocessing as mp
import re
import shutil
import threading
import time
import winreg as reg
from collections import defaultdict
from ctypes import wintypes as wt
from dataclasses import dataclass
from datetime import date

import boost
import engine
import power_tuning
from boost import com_call, com_get, com_id, release
from engine import GUID, SYSTEM, powershell

GIB = 1024**3
MIB = 1024**2
CLASSIC_BAR = 256 * MIB
NO_FIGURE = "No reliable figure"
CONTROL = r"SYSTEM\CurrentControlSet\Control"
SERVICES = r"SYSTEM\CurrentControlSet\Services"
LEVELS = ("high", "medium", "low", "info")

DOCS = {
    "refresh": "https://support.microsoft.com/en-us/windows/change-the-refresh-rate-on-your-monitor-in-windows-c8ea729e-0678-015c-c415-f806f04aae5a",
    "ram": "https://www.techspot.com/review/2866-ddr5-ram-stock-vs-xmp-expo/",
    "channels": "https://www.tomshardware.com/pc-components/ddr5/single-dimm-ddr5-gaming-works-better-than-you-probably-think-amds-3d-v-cache-chips-drop-less-than-3-percent-one-ddr5-dimm-beats-dual-channel-ddr4-ram",
    "commit": "https://learn.microsoft.com/en-us/troubleshoot/windows-client/performance/introduction-to-the-page-file",
    "rebar": "https://www.techspot.com/review/2234-nvidia-resizable-bar/",
    "power": "https://learn.microsoft.com/en-us/windows-hardware/customize/power-settings/configure-processor-power-management-options",
    "windowed": "https://support.microsoft.com/en-us/topic/3f006843-2c7e-4ed0-9a5e-f9389e535952",
    "hags": "https://devblogs.microsoft.com/directx/hardware-accelerated-gpu-scheduling/",
    "integrity": "https://learn.microsoft.com/en-us/windows/security/hardware-security/enable-virtualization-based-protection-of-code-integrity",
    "integrity cost": "https://www.tomshardware.com/news/windows-vbs-harms-performance-rtx-4090",
    "startup": "https://support.microsoft.com/en-us/windows/experience/startup-boot/configure-startup-applications-in-windows",
    "background": "https://devblogs.microsoft.com/performance-diagnostics/reduce-process-interference-with-task-manager-efficiency-mode/",
    "recording": "https://www.techspot.com/review/3140-nvidia-app-performance/",
    "services": "https://learn.microsoft.com/en-us/windows/iot/iot-enterprise/optimize/services",
    "trim": "https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/fsutil-behavior",
    "tcp": "https://learn.microsoft.com/en-us/windows-server/networking/technologies/network-subsystem/net-sub-performance-tuning-nics",
    "bcd": "https://learn.microsoft.com/en-us/windows-hardware/drivers/devtest/bcdedit--set",
    "ftpm": "https://www.tomshardware.com/news/amd-issues-fix-and-workaround-for-ftpm-stuttering-issues",
    "nvme": "https://github.com/SysAdminDoc/win11-nvme-driver-patcher",
    "vsync": "https://wccftech.com/how-fps-limiters-impact-gameplay-a-guide/",
    "cap": "https://www.xda-developers.com/everyone-has-a-different-formula-for-capping-frame-rate-so-i-tried-all-of-them/",
    "msi": "https://rigpolice.com/system/articles/enable-msi-mode",
}


@dataclass(frozen=True)
class Action:
    """setting: a Kiln setting id. page: an ms-settings page. guide: manual steps. info: nothing to do."""

    kind: str
    target: str = ""
    steps: tuple[str, ...] = ()


@dataclass(frozen=True)
class Finding:
    id: str
    area: str
    title: str
    detail: str
    measured: str
    gain: str  # What to expect, or NO_FIGURE
    source: str
    severity: str  # high, medium, low or info
    action: Action
    repair: bool = False  # Damage from an earlier tweak rather than an opportunity
    rank: int = 50  # Order inside a severity. An editorial judgement, not a score.


@dataclass(frozen=True)
class ProbeResult:
    name: str
    state: str  # ok, unavailable, timeout or failed
    seconds: float
    reason: str = ""


@dataclass(frozen=True)
class Report:
    findings: tuple[Finding, ...]
    probes: tuple[ProbeResult, ...]
    facts: dict  # Raw readings by probe name. Holds local paths, so never upload it as is.

    @property
    def unknown(self):
        return tuple(p for p in self.probes if p.state != "ok")


class Unavailable(Exception):
    """This PC or account cannot answer the question. Not an error and not a finding."""


INFO = Action("info")


def page(name, *steps):
    return Action("page", "ms-settings:" + name, steps)


def guide(*steps):
    return Action("guide", steps=steps)


# ---------------------------------------------------------------- small readers


def value(root, key, name, default=None):
    """One registry value. Missing returns the default. A refusal raises, so it stays unknown."""
    try:
        with reg.OpenKey(root, key) as handle:
            return reg.QueryValueEx(handle, name)[0]
    except FileNotFoundError:
        return default


def values(root, key):
    """All values of one key, or an empty dict if it does not exist."""
    result = {}
    try:
        with reg.OpenKey(root, key) as handle:
            for index in range(reg.QueryInfoKey(handle)[1]):
                name, data, _ = reg.EnumValue(handle, index)
                result[name] = data
    except FileNotFoundError:
        pass
    return result


def subkeys(root, key):
    try:
        with reg.OpenKey(root, key) as handle:
            return [reg.EnumKey(handle, i) for i in range(reg.QueryInfoKey(handle)[0])]
    except FileNotFoundError:
        return []


def as_list(data):
    return data if isinstance(data, list) else [] if data is None else [data]


def query(code, timeout=15):
    text = powershell(code, timeout=timeout).strip()
    return json.loads(text) if text else None


# ---------------------------------------------------------------- probes


class _Mode(c.Structure):
    # DEVMODEW with the display half of its unions
    _fields_ = [
        ("name", c.c_wchar * 32),
        ("spec", wt.WORD),
        ("driver", wt.WORD),
        ("size", wt.WORD),
        ("extra", wt.WORD),
        ("fields", wt.DWORD),
        ("x", c.c_long),
        ("y", c.c_long),
        ("orientation", wt.DWORD),
        ("fixed", wt.DWORD),
        ("color", c.c_short),
        ("duplex", c.c_short),
        ("resolution", c.c_short),
        ("tt", c.c_short),
        ("collate", c.c_short),
        ("form", c.c_wchar * 32),
        ("pixels", wt.WORD),
        ("bits", wt.DWORD),
        ("width", wt.DWORD),
        ("height", wt.DWORD),
        ("flags", wt.DWORD),
        ("hertz", wt.DWORD),
        ("tail", wt.DWORD * 8),
    ]


class _Device(c.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("name", c.c_wchar * 32),
        ("text", c.c_wchar * 128),
        ("flags", wt.DWORD),
        ("ident", c.c_wchar * 128),
        ("key", c.c_wchar * 128),
    ]


def displays():
    user = c.windll.user32
    if user.GetSystemMetrics(0x1000):
        raise Unavailable("Refresh rates are not reported over Remote Desktop.")
    found, index = [], 0
    while True:
        device = _Device(size=c.sizeof(_Device))
        if not user.EnumDisplayDevicesW(None, index, c.byref(device), 0):
            break
        index += 1
        if not device.flags & 1 or device.flags & (8 | 0x4000000):  # Attached, not a mirror or remote
            continue
        now = _Mode(size=c.sizeof(_Mode))
        if not user.EnumDisplaySettingsExW(device.name, -1, c.byref(now), 0):
            continue
        rates, number = set(), 0
        mode = _Mode(size=c.sizeof(_Mode))
        while user.EnumDisplaySettingsExW(device.name, number, c.byref(mode), 0):
            number += 1
            same = (mode.width, mode.height, mode.bits) == (now.width, now.height, now.bits)
            if same and not mode.flags & 2:  # Leave interlaced modes out
                rates.add(mode.hertz)
        found.append(
            dict(
                device=device.name,
                adapter=device.text,
                primary=bool(device.flags & 4),
                width=now.width,
                height=now.height,
                hertz=now.hertz,
                rates=sorted(rates),
            )
        )
    if not found:
        raise Unavailable("No active display reported its modes.")
    return found


def memory():
    data = query("""
    [ordered]@{
      modules=@(Get-CimInstance Win32_PhysicalMemory | ForEach-Object {
        [ordered]@{speed=$_.Speed; running=$_.ConfiguredClockSpeed; size=$_.Capacity
        part=$_.PartNumber; type=$_.SMBIOSMemoryType; form=$_.FormFactor}})
      model=(Get-CimInstance Win32_ComputerSystem).Model
    } | ConvertTo-Json -Compress -Depth 4
    """)
    data["modules"] = as_list(data["modules"])
    if not data["modules"]:
        raise Unavailable("The firmware lists no memory modules.")
    return data


class _Performance(c.Structure):
    _fields_ = [("size", wt.DWORD)] + [
        (n, c.c_size_t)
        for n in ("commit", "limit", "peak", "total", "available", "cache", "kernel", "paged", "nonpaged", "page")
    ] + [(n, wt.DWORD) for n in ("handles", "processes", "threads")]  # fmt: skip


def commit():
    info = _Performance(size=c.sizeof(_Performance))
    if not c.windll.psapi.GetPerformanceInfo(c.byref(info), info.size):
        raise c.WinError()
    result = {n: getattr(info, n) * info.page for n in ("commit", "limit", "peak", "total", "available")}
    return dict(result, processes=info.processes, pagefiles=page_files())


def page_files():
    """Page files Windows is set to use or uses now. None when unknown, which is not the same as none."""
    key = CONTROL + r"\Session Manager\Memory Management"
    try:
        lists = [
            value(reg.HKEY_LOCAL_MACHINE, key, name) for name in ("PagingFiles", "ExistingPageFiles")
        ]
    except OSError:
        return None
    if not isinstance(lists[0], list):
        return None
    return [entry for found in lists for entry in found or () if entry.strip()]


class _Adapter(c.Structure):
    _fields_ = [
        ("name", c.c_wchar * 128),
        ("vendor", c.c_uint32),
        ("device", c.c_uint32),
        ("subsystem", c.c_uint32),
        ("revision", c.c_uint32),
        ("video", c.c_size_t),
        ("system", c.c_size_t),
        ("shared", c.c_size_t),
        ("low", c.c_uint32),
        ("high", c.c_int32),
        ("flags", c.c_uint32),
    ]


def _adapters(preference):
    """Hardware adapters in the order Windows ranks them. 1 is power saving, 2 is performance."""
    factory = c.c_void_p()
    status = c.WinDLL("dxgi").CreateDXGIFactory1(
        com_id("c1b6694f-ff09-44a9-b03c-77900a0a1d17"), c.byref(factory)
    )
    if status:
        raise Unavailable("This Windows version does not rank graphics adapters.")
    found = []
    try:
        for index in range(16):
            try:
                adapter = com_get(
                    factory, 29, index, preference, com_id("29038f61-3839-4626-91fd-086879011a05")
                )
            except OSError:
                break
            info = _Adapter()
            com_call(adapter, 10, c.byref(info))
            release(adapter)
            if info.flags & 3:  # Software or remote
                continue
            found.append(
                dict(
                    name=info.name,
                    vendor=info.vendor,
                    device=info.device,
                    subsystem=info.subsystem,
                    video=info.video,
                    luid=(info.high & 0xFFFFFFFF) << 32 | info.low,
                )
            )
    finally:
        release(factory)
    return found


class _MemoryRange(c.Structure):
    _pack_ = 1
    _fields_ = [
        ("count", wt.DWORD),
        ("kind", wt.DWORD),
        ("base", c.c_uint64),
        ("end", c.c_uint64),
        ("flags", wt.DWORD),
    ]


def _windows_of(instance):
    """Sizes of the memory ranges Windows assigned to one PCI device."""
    cfg = c.WinDLL("cfgmgr32")
    node, conf = wt.DWORD(), c.c_size_t()
    if cfg.CM_Locate_DevNodeW(c.byref(node), instance, 0):
        return []  # Not present right now
    if cfg.CM_Get_First_Log_Conf(c.byref(conf), node, 2):
        return []
    sizes = []
    try:
        for kind in (1, 7):  # ResType_Mem and ResType_MemLarge
            previous = conf.value
            while True:
                item = c.c_size_t()
                if cfg.CM_Get_Next_Res_Des(c.byref(item), c.c_size_t(previous), kind, None, 0):
                    break
                size = wt.ULONG()
                cfg.CM_Get_Res_Des_Data_Size(c.byref(size), item, 0)
                raw = c.create_string_buffer(max(size.value, c.sizeof(_MemoryRange)))
                if size.value and not cfg.CM_Get_Res_Des_Data(item, raw, size, 0):
                    span = _MemoryRange.from_buffer_copy(raw)
                    if span.end > span.base:
                        sizes.append(span.end - span.base + 1)
                if previous != conf.value:
                    cfg.CM_Free_Res_Des_Handle(c.c_size_t(previous))
                previous = item.value
            if previous != conf.value:
                cfg.CM_Free_Res_Des_Handle(c.c_size_t(previous))
    finally:
        cfg.CM_Free_Log_Conf_Handle(conf)
    return sizes


def _instances(adapter):
    ident = "VEN_{vendor:04X}&DEV_{device:04X}&SUBSYS_{subsystem:08X}".format(**adapter)
    root = SERVICES.rpartition("\\")[0] + r"\Enum\PCI"
    for name in subkeys(reg.HKEY_LOCAL_MACHINE, root):
        if name.upper().startswith(ident):
            for instance in subkeys(reg.HKEY_LOCAL_MACHINE, f"{root}\\{name}"):
                yield f"PCI\\{name}\\{instance}"


def _scheduling(adapter):
    """Live HAGS state from the graphics kernel as (supported, enabled), or None."""

    class Open(c.Structure):
        _fields_ = [("low", wt.DWORD), ("high", c.c_long), ("handle", wt.UINT)]

    class Query(c.Structure):
        _fields_ = [("handle", wt.UINT), ("kind", wt.UINT), ("data", c.c_void_p), ("size", wt.UINT)]

    gdi, luid = c.WinDLL("gdi32"), adapter["luid"]
    opened = Open(luid & 0xFFFFFFFF, c.c_int32(luid >> 32).value, 0)
    if gdi.D3DKMTOpenAdapterFromLuid(c.byref(opened)):
        return None
    try:
        caps = wt.UINT()
        ask = Query(opened.handle, 70, c.cast(c.byref(caps), c.c_void_p), 4)  # WDDM_2_7_CAPS
        if gdi.D3DKMTQueryAdapterInfo(c.byref(ask)):
            return None
        return bool(caps.value & 1), bool(caps.value & 2)
    finally:
        gdi.D3DKMTCloseAdapter(c.byref(wt.UINT(opened.handle)))


def graphics():
    fast = _adapters(2)
    if not fast:
        raise Unavailable("No hardware graphics adapter was reported.")
    saving = _adapters(1)
    for adapter in fast:
        present = [(i, sizes) for i in _instances(adapter) if (sizes := _windows_of(i))]
        adapter["bar"] = max(present[0][1]) if len(present) == 1 else None
        adapter["scheduling"] = _scheduling(adapter)
        adapter["msi"] = None
        if len(present) == 1:
            key = (
                f"SYSTEM\\CurrentControlSet\\Enum\\{present[0][0]}\\Device Parameters"
                r"\Interrupt Management\MessageSignaledInterruptProperties"
            )
            adapter["msi"] = value(reg.HKEY_LOCAL_MACHINE, key, "MSISupported")
    return dict(adapters=fast, saving=saving[0]["luid"] if saving else None)


def preferences():
    """Per-app adapter choices and the user's Windows game settings."""
    user = reg.HKEY_CURRENT_USER
    stored = values(user, engine.GRAPHICS)
    default = str(stored.pop("DirectXUserGlobalSettings", ""))
    known = boost.windows_games()
    games = {}
    for path, text in stored.items():
        match = re.search(r"GpuPreference=(\d)", str(text), re.I)
        if match and boost.is_game(path, known) and engine.Path(path).is_file():
            games[path] = int(match[1])
    windowed = re.search(r"SwapEffectUpgradeEnable=(\d)", default, re.I)
    return dict(
        games=games,
        windowed=int(windowed[1]) if windowed else None,
        game_mode=value(user, r"Software\Microsoft\GameBar", "AutoGameModeEnabled"),
    )


def power():
    lib = power_tuning
    plan = lib._active()
    raw = (c.c_ubyte * 16)()
    overlay = None
    getter = getattr(lib._power, "PowerGetEffectiveOverlayScheme", None)
    if getter and not getter(raw):
        overlay = str(lib.UUID(bytes_le=bytes(raw)))

    class Status(c.Structure):
        _fields_ = [(n, c.c_ubyte) for n in ("ac", "flag", "percent", "saver")] + [
            ("life", wt.DWORD),
            ("full", wt.DWORD),
        ]

    status = Status()
    if not c.windll.kernel32.GetSystemPowerStatus(c.byref(status)):
        raise c.WinError()
    limits = {}
    for source in ("AC", "DC"):
        limits[source] = lib._read(plan, lib._CPU, lib._CONTROLS["max"].guid, source)
    return dict(
        plan=plan,
        overlay=overlay,
        plugged={0: False, 1: True}.get(status.ac),
        battery=not status.flag & 128 if status.flag != 255 else None,
        saver=status.saver == 1,
        maximum=limits,
    )


def _seek_penalty(letter):
    """True for a spinning disk, False for solid state, None if the driver does not say."""
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wt.HANDLE
    kernel.CreateFileW.argtypes = [
        wt.LPCWSTR,
        wt.DWORD,
        wt.DWORD,
        c.c_void_p,
        wt.DWORD,
        wt.DWORD,
        wt.HANDLE,
    ]
    kernel.DeviceIoControl.argtypes = (
        [wt.HANDLE, wt.DWORD] + [c.c_void_p, wt.DWORD] * 2 + [c.c_void_p] * 2
    )
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    handle = kernel.CreateFileW(f"\\\\.\\{letter}:", 0, 3, None, 3, 0, None)
    if handle in (None, wt.HANDLE(-1).value):
        return None
    try:
        ask = (wt.DWORD * 3)(7, 0, 0)  # StorageDeviceSeekPenaltyProperty
        answer, size = (c.c_ubyte * 12)(), wt.DWORD()
        done = kernel.DeviceIoControl(handle, 0x2D1400, ask, 12, answer, 12, c.byref(size), None)
        return bool(answer[8]) if done and size.value >= 9 else None
    finally:
        kernel.CloseHandle(handle)


def storage():
    disk = shutil.disk_usage(SYSTEM.anchor)
    return dict(free=disk.free, total=disk.total, spinning=_seek_penalty(SYSTEM.drive[0]))


def security():
    class Integrity(c.Structure):
        _fields_ = [("size", wt.ULONG), ("options", wt.ULONG)]

    info = Integrity(8, 0)
    if c.windll.ntdll.NtQuerySystemInformation(103, c.byref(info), 8, None):
        raise Unavailable("Windows did not report code integrity.")
    return dict(memory_integrity=bool(info.options & 0x400))


def leftovers():
    machine = reg.HKEY_LOCAL_MACHINE
    memory_key = CONTROL + r"\Session Manager\Memory Management"
    overrides = values(
        machine, r"SYSTEM\CurrentControlSet\Policies\Microsoft\FeatureManagement\Overrides"
    )
    return dict(
        boot=str(value(machine, CONTROL, "SystemStartOptions", "")).upper().split(),
        sysmain=value(machine, SERVICES + r"\SysMain", "Start"),
        cache=value(machine, memory_key, "LargeSystemCache"),
        paging=value(machine, memory_key, "DisablePagingExecutive"),
        trim=value(machine, CONTROL + r"\FileSystem", "DisableDeleteNotification"),
        nvme=sorted(set(overrides) & {"735209102", "1853569164", "156965516"}),
    )


def tcp():
    rows = as_list(
        query("""
    @(Get-CimInstance -Namespace root/StandardCimv2 -ClassName MSFT_NetTCPSetting |
      Where-Object SettingName -eq 'Internet' |
      Select-Object AutoTuningLevelLocal,AutoTuningLevelGroupPolicy) | ConvertTo-Json -Compress
    """)
    )
    if len(rows) != 1:
        raise Unavailable("Windows did not report the Internet TCP profile.")
    return dict(
        level=rows[0]["AutoTuningLevelLocal"], managed=rows[0]["AutoTuningLevelGroupPolicy"] != 254
    )


def firmware():
    board = values(reg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS")
    cpu = value(
        reg.HKEY_LOCAL_MACHINE,
        r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        "ProcessorNameString",
        "",
    )
    month, day, year = (int(n) for n in str(board.get("BIOSReleaseDate", "")).split("/"))
    info = (wt.UINT * 4)()
    tpm = c.WinDLL("tbs").Tbsi_GetDeviceInfo(16, info) == 0
    return dict(date=date(year, month, day).isoformat(), cpu=" ".join(str(cpu).split()), tpm=tpm)


def _enabled(state):
    """StartupApproved flag. Odd means off. No entry means Windows starts it."""
    return not (isinstance(state, bytes) and state and state[0] & 1)


def startup():
    """Every place Windows starts apps from at sign-in, with its on or off state."""
    user, machine = reg.HKEY_CURRENT_USER, reg.HKEY_LOCAL_MACHINE
    approved = engine.CV + r"\Explorer\StartupApproved"
    wow = engine.CV.replace("Software\\", "Software\\WOW6432Node\\", 1)
    found = []

    def add(name, source, on, command=""):
        match = re.search(r'([^\\/:*?"<>|]+\.exe)', str(command), re.I)
        found.append(dict(name=name, source=source, on=on, exe=match[1].lower() if match else ""))

    for root, key, flags, source in (
        (user, engine.RUN, "Run", "Your Run key"),
        (user, wow + r"\Run", "Run32", "Your Run key (32-bit)"),
        (machine, engine.RUN, "Run", "All users Run key"),
        (machine, wow + r"\Run", "Run32", "All users Run key (32-bit)"),
    ):
        states = values(root, f"{approved}\\{flags}")
        for name, command in values(root, key).items():
            if name:
                add(name, source, _enabled(states.get(name)), command)
    for root, folder, source in (
        (user, engine.ROAM, "Your Startup folder"),
        (machine, engine.Path(engine.os.environ["ProgramData"]), "All users Startup folder"),
    ):
        states = values(root, approved + r"\StartupFolder")
        path = folder / r"Microsoft\Windows\Start Menu\Programs\Startup"
        for item in path.iterdir() if path.is_dir() else ():
            if item.name.lower() != "desktop.ini":
                add(item.stem, source, _enabled(states.get(item.name)), item.stem + ".exe")
    packages = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData"
    for package in subkeys(user, packages):
        if not (engine.LOCAL / "Packages" / package).is_dir():
            continue  # Left over from a removed app
        for task in subkeys(user, f"{packages}\\{package}"):
            state = value(user, f"{packages}\\{package}\\{task}", "State")
            if type(state) is int:
                add(package.partition("_")[0].rpartition(".")[2], "Store app", state in (2, 4))
    return found


def tasks():
    """Sign-in tasks outside Microsoft's own folder, plus the drive optimization schedule."""
    data = query(
        r"""
    $service=New-Object -ComObject Schedule.Service; $service.Connect(); $found=@()
    $me=[Security.Principal.WindowsIdentity]::GetCurrent()
    function Read-Folder($folder) {
      if ($folder.Path -like '\Microsoft*') {return}
      foreach ($task in $folder.GetTasks(1)) {
        $on=$false; $match=$false
        foreach ($trigger in $task.Definition.Triggers) {
          if ($trigger.Type -eq 9 -and (!$trigger.UserId -or $trigger.UserId -in $me.Name,$me.User.Value)) {
            $match=$true; if ($trigger.Enabled) {$on=$true}
          }
        }
        if ($match) {
          $run=@($task.Definition.Actions | Where-Object Type -eq 0 | ForEach-Object Path) -join ';'
          $script:found+=[ordered]@{name=$task.Name; on=($on -and $task.Enabled); run=$run}
        }
      }
      foreach ($child in $folder.GetFolders(0)) {Read-Folder $child}
    }
    Read-Folder $service.GetFolder('\')
    $trim=$null
    try {$trim=$service.GetFolder('\Microsoft\Windows\Defrag').GetTask('ScheduledDefrag').Enabled} catch {}
    [ordered]@{signin=@($found); optimise=$trim} | ConvertTo-Json -Compress -Depth 4
    """,
        timeout=20,
    )
    data["signin"] = as_list(data["signin"])
    return data


def boot_events():
    """Boot duration from event 100. Windows only shows it to administrators."""
    if not c.windll.shell32.IsUserAnAdmin():
        raise Unavailable("Boot timing needs administrator rights.")
    text = engine.execute(
        "wevtutil.exe", "qe", "Microsoft-Windows-Diagnostics-Performance/Operational",
        "/q:*[System[(EventID=100)]]", "/c:3", "/rd:true", "/f:xml",
    )  # fmt: skip
    times = [int(n) for n in re.findall(r"Name=['\"]BootTime['\"]>(\d+)<", text)]
    if not times:
        raise Unavailable("Windows has not recorded a boot measurement.")
    return dict(milliseconds=times)


class _GpuCounter:
    """GPU engine use by process. PDH hands back text instances that carry PID, adapter and engine."""

    def __init__(self):
        from monitor import Item

        self.item, self.pdh = Item, c.WinDLL("pdh")
        self.query, self.counter = c.c_void_p(), c.c_void_p()
        if self.pdh.PdhOpenQueryW(None, 0, c.byref(self.query)):
            raise Unavailable("GPU counters are unavailable.")
        self.pdh.PdhAddEnglishCounterW(
            self.query, r"\GPU Engine(*)\Utilization Percentage", 0, c.byref(self.counter)
        )
        self.pdh.PdhCollectQueryData(self.query)

    def read(self):
        """[(pid, luid, engine, percent)], or None when the counters gave nothing."""
        if self.pdh.PdhCollectQueryData(self.query):
            return None
        size, count = wt.DWORD(), wt.DWORD()
        fetch = self.pdh.PdhGetFormattedCounterArrayW
        fetch(self.counter, 0x200, c.byref(size), c.byref(count), None)
        if not 0 < size.value < 16_000_000:
            return None
        buf = c.create_string_buffer(size.value)
        if fetch(self.counter, 0x200, c.byref(size), c.byref(count), buf):
            return None
        rows, items = [], c.cast(buf, c.POINTER(self.item))
        for i in range(count.value):
            match = re.match(
                r"pid_(\d+)_luid_0x([0-9A-F]+)_0x([0-9A-F]+)_.*engtype_(.*)", items[i].name, re.I
            )
            if match and items[i].value.status in (0, 1) and items[i].value.value > 0:
                luid = int(match[2], 16) << 32 | int(match[3], 16)
                rows.append((int(match[1]), luid, match[4], items[i].value.value))
        return rows

    def close(self):
        self.pdh.PdhCloseQuery(self.query)


def activity(seconds=5):
    """What background apps really use, measured over a few seconds."""
    counter = None
    try:
        counter = _GpuCounter()
    except (OSError, Unavailable):
        pass
    known, front = boost.windows_games(), {boost.foreground_pid()}
    try:
        first, started = boost.table(), time.monotonic()
        time.sleep(seconds)
        last, elapsed = boost.table(), time.monotonic() - started
        engines = counter.read() if counter else None
        front.add(boost.foreground_pid())
    finally:
        if counter:
            counter.close()
    mine = last[engine.os.getpid()]
    ours = boost.tree(mine.pid, last)
    by_pid = defaultdict(list)
    for pid, luid, kind, percent in engines or ():
        by_pid[pid].append((luid, kind.lower(), percent))
    apps, games = {}, []
    for p in last.values():
        old = first.get(p.pid)
        if p.session != mine.session or p.pid in ours or not old or old.created != p.created:
            continue
        path = boost.image(p.pid, p.created)
        kind = boost.classify(p.name, path)
        app = apps.setdefault(
            p.name.lower(),
            dict(name=p.name, category=kind.category, locked=bool(kind.locked), processes=0,
                 cpu=0.0, private=0, written=0.0, encode=0.0, gpu=0.0, front=False),
        )  # fmt: skip
        app["processes"] += 1
        app["front"] |= p.pid in front
        app["cpu"] += 100 * (p.cpu - old.cpu) / (elapsed * boost.CPUS * 1e7)
        app["private"] += p.private
        app["written"] += max(0, p.written - old.written) / elapsed
        busiest = defaultdict(float)
        for luid, name, percent in by_pid[p.pid]:
            if "encode" in name or "codec" in name:
                app["encode"] += percent
            else:
                app["gpu"] += percent
            if name.startswith("3d"):
                busiest[luid] += percent
        if boost.is_game(path, known):
            luid = max(busiest, key=busiest.get) if busiest else None
            games.append(dict(name=p.name, path=path, luid=luid, gpu=busiest.get(luid, 0.0)))
    return dict(seconds=elapsed, apps=apps, games=games, counters=engines is not None)


def _driver_worker(pipe, device):
    """Runs in a short-lived process, like Kiln's other vendor calls."""
    try:
        from driver_api import UINT, Nvidia

        class Vrr(c.Structure):
            _fields_ = [("version", UINT), ("flags", UINT), ("reserved", UINT * 4)]

        result = {}
        with Nvidia().open() as api:
            for key in ("vsync", "limit"):
                try:
                    result[key] = api.read(key)[0]
                except RuntimeError:
                    result[key] = None  # No override stored, or the driver would not say.
            try:
                ident, info = UINT(), Vrr()
                info.version = c.sizeof(info) | 1 << 16
                api.call(0xAE457190, c.c_char_p(device.encode("ascii")), c.byref(ident))
                api.call(0xDF8FDA57, int(ident.value), c.byref(info))
                # Bits: active, possible, requested, indicator, display in VRR mode. A capable display
                # with nothing requested may only be waiting for a game, so that stays unknown.
                on, possible = info.flags & 0b10101, info.flags & 0b10
                result["vrr"] = True if on else None if possible else False
            except RuntimeError:
                result["vrr"] = None
        pipe.send(result)
    except Exception as exc:
        pipe.send(str(exc))
    finally:
        pipe.close()


def driver():
    """NVIDIA sync settings for the main display. Reads only."""
    if not (SYSTEM / "nvapi64.dll").is_file():
        raise Unavailable("Only NVIDIA drivers report these settings to Kiln.")
    device = next((d["device"] for d in displays() if d["primary"]), None)
    if not device:
        raise Unavailable("No main display was reported.")
    context = mp.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    child = context.Process(target=_driver_worker, args=(send, device), daemon=True)
    child.start()
    send.close()
    try:
        if not receive.poll(12):
            raise TimeoutError("The graphics driver did not answer.")
        try:
            result = receive.recv()
        except EOFError:
            raise RuntimeError("The graphics driver session ended early.") from None
        if isinstance(result, str):
            raise RuntimeError(result)
        return result
    finally:
        receive.close()
        child.join(1)
        if child.is_alive():
            child.terminate()


PROBES = {
    "displays": (displays, 6),
    "memory": (memory, 18),
    "commit": (commit, 4),
    "graphics": (graphics, 10),
    "preferences": (preferences, 5),
    "power": (power, 5),
    "storage": (storage, 6),
    "security": (security, 4),
    "leftovers": (leftovers, 5),
    "tcp": (tcp, 18),
    "firmware": (firmware, 5),
    "startup": (startup, 8),
    "tasks": (tasks, 23),
    "boot": (boot_events, 14),
    "activity": (activity, 20),
    "driver": (driver, 16),
}


# ---------------------------------------------------------------- rules


def _refresh(facts):
    for number, d in enumerate(facts["displays"], 1):
        best = max(d["rates"], default=0)
        # 59 and 60, or 143 and 144, are the same mode under two names.
        if d["hertz"] > 1 and best > d["hertz"] * 1.03 and best - d["hertz"] > 2:
            yield Finding(
                f"display-refresh:{d['device'].strip(chr(92) + '.').lower()}",
                "Display",
                f"Display {number} runs at {d['hertz']} Hz but offers {best} Hz",
                "Windows is showing fewer frames than this screen can. If you chose a lower or "
                "dynamic rate to save battery, leave it.",
                f"{d['hertz']} Hz at {d['width']} × {d['height']}. Highest offered: {best} Hz.",
                f"A new frame every {1000 / best:.1f} ms instead of {1000 / d['hertz']:.1f} ms. "
                "This is arithmetic, not an FPS gain.",
                DOCS["refresh"],
                "high" if best >= d["hertz"] * 1.5 else "medium",
                page(
                    "display-advanced",
                    f"Choose Display {number}.",
                    f"Set the refresh rate to {best} Hz.",
                ),
                rank=10,
            )


_RATED = (
    re.compile(r"^CM[A-Z]{1,3}\d+G[A-Z]\w*?[A-Z](\d{4})[CZ]\d\d"),  # Corsair
    re.compile(r"^F[45]-(\d{4})[A-Z]\d"),  # G.Skill
    re.compile(r"^KF[45](\d\d)[CRS]\d\d"),  # Kingston FURY
)


def rated_speed(module):
    """Highest speed this module claims, from the firmware or its part number. None if unclear."""
    speeds = [module.get("speed") or 0]
    for pattern in _RATED:
        if match := pattern.match((module.get("part") or "").strip().upper()):
            speeds.append(int(match[1]) * (100 if len(match[1]) == 2 else 1))
    best = max(speeds)
    return best if 800 <= best <= 12000 else None


def _memory(facts):
    data = facts["memory"]
    modules = data["modules"]
    if re.search(r"virtual|vmware|kvm|qemu", data.get("model") or "", re.I):
        return
    soldered = any(m.get("type") in (27, 28, 29, 30, 35) for m in modules)  # LPDDR
    rated = [rated_speed(m) for m in modules]
    running = [m.get("running") or 0 for m in modules]
    if modules and all(rated) and all(800 <= r <= 12000 for r in running) and not soldered:
        target, actual = min(rated), min(running)
        halved = 1.9 <= target / actual <= 2.1  # Some firmware reports the clock, not the data rate
        if actual < target * 0.95 and not halved:
            crowded = " Four modules often cannot reach the rated speed." if len(modules) > 2 else ""
            yield Finding(
                "ram-speed", "Memory", "Your memory may run below its rated speed",
                "The memory profile (XMP or EXPO) is probably off in the firmware. It is a firmware "
                "overclock, so check stability afterwards." + crowded,
                f"Running at {actual} MT/s. The modules claim {target} MT/s.",
                f"{NO_FIGURE}. Tests show the most benefit in games limited by the CPU.",
                DOCS["ram"], "high",
                guide(
                    "Check the speed printed on the memory kit and your motherboard's supported list.",
                    "Restart into the firmware setup, usually with Delete or F2.",
                    "Turn on the XMP, DOCP or EXPO profile, then save and exit.",
                    "Run a memory test. If the PC is unstable, turn the profile off again.",
                ),
                rank=12,
            )  # fmt: skip
    if len(modules) == 1 and not soldered and modules[0].get("form") in (8, 12):
        yield Finding(
            "ram-single", "Memory", "Only one memory module is installed",
            "One module usually means one memory channel, which halves memory bandwidth. A matched "
            "second module fixes that.",
            f"One module of {(modules[0].get('size') or 0) / GIB:.0f} GB.",
            f"{NO_FIGURE}. The effect depends heavily on the CPU and game.",
            DOCS["channels"], "high",
            guide(
                "Check in Task Manager, Performance, Memory how many slots are used.",
                "Buy a matching kit of two modules and use the slots the motherboard manual names.",
            ),
            rank=14,
        )  # fmt: skip


def _pressure(facts):
    data = facts["commit"]
    installed = data["total"]
    used = data["commit"] / data["limit"] if data["limit"] else 0
    free = data["available"] / installed
    measured = (
        f"{data['commit'] / GIB:.1f} of {data['limit'] / GIB:.1f} GB committed, "
        f"{data['available'] / GIB:.1f} of {installed / GIB:.1f} GB RAM available."
    )
    if used >= 0.9 or (free < 0.08 and data["commit"] > installed):
        yield Finding(
            "ram-pressure", "Memory", "Memory is nearly used up right now",
            "Windows is close to its limit, so apps may be paged to disk and stutter or fail. "
            "Closing the largest apps helps at once.",
            measured, NO_FIGURE, DOCS["commit"], "high",
            guide(
                "Open Task Manager, Processes and sort by Memory.",
                "Close what you do not need during a game, starting with browser tabs.",
                "If this is normal for you, more RAM is the real fix.",
            ),
            rank=16,
        )  # fmt: skip
    elif installed <= 8.5 * GIB:
        yield Finding(
            "ram-low", "Memory", f"This PC has {installed / GIB:.0f} GB of RAM",
            "Many current games plus a browser and voice chat need more than this. Two modules of "
            "8 GB are the usual next step.",
            measured, NO_FIGURE, DOCS["commit"], "medium",
            guide(
                "Close browsers and launchers before a game.",
                "Check the motherboard or laptop manual for the memory type it accepts.",
            ),
            rank=18,
        )  # fmt: skip


def bar_capable(name):
    """Cards whose makers support Resizable BAR. Integrated graphics are left out."""
    return bool(
        re.search(r"RTX\s*[3-9]0[5-9]0|RX\s*[5-9]\d{3}\b|Arc\W+(?:TM\W+)?(?:Pro\s*)?[AB]\d{2,3}\b", name)
    )


def _rebar(facts):
    for a in facts["graphics"]["adapters"]:
        if not bar_capable(a["name"]) or not a["bar"] or a["video"] < 2 * GIB:
            continue
        if a["bar"] <= CLASSIC_BAR:
            yield Finding(
                "gpu-rebar", "Graphics", "Resizable BAR is off",
                f"{a['name']} supports it, but the CPU can only reach the card's memory through a "
                "small window. It needs a compatible CPU, motherboard firmware and UEFI boot. A few "
                "games run slower with it, and NVIDIA only uses it in games it has approved.",
                f"{a['bar'] / MIB:.0f} MB window for {a['video'] / GIB:.0f} GB of video memory.",
                "Small on average and different in every game, including some losses. "
                "Test the games you play.",
                DOCS["rebar"], "medium",
                guide(
                    "Update the motherboard firmware if it lacks the option. Suspend BitLocker first.",
                    "In the firmware setup turn on Above 4G Decoding and Resizable BAR.",
                    "Keep UEFI boot. If Windows was installed in legacy (CSM) mode, stop here.",
                    "Run this check again and compare your own games before and after.",
                ),
                rank=20,
            )  # fmt: skip
            return


def _wrong_gpu(facts):
    data = facts["graphics"]
    adapters = data["adapters"]
    if len(adapters) < 2 or data["saving"] in (None, adapters[0]["luid"]):
        return
    fast = adapters[0]
    names = {a["luid"]: a["name"] for a in adapters}
    seen = set()
    for game in (facts.get("activity") or {}).get("games", ()):
        if game["luid"] not in names or game["gpu"] < 5:
            continue
        seen.add(game["path"].lower())  # What the game does now says more than a stored choice.
        if game["luid"] != fast["luid"]:
            yield _gpu_finding(
                game["path"], "uses", f"Rendering on {names[game['luid']]} at {game['gpu']:.0f}%.", fast
            )
    for path, choice in ((facts.get("preferences") or {}).get("games") or {}).items():
        if choice == 1 and path.lower() not in seen:
            yield _gpu_finding(
                path, "is set to use", "Set to Power saving in Windows. Kiln has not seen it run.", fast
            )


def _gpu_finding(path, verb, measured, fast):
    name = path.rpartition("\\")[2]
    return Finding(
        f"gpu-choice:{path.lower()}", "Graphics", f"{name} {verb} the slower graphics adapter",
        f"This PC also has {fast['name']}, which Windows ranks as the faster one. Leave it if you "
        "chose this to save battery.",
        measured, f"{NO_FIGURE}. It depends on the two adapters.",
        "https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_6/ne-dxgi1_6-dxgi_gpu_preference",
        "high", Action("setting", f"gpu:2:{path}"), rank=8,
    )  # fmt: skip


_SAVER_PLAN = "a1841308-3541-4fab-bc81-f71556f20b4a"
_SAVER_MODE = "961cc777-2547-4f9d-8174-7d86181b8a7a"


def _power(facts):
    data = facts["power"]
    source = "AC" if data["plugged"] else "DC" if data["plugged"] is False else None
    if source == "AC" and data["maximum"]["AC"] < 100:
        cap = data["maximum"]["AC"]
        yield Finding(
            "cpu-cap", "Processor", f"The CPU is capped at {cap}% while plugged in",
            "The active power plan stops the CPU from reaching full speed. On most CPUs anything "
            "below 100% also turns boost off. Keep it if you set it to control heat or noise.",
            f"Maximum processor state: {cap}%.",
            f"{NO_FIGURE}. It can be large when a game waits on the CPU.",
            DOCS["power"], "high",
            Action("setting", f"power:{data['plan']}:max:AC:100"), rank=6,
        )  # fmt: skip
    if source == "AC":
        plan, mode = data["plan"] == _SAVER_PLAN, data["overlay"] == _SAVER_MODE
        if plan or mode or data["saver"]:
            what = (
                "Power saver plan" if plan else "Best power efficiency mode" if mode else "Energy saver"
            )
            yield Finding(
                "power-saver", "Processor", f"{what} is on while plugged in",
                "Windows is holding the CPU back to save energy, although the PC has mains power.",
                f"Active now: {what}.", NO_FIGURE, DOCS["power"], "high",
                page("powersleep", "Set the plugged-in power mode to Balanced or Best performance."),
                rank=7,
            )  # fmt: skip


def _storage(facts):
    data = facts["storage"]
    if data["spinning"]:
        yield Finding(
            "system-hdd", "Storage", "Windows runs from a hard disk",
            "A hard disk is far slower than an SSD at the small reads that starting Windows, apps "
            "and games depend on. Moving Windows to an SSD is the largest upgrade for this PC.",
            f"The {SYSTEM.drive} drive reports a seek penalty, so it is a spinning disk.",
            f"{NO_FIGURE}, but sign-in, app starts and loading are affected most.",
            "https://learn.microsoft.com/en-us/windows-hardware/design/minimum/minimum-hardware-requirements-overview",
            "high",
            guide(
                "Back up your files.",
                "Check whether the PC takes an M.2 or a 2.5 inch SATA SSD.",
                "Clone the drive with the SSD maker's tool, or install Windows fresh.",
            ),
            rank=2,
        )  # fmt: skip
    if data["free"] < 20 * GIB:
        yield Finding(
            "disk-space", "Storage", f"Only {data['free'] / GIB:.1f} GB is free on the Windows drive",
            "Updates, shader caches and the page file need room. When they run out, games stutter "
            "and updates fail.",
            f"{data['free'] / GIB:.1f} of {data['total'] / GIB:.0f} GB free.",
            NO_FIGURE,
            "https://support.microsoft.com/en-us/windows/free-up-drive-space-in-windows-85529ccb-c365-490d-b548-831022bc9b32",
            "high" if data["free"] < 5 * GIB else "medium",
            page("storagesense", "Review each entry before removing it, especially Downloads."),
            rank=4,
        )  # fmt: skip


def _security(facts):
    on = facts["security"]["memory_integrity"]
    yield Finding(
        "memory-integrity", "Security", f"Memory integrity is {'on' if on else 'off'}",
        "It stops malicious drivers from loading and costs some CPU performance. Kiln never changes "
        "it. Turning it off makes the PC easier to compromise, and some anti-cheats require it."
        if on
        else "Games avoid its CPU cost, but the PC has less protection against malicious drivers. "
        "Kiln never changes it. Some anti-cheats require it.",
        f"Windows reports it as {'running' if on else 'not running'}.",
        "Published game tests found it costs about 5% on average and less at 4K. Security comes first."
        if on
        else "Nothing to gain here. It is already off.",
        DOCS["integrity cost" if on else "integrity"], "info", Action("page", "windowsdefender://coreisolation"), rank=80,
    )  # fmt: skip


def _windows_games(facts):
    data = facts["preferences"]
    if data["game_mode"] == 0:
        yield Finding(
            "game-mode", "Games", "Game Mode is off",
            "Game Mode holds back Windows Update and background work while you play. AMD needs it on "
            "for CPUs with two core groups, such as the 7950X3D.",
            "Turned off in Windows settings.", f"{NO_FIGURE}. Usually small.",
            "https://support.xbox.com/en-US/help/games-apps/game-setup-and-play/use-game-mode-gaming-on-pc",
            "low", Action("setting", "AutoGameModeEnabled"), rank=30,
        )  # fmt: skip
    if data["windowed"] == 0:
        yield Finding(
            "windowed-games", "Games", "Optimizations for windowed games are off",
            "This Windows 11 option gives older DirectX 10 and 11 games in a window the faster "
            "presentation path that newer games already use.",
            "Turned off in Windows settings.", f"{NO_FIGURE}. Microsoft describes lower latency.",
            DOCS["windowed"], "low",
            page("display-advancedgraphics", "Turn on Optimizations for windowed games.", "Restart the game."),
            rank=28,
        )  # fmt: skip


def _scheduling_rule(facts):
    for a in facts["graphics"]["adapters"][:1]:
        if a["scheduling"] == (True, False):
            yield Finding(
                "hags", "Graphics", "Hardware-accelerated GPU scheduling is off",
                "Games run about the same either way. It matters if you use frame generation, which "
                "needs it on NVIDIA cards.",
                f"{a['name']} supports it and reports it as off.",
                "Close to none in average FPS. It unlocks frame generation.",
                DOCS["hags"], "low",
                page(
                    "display-advancedgraphics",
                    "Turn on Hardware-accelerated GPU scheduling.",
                    "Restart the PC and test your games and capture software.",
                ),
                rank=40,
            )  # fmt: skip


def _interrupts(facts):
    states = [(a["name"], a["msi"]) for a in facts["graphics"]["adapters"] if a["msi"] in (0, 1)]
    if states:
        yield Finding(
            "gpu-msi", "Graphics", "Graphics interrupt mode",
            "A status check only. Current drivers pick the right mode, and forcing it showed no gain "
            "in testing.",
            "; ".join(f"{n}: {'message signaled (modern)' if on else 'line based (old)'}" for n, on in states),
            "None expected.", DOCS["msi"], "info", INFO, rank=90,
        )  # fmt: skip


def _needed(entry):
    """Startup items people rely on, such as voice, capture, security or controller software."""
    if entry["name"] == "SecurityHealth":
        return True
    if not entry["exe"] or entry["exe"] == "steam.exe":  # Steam starts by itself when a game needs it.
        return False
    kind = boost.classify(entry["exe"], "?")
    # A shared Windows host such as conhost.exe says nothing about the app it runs.
    return bool(kind.locked) and kind.category != boost.WINDOWS


def _startup(facts):
    entries = list(facts.get("startup") or ())
    for task in (facts.get("tasks") or {}).get("signin", ()):
        exe = str(task["run"]).rpartition("\\")[2].lower()
        entries.append(dict(name=task["name"], source="Scheduled task", on=task["on"], exe=exe))
    on = [e for e in entries if e["on"]]
    optional, seen = [], set()
    for e in on:
        if e["name"].lower() not in seen and not _needed(e):
            seen.add(e["name"].lower())
            optional.append(e)
    apps = (facts.get("activity") or {}).get("apps", {})
    # A shared Windows host such as conhost.exe says nothing about the app it runs.
    running = [
        apps[x]
        for x in sorted({e["exe"] for e in optional})
        if x in apps and apps[x]["category"] != boost.WINDOWS
    ]
    memory = sum(a["private"] for a in running) / MIB
    cpu = sum(a["cpu"] for a in running)
    if len(optional) >= 3:
        cost = (
            f" {len(running)} of the optional ones {'is' if len(running) == 1 else 'are'} running now, using {memory:,.0f} MB and {cpu:.1f}% CPU."
            if running
            else ""
        )
        names = ", ".join(f"{e['name']} ({e['source'].lower()})" for e in optional[:12])
        yield Finding(
            "startup-load", "Startup", f"{len(optional)} optional apps start when you sign in",
            f"Turn off the ones you do not need straight away. They still open normally. Keep anything "
            f"you rely on in the background. {names}.",
            f"{len(on)} of {len(entries)} startup items are on.{cost}",
            f"{NO_FIGURE}. Expect a quicker sign-in and more free memory.",
            DOCS["startup"],
            "medium" if len(optional) >= 8 or memory >= 1024 or cpu >= 3 else "low",
            page("startupapps", "Task Manager, Startup apps shows the measured impact of each app."),
            rank=22,
        )  # fmt: skip


_RECORDERS = {
    "obs64.exe", "obs32.exe", "streamlabs obs.exe", "streamlabs desktop.exe", "medal.exe",
    "medalencoder.exe", "outplayed.exe", "nvcontainer.exe", "nvidia share.exe", "nvidia overlay.exe",
    "amdrsserv.exe", "radeonsoftware.exe", "gamebar.exe", "gamebarftserver.exe", "bcastdvr.exe", "action.exe",
    "bandicam.exe", "bdcam.exe", "dxtory.exe", "fraps.exe", "steam.exe", "xsplit.core.exe", "sharex.exe",
}  # fmt: skip
# Programs whose only job is to draw over a game. Tools that merely can, such as Afterburner, are left out.
_OVERLAYS = {
    "gameoverlayui.exe", "gameoverlayui64.exe", "nvidia overlay.exe", "overwolf.exe", "rtss.exe",
}  # fmt: skip


def _background(facts):
    data = facts["activity"]
    playing = {g["name"].lower() for g in data["games"]}
    heavy = [
        a
        for k, a in data["apps"].items()
        if k not in playing
        and not a.get("front")  # The app in use right now is not background work.
        and a["category"] not in (boost.WINDOWS, boost.SECURITY, boost.ANTICHEAT, boost.DRIVER)
        and (a["cpu"] >= 5 or (a["cpu"] >= 2 and not a["locked"]) or a["gpu"] >= 10)
    ]
    heavy.sort(key=lambda a: -max(a["cpu"], a["gpu"] / 4))
    if heavy:
        total = sum(a["cpu"] for a in heavy)
        parts = [
            f"{a['name']} {a['cpu']:.1f}% CPU" + (f", {a['gpu']:.0f}% GPU" if a["gpu"] >= 1 else "")
            for a in heavy[:6]
        ]
        yield Finding(
            "background-load", "Running apps",
            f"{len(heavy)} background app{'s are' if len(heavy) != 1 else ' is'} busy right now",
            "They compete with a game for CPU or GPU time. If you need them running, leave them. "
            "A game session can slow optional ones while you play and put them back afterwards.",
            f"Over {data['seconds']:.0f} seconds: {'; '.join(parts)}. Shares are of the whole PC.",
            f"{NO_FIGURE}. It helps when the CPU is close to full.",
            DOCS["background"], "high" if total >= 25 else "medium" if total >= 8 else "low",
            guide(
                "Close the ones you do not need, or turn off their background activity.",
                "Start a game session in Kiln to slow the optional ones only while you play.",
            ),
            rank=24,
        )  # fmt: skip
    recording = [a for k, a in data["apps"].items() if k in _RECORDERS and a["encode"] >= 0.5]
    if len(recording) >= 2:
        yield Finding(
            "duplicate-recorders", "Running apps", f"{len(recording)} apps are encoding video at once",
            "Each one may be recording, streaming or in a call. If two of them record the same game, keep "
            "the one whose clips you use and turn off background recording in the other.",
            "; ".join(f"{a['name']} video encoder {a['encode']:.1f}%" for a in recording) + ".",
            f"{NO_FIGURE}. Depends on the encoder and disk.",
            DOCS["recording"], "medium",
            page("gaming-gamedvr", "If both record your games, turn off instant replay in one of them."),
            rank=26,
        )  # fmt: skip
    overlays = [
        a for k, a in data["apps"].items() if k in _OVERLAYS and (a["cpu"] >= 0.5 or a["gpu"] >= 0.5)
    ]
    if len(overlays) >= 2 and data["games"]:
        yield Finding(
            "duplicate-overlays", "Running apps", f"{len(overlays)} overlay apps may be drawing over your game",
            "Kiln sees that they are busy while a game runs, not what they draw. If you see more than one "
            "overlay, keep the one you use and turn the rest off in their own settings.",
            "; ".join(f"{a['name']} {a['cpu']:.1f}% CPU, {a['gpu']:.1f}% GPU" for a in overlays) + ".",
            NO_FIGURE, DOCS["recording"], "low", guide("Turn off the overlay inside each app you do not need."),
            rank=27,
        )  # fmt: skip


def _sync(facts):
    data = facts["driver"]
    display = next((d for d in facts.get("displays") or () if d["primary"]), None)
    if data["vsync"] == 0x47814940 and data["vrr"] is False:
        yield Finding(
            "vsync-forced", "Graphics", "V-Sync is forced on for every game",
            "Frames wait for the screen, which adds delay. Let each game decide, or use a "
            "G-SYNC or FreeSync display together with a frame cap.",
            "The NVIDIA driver forces V-Sync on, and variable refresh is not active on the main display.",
            f"{NO_FIGURE}. It affects input delay, not average FPS.", DOCS["vsync"], "medium",
            Action("setting", f"driver:base:vsync:{0x60925292}"), rank=32,
        )  # fmt: skip
    if data["vrr"] and display and data["limit"] is not None:
        hertz, cap = display["hertz"], data["limit"]
        if cap == 0 or cap >= hertz:
            yield Finding(
                "vrr-cap", "Graphics", "Games can run faster than your screen can show",
                "Variable refresh stops helping once a game runs faster than the screen. A cap a few "
                "frames below the refresh rate keeps it working. Kiln cannot see caps set inside games.",
                f"Variable refresh is active at {hertz} Hz. Driver cap: {f'{cap} FPS' if cap else 'off'}.",
                f"{NO_FIGURE}. Steadier delay, with a slightly lower peak FPS.", DOCS["cap"], "low",
                guide(
                    f"In the game's own settings, set a frame limit near {hertz - hertz * hertz // 3600} FPS.",
                    "If the game has no limiter, use one driver or tool limiter. Never stack two.",
                ),
                rank=34,
            )  # fmt: skip


def affected_ryzen(name):
    """Socket AM4 desktop Ryzen from Zen+ to Zen 3. Laptop and handheld parts are left out."""
    return bool(re.search(r"Ryzen \d (?:PRO )?[2-5]\d{3}(?:X3D|XT|X|GE|G|F)?(?=\s|$)", name))


def _ftpm(facts):
    data = facts["firmware"]
    # AMD's fix is AGESA 1.2.0.7, which reached boards from May 2022. Older firmware cannot have it.
    if data["tpm"] and affected_ryzen(data["cpu"]) and data["date"] < "2022-05-01":
        yield Finding(
            "amd-ftpm", "Firmware", "Old firmware can cause short freezes on this Ryzen PC",
            "Some AM4 boards paused the whole PC for a second or two while the firmware TPM wrote to "
            "its memory. A firmware update fixes it. Do not turn the TPM off, because BitLocker, "
            "Windows Hello and some games need it.",
            f"{data['cpu']} with firmware from {data['date']}. A TPM is in use.",
            "Removes the freezes if you have them. No change otherwise.", DOCS["ftpm"], "medium",
            guide(
                "Save your BitLocker recovery key, then suspend BitLocker.",
                "Install the newest firmware from your motherboard maker (AGESA 1.2.0.7 or later).",
                "Do not interrupt the update. Turn BitLocker back on afterwards.",
            ),
            rank=36,
        )  # fmt: skip


_TUNING = {
    0: ("disabled", 64 * 1024, "high"),
    1: ("highly restricted", 256 * 1024, "medium"),
    2: ("restricted", 1024 * 1024, "low"),
}


def _repairs(facts):
    left, disk, ram = facts["leftovers"], facts.get("storage") or {}, facts.get("commit") or {}
    spinning = disk.get("spinning")
    small = ram.get("total", 1 << 60) <= 8.5 * GIB
    if left["sysmain"] == 4 and (spinning or small):
        yield Finding(
            "repair-sysmain", "Repair", "SysMain has been disabled",
            "SysMain preloads the apps you use and runs memory compression. Without it, "
            f"{'a hard disk' if spinning else 'a PC with little RAM'} opens apps more slowly.",
            "The service is set to Disabled.", f"{NO_FIGURE}. Microsoft advises against disabling it.",
            DOCS["services"], "medium",
            guide(
                "Open Services (services.msc) and find SysMain.",
                "Set Startup type to Automatic, choose Apply, then Start.",
            ),
            repair=True, rank=42,
        )  # fmt: skip
    if left["trim"] == 1 and spinning is False:  # Only when Windows says this is an SSD
        yield Finding(
            "repair-trim", "Repair", "SSD clean-up (TRIM) is turned off",
            "Windows no longer tells the SSD which data was deleted, so writes slow down over time.",
            "DisableDeleteNotification is 1. The Windows default is 0.", NO_FIGURE, DOCS["trim"], "medium",
            guide(
                "Open Terminal as administrator.",
                "Run: fsutil behavior set DisableDeleteNotify 0",
                "Open Optimize Drives and optimize the SSD once.",
            ),
            repair=True, rank=44,
        )  # fmt: skip
    boot = {o.partition("=")[0]: o.partition("=")[2] for o in left["boot"]}
    overrides = [
        name
        for name in ("USEPLATFORMCLOCK", "USEPLATFORMTICK", "DISABLEDYNAMICTICK")
        if name in boot and boot[name] not in ("NO", "FALSE", "0")
    ]
    if overrides:
        slow = "USEPLATFORMCLOCK" in overrides or "USEPLATFORMTICK" in overrides
        names = ", ".join(o.lower() for o in overrides)
        yield Finding(
            "repair-boot-clock", "Repair", "Old timer tweaks are still active",
            "Tweak packs add these to change how Windows keeps time. Microsoft documents them for "
            "debugging. "
            + ("They make every clock read slower." if slow else "This one mainly raises idle power use."),
            f"Windows started with: {names}.",
            f"{NO_FIGURE}." + ("" if slow else " Expect lower idle power, not more FPS."),
            DOCS["bcd"], "medium" if slow else "low",
            guide(
                "Save your BitLocker recovery key if the drive is encrypted.",
                "Open Terminal as administrator.",
                *(f"Run: bcdedit /deletevalue {o.lower()}" for o in overrides),
                "Restart and run this check again.",
            ),
            repair=True, rank=46,
        )  # fmt: skip
    if left["nvme"]:
        yield Finding(
            "repair-nvme-override", "Repair", "Leftovers of an unsupported SSD driver tweak",
            "Microsoft has blocked this shortcut. The leftovers can make Windows repair tools report "
            "damage and can stop an encrypted PC from starting after an update.",
            f"{len(left['nvme'])} override value{'s' if len(left['nvme']) != 1 else ''} found.",
            "Removes a risk. No speed gain.", DOCS["nvme"], "medium",
            guide(
                "Back up your files and save your BitLocker recovery key.",
                "Undo it with the same tool that added it, if you still have it.",
                r"Otherwise, in Registry Editor open HKLM\SYSTEM\CurrentControlSet\Policies\Microsoft"
                r"\FeatureManagement\Overrides and delete only: " + ", ".join(left["nvme"]) + ".",
                "Restart.",
            ),
            repair=True, rank=41,
        )  # fmt: skip
    if left["cache"] == 1:
        yield Finding(
            "repair-system-cache", "Repair", "Windows is tuned as a file server",
            "LargeSystemCache favors the file cache over your apps and games.",
            "LargeSystemCache is 1. The Windows default is 0.", NO_FIGURE,
            "https://learn.microsoft.com/en-us/previous-versions/windows/it-pro/windows-server-2003/cc784562(v=ws.10)",
            "low",
            guide(
                "In Registry Editor open HKLM\\" + CONTROL + r"\Session Manager\Memory Management.",
                "Set LargeSystemCache to 0 and restart.",
            ),
            repair=True, rank=48,
        )  # fmt: skip
    if left["paging"] == 1 and small:
        yield Finding(
            "repair-paging-executive", "Repair", "A tweak keeps Windows itself locked in memory",
            "DisablePagingExecutive keeps Windows code in RAM that could otherwise make room for apps.",
            "DisablePagingExecutive is 1. The Windows default is 0.", NO_FIGURE,
            "https://learn.microsoft.com/en-us/windows-hardware/test/wpt/wpr-command-line-options", "low",
            guide(
                "In Registry Editor open HKLM\\" + CONTROL + r"\Session Manager\Memory Management.",
                "Set DisablePagingExecutive to 0 and restart.",
            ),
            repair=True, rank=49,
        )  # fmt: skip


def _pagefile(facts):
    data = facts["commit"]
    if data.get("pagefiles") == [] and data["limit"] <= data["total"] * 1.01:
        yield Finding(
            "repair-pagefile", "Repair", "The page file is turned off",
            "Without it Windows cannot move idle memory out of RAM. Games and apps crash when "
            "memory runs out, even if some RAM looks free.",
            f"The commit limit is {data['limit'] / GIB:.1f} GB with {data['total'] / GIB:.1f} GB of RAM.",
            "Prevents out-of-memory crashes. No FPS gain.", DOCS["commit"], "high",
            guide(
                "Press Win + R and run SystemPropertiesPerformance.",
                "Open Advanced, Virtual memory, Change.",
                "Tick Automatically manage paging file size for all drives, then restart.",
            ),
            repair=True, rank=38,
        )  # fmt: skip


def _network(facts):
    data = facts["tcp"]
    if data["level"] in _TUNING and not data["managed"]:
        name, window, severity = _TUNING[data["level"]]
        ceiling = window * 8 / 0.05 / 1e6
        yield Finding(
            "repair-tcp-window", "Repair", "Windows is limiting your download speed",
            "A network setting (TCP receive window) is lower than normal, often left behind by a tweak pack. "
            "Single downloads can be slower. Most games are not affected, because they send data another way.",
            f"Receive window tuning is {name}. The Windows default is normal.",
            f"One download over a 50 ms connection tops out near {ceiling:,.0f} Mbps. Arithmetic from the "
            "window size. Launchers that open many connections are affected less.",
            DOCS["tcp"], severity, Action("setting", "stack:tcp"), repair=True, rank=43,
        )  # fmt: skip


def _optimise(facts):
    if facts["tasks"].get("optimise") is False:
        yield Finding(
            "repair-optimise", "Repair", "Scheduled drive optimization is turned off",
            "Windows uses this weekly task to trim SSDs and defragment hard disks.",
            "The ScheduledDefrag task is disabled.", NO_FIGURE, DOCS["trim"], "low",
            guide("Open Optimize Drives (dfrgui).", "Choose Change settings and turn on the schedule."),
            repair=True, rank=45,
        )  # fmt: skip


RULES = (
    (_refresh, ("displays",)),
    (_memory, ("memory",)),
    (_pressure, ("commit",)),
    (_rebar, ("graphics",)),
    (_wrong_gpu, ("graphics",)),
    (_power, ("power",)),
    (_storage, ("storage",)),
    (_security, ("security",)),
    (_windows_games, ("preferences",)),
    (_scheduling_rule, ("graphics",)),
    (_interrupts, ("graphics",)),
    (_startup, ()),
    (_background, ("activity",)),
    (_sync, ("driver",)),
    (_ftpm, ("firmware",)),
    (_repairs, ("leftovers",)),
    (_pagefile, ("commit",)),
    (_network, ("tcp",)),
    (_optimise, ("tasks",)),
)


def assess(facts):
    """Turn readings into ranked findings. Returns (findings, problems). Pure, so it is easy to test."""
    findings, problems = [], []
    for rule, needs in RULES:
        if any(facts.get(n) is None for n in needs):
            continue
        try:
            findings += list(rule(facts))
        except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError) as exc:
            problems.append(f"{rule.__name__.strip('_')}: {type(exc).__name__}")
    findings.sort(key=lambda f: (LEVELS.index(f.severity), f.rank, f.id))
    return findings, problems


# ---------------------------------------------------------------- running


def scan(probes=None, progress=None, cancel=None):
    """Run every probe and rank the findings. Blocks for a few seconds, so never call it on the UI
    thread. `progress(done, total, name)` runs on the calling thread. `cancel` is a threading.Event.
    """
    probes = PROBES if probes is None else probes
    facts, results, ready = {}, {}, threading.Condition()

    def work(name, read):
        started, state, reason, data = time.monotonic(), "ok", "", None
        try:
            data = read()
            if data is None:
                state, reason = "unavailable", "Windows gave no answer."
        except Unavailable as exc:
            state, reason = "unavailable", str(exc)
        except Exception as exc:
            state, reason = "failed", f"{type(exc).__name__}: {exc}"[:200]
        with ready:
            if name not in results:  # A late answer after its timeout is ignored.
                results[name] = ProbeResult(name, state, time.monotonic() - started, reason)
                if state == "ok":
                    facts[name] = data
            ready.notify_all()

    began = time.monotonic()
    for name, (read, _) in probes.items():
        threading.Thread(target=work, args=(name, read), name=f"Check {name}", daemon=True).start()
    told = set()
    with ready:
        while len(results) < len(probes):
            now = time.monotonic() - began
            stopped = cancel is not None and cancel.is_set()
            for name, (_, limit) in probes.items():
                if name not in results and (stopped or now >= limit):
                    state = "unavailable" if stopped else "timeout"
                    reason = "Cancelled." if stopped else f"No answer within {limit:g} seconds."
                    results[name] = ProbeResult(name, state, now, reason)
            for name in list(results):
                if progress and name not in told:
                    told.add(name)
                    progress(len(told), len(probes), name)
            if len(results) < len(probes):
                waits = [limit - now for n, (_, limit) in probes.items() if n not in results]
                ready.wait(max(0.01, min([*waits, 0.2])))
        facts = dict(facts)
        ordered = [results[name] for name in probes]
    if progress:
        for name in results:
            if name not in told:
                told.add(name)
                progress(len(told), len(probes), name)
    findings, problems = assess(facts)
    ordered += [ProbeResult("rule", "failed", 0.0, text) for text in problems]
    return Report(tuple(findings), tuple(ordered), facts)


CHANGEABLE = ("graphics", "preferences", "power", "leftovers", "tcp", "startup", "driver")


def again(report, cancel=None):
    """Read again what a Kiln setting can alter and keep the rest. Much quicker than a full scan."""
    fresh = scan(probes={name: PROBES[name] for name in CHANGEABLE}, cancel=cancel)
    facts = {k: v for k, v in report.facts.items() if k not in CHANGEABLE} | fresh.facts
    read = {p.name: p for p in fresh.probes if p.name in CHANGEABLE}
    probes = [read.get(p.name, p) for p in report.probes if p.name != "rule"]
    findings, problems = assess(facts)
    probes += [ProbeResult("rule", "failed", 0.0, text) for text in problems]
    return Report(tuple(findings), tuple(probes), facts)


def start(done, **options):
    """Run scan() on its own thread. `done(report)` is called there, so hand it over with a signal."""
    thread = threading.Thread(target=lambda: done(scan(**options)), name="Kiln check", daemon=True)
    thread.start()
    return thread


def valid_action(action):
    """True when the UI can carry out this action without guessing."""
    if action.kind == "setting":
        fixed = {"AutoGameModeEnabled", "stack:tcp"}
        return action.target in fixed or bool(
            re.fullmatch(
                rf"gpu:2:.+\.exe|power:{GUID}:max:AC:100|driver:base:vsync:\d+", action.target, re.I
            )
        )
    if action.kind == "page":
        return action.target.startswith(("ms-settings:", "windowsdefender:"))
    return bool(action.steps) if action.kind == "guide" else action.kind == "info"


def main():
    report = scan()
    for f in report.findings:
        print(
            f"[{f.severity}] {f.title}\n    {f.measured}\n    Expect: {f.gain}\n    {f.action.kind} {f.action.target}"
        )
    for p in report.probes:
        print(f"{p.name:12} {p.state:12} {p.seconds:5.1f}s {p.reason}")


if __name__ == "__main__":
    main()
