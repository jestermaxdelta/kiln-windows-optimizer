"""Intel and HP services: which ones are really theirs, and which ones a PC may need to work.

Everything here only reads. machine.py decides what may be written and asks this file again, inside
the administrator helper, right before it writes.
"""

import ctypes as ct
import hashlib
import os
import re
import winreg as reg
from dataclasses import dataclass
from pathlib import Path

import psutil

SERVICES = r"SYSTEM\CurrentControlSet\Services"
# Reviewed by name: (what it does, what stops when it is off)
KNOWN = {
    "DSAService": (
        "Checks which Intel drivers this PC has and looks for newer ones.",
        "Intel Driver & Support Assistant stops finding updates. You then get Intel drivers from Windows Update or intel.com.",
    ),
    "DSAUpdateService": (
        "Keeps the Intel Driver & Support Assistant app itself up to date.",
        "That app stops updating itself.",
    ),
    "igccservice": (
        "Works in the background for Intel Graphics Command Center, the app with Intel's screen settings.",
        "That app may not open, and its hotkeys and saved color settings can stop.",
    ),
    "SystemUsageReportSvc_QUEENCREEK": (
        "Collects statistics for Intel about how this PC is used.",
        "Intel stops getting usage reports. Kiln knows of nothing else that needs it.",
    ),
    "IntelAudioService": (
        "Runs Intel's sound features on laptops, such as noise reduction and waking the PC by voice.",
        "Microphone and speaker effects can stop. On some laptops sound itself may fail.",
    ),
    "HPAppHelperCap": (
        "Lets HP's own apps, such as myHP and HP Support Assistant, work with this PC.",
        "HP apps may lose features or not open.",
    ),
    "HPNetworkCap": (
        "Tells HP's apps about the network connection.",
        "Network features inside HP's apps can stop.",
    ),
    "HPSysInfoCap": (
        "Tells HP's apps which model and parts this PC has.",
        "HP apps may not recognize the PC, so support and updates in those apps can fail.",
    ),
    "HPDiagsCap": (
        "Runs the hardware tests in HP's apps.",
        "Those hardware tests stop working.",
    ),
    "HPPrintScanDoctorService": (
        "Looks for printer and scanner problems for HP Print and Scan Doctor.",
        "That app stops finding and fixing printer problems by itself.",
    ),
}
UNKNOWN = "Kiln doesn't know what this does"
RISK = (
    "Kiln can't tell whether this PC needs it. Something you use may stop, such as hotkeys, sound or an app, or "
    "the PC itself may act up. Make a restore point first: search Start for “Create a restore point”. "
    "Leave it on unless you know what it is."
)
# Where HP and Intel themselves put these helpers. Anywhere else in the driver store they count as a driver.
DRIVER_HOME = {
    "igccservice": "igcc_dch.inf_",
    **dict.fromkeys(("hpapphelpercap", "hpnetworkcap", "hpsysinfocap", "hpdiagscap"), "hpcustomcapcomp.inf_"),
}

# Intel or HP as a word of its own, or as the first part of a joined name such as IntelAudioService or
# HPAppHelperCap. Letters inside another word never count: hpatchmon, shpamsvc, Intelligent, HPC.
_KNOWN = {name.casefold(): name for name in KNOWN}  # Windows does not care about case here
NAMES = re.compile(
    r"(?<![A-Za-z])(?:"
    r"[Ii]ntel(?![a-z])|INTEL(?![A-Za-z])"
    r"|(?:my)?(?:HP|Hp)(?![A-Za-z])|(?:my)?HP(?=[A-Z][a-z])|hp(?![A-Za-z])"
    r"|[Hh]ewlett[- ]?[Pp]ackard|HEWLETT[- ]?PACKARD"
    r")"
)
FOLDER = re.compile(r"\\(?:hp|hewlett[- ]?packard)\\", re.I)
# What a service must not be offered for. The first match gives the reason.
VITAL = (
    ("Works with the drives. Without it Windows may not start or may lose sight of a drive.",
     r"storage|\braid\b|\brst|rapid|optane|\bvmd\b|\bvroc\b|iastor|scsi|miniport|\bdisks?\b|\bssd\b|nvme"),
    ("Works with starting the PC or its firmware.",
     r"\bboot|firmware|\bbios\b|\buefi\b|sure ?(?:start|recover|run)"),
    ("Works with the network. Without it the PC may lose its connection.",
     r"network|wi-?fi|\bwlan|\bwwan|\blan\b|ethernet|bluetooth|proset|zeroconf|wireless|\bvpn\b"),
    ("Works with the screen or graphics. Without it the picture may fail.",
     r"display|graphics|\bigfx|hdcp|content protection|\bcphs|\bgpu\b|\bscreen"),
    ("Works with cooling or power. Without it the PC may run hot or slow.",
     r"thermal|cooling|\bfans?\b|\bdptf|dynamic tuning|\bipf|innovation platform|\bpower\b|battery"),
    ("Works with the security of this PC.",
     r"security|management engine|\bheci\b|management and security|\blms\b|\bjhi|dal host|trusted|\btpm\b|"
     r"\bsgx\b|encrypt|credential|password|fingerprint|authenticat|sure ?(?:click|sense|admin)|wolf"),
    ("Works with drivers.", r"\bdrivers?\b|chipset|serial ?io"),
)  # fmt: skip
VITAL = tuple((why, re.compile(pattern, re.I)) for why, pattern in VITAL)


@dataclass(frozen=True)
class Service:
    name: str
    display: str
    known: bool
    reason: str = ""  # Why it is locked. Empty when it may be offered.
    about: str = ""  # The maker's own description

    @property
    def id(self):
        """Known services keep their name. Others may hold spaces or brackets, so they get a fixed code."""
        if self.known:
            return "service:" + self.name
        return "service:oem-" + hashlib.sha256(self.name.casefold().encode()).hexdigest()[:24]


def named(name, display, path=""):
    """True for a real Intel or HP service. HP also uses joined names, such as HPWMISVC, that only its folder explains."""
    if NAMES.search(name) or NAMES.search(display):
        return True
    return name.casefold().startswith("hp") and bool(FOLDER.search(path))


def facts(name):
    """The stored entry of one service. Missing values are left out."""
    if not name or "\\" in name or "/" in name:
        raise ValueError("Unexpected service name.")
    out, key = {}, SERVICES + "\\" + name
    access = reg.KEY_READ | reg.KEY_WOW64_64KEY
    with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, key, 0, access) as handle:
        for value in ("ImagePath", "Description", "Group", "Type", "LaunchProtected", "ErrorControl", "DependOnService"):
            try:
                out[value] = reg.QueryValueEx(handle, value)[0]
            except FileNotFoundError:
                pass
    try:
        with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, key + r"\Parameters", 0, access) as handle:
            out["ServiceDll"] = reg.QueryValueEx(handle, "ServiceDll")[0]
    except OSError:
        pass
    return out


def program(info):
    """The file that does the work. For a shared host this is its DLL."""
    return os.path.expandvars(str(info.get("ServiceDll") or info.get("ImagePath") or "")).replace("/", "\\")


def windows_own(path):
    folder = str(Path(os.environ["SystemRoot"])).casefold()
    text = path.casefold().removeprefix("\\??\\").lstrip('"').replace("\\systemroot", folder, 1)
    return text.startswith((folder + "\\system32\\", folder + "\\syswow64\\")) and "\\driverstore\\" not in text


def judge(name, display, info, users=()):
    """Why this service must stay on, or an empty string. `users` are the services that need it."""
    path = program(info)
    if not path or type(info.get("Type")) is not int:
        return "Windows did not show enough about it to be sure."
    if info["Type"] & 0xC0:
        return "Windows makes a fresh copy of it for every user, so a change would not last."
    if info["Type"] & ~0x130 or info["Type"] & 0x30 not in (0x10, 0x20):
        return "It is a driver or has an unsupported service type."
    if info.get("LaunchProtected"):
        return "Windows protects it."
    if info.get("ErrorControl", 1) not in (0, 1):
        return "Windows needs it to start."
    if users:
        return "Other services need it: " + ", ".join(sorted(users, key=str.casefold)[:4]) + "."
    # The reviewed companion apps mention the feature they configure.
    # Exempt just that wording. Their path, role and dependencies still matter.
    labels = {
        "dsaservice": r"driver (?:&|and) support assistant",
        "dsaupdateservice": r"driver (?:&|and) support assistant",
        "igccservice": r"graphics command center",
        "hpnetworkcap": r"(?:hp ?)?network(?:cap| hsa service)",
    }
    text = " ".join(str(v) for v in (name, display, info.get("Description", ""), info.get("Group", ""), path))
    if phrase := labels.get(name.casefold()):
        text = re.sub(phrase, " ", text, flags=re.I)
    text = re.sub("DriverStore", " ", text, flags=re.I)  # Dedicated explanation below.
    split = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    for why, pattern in VITAL:
        if pattern.search(split) or pattern.search(text):
            return why
    low, home = path.casefold(), DRIVER_HOME.get(name.casefold())
    if "\\driverstore\\" in low and not (home and "\\driverstore\\filerepository\\" + home in low):
        return "It was installed as part of a driver."
    if windows_own(path):
        return "It runs from the Windows folder, so it may be part of Windows or of a driver."
    return ""


def installed():
    """{name: display name} for every service. psutil lists services, not drivers."""
    out = {}
    for service in psutil.win_service_iter():
        try:
            out[service.name()] = service.display_name() or service.name()
        except (OSError, psutil.Error):
            continue
    return out


def scan(services=None, read=None):
    """Every installed Intel or HP service, with the reason when it must stay on."""
    read = read or facts
    services = installed() if services is None else services

    def look(name):
        try:
            return read(name)
        except (OSError, ValueError):
            return {}

    mine = {}
    for name, display in services.items():
        if name.casefold() in _KNOWN or NAMES.search(name) or NAMES.search(display):
            mine[name] = look(name)
        elif name.casefold().startswith("hp"):
            info = look(name)
            if named(name, display, program(info)):
                mine[name] = info
    if not mine:
        return []
    users = {name.casefold(): [] for name in mine}
    for name, display in services.items():
        needs = (mine.get(name) or look(name)).get("DependOnService") or ()
        for need in [needs] if isinstance(needs, str) else needs:
            if str(need).casefold() in users:
                users[str(need).casefold()].append(display)
    found = []
    for name, info in mine.items():
        display = services[name]
        about = str(info.get("Description") or "")
        found.append(
            Service(_KNOWN.get(name.casefold(), name), display, name.casefold() in _KNOWN, judge(name, display, info, users[name.casefold()]),
                    "" if about.startswith("@") else about.strip()[:300])
        )  # fmt: skip
    return sorted(found, key=lambda s: s.display.casefold())


def check_dependents(name):
    """Ask SCM as well. An unreadable registry entry can hide a dependent."""
    api = ct.WinDLL("advapi32.dll", use_last_error=True, winmode=0x800)
    handle = ct.c_void_p
    api.OpenSCManagerW.argtypes = [ct.c_wchar_p, ct.c_wchar_p, ct.c_uint32]
    api.OpenSCManagerW.restype = handle
    api.OpenServiceW.argtypes = [handle, ct.c_wchar_p, ct.c_uint32]
    api.OpenServiceW.restype = handle
    api.CloseServiceHandle.argtypes = [handle]
    count_ptr = ct.POINTER(ct.c_uint32)
    api.EnumDependentServicesW.argtypes = [handle, ct.c_uint32, handle, ct.c_uint32, count_ptr, count_ptr]
    scm = api.OpenSCManagerW(None, None, 1)  # SC_MANAGER_CONNECT
    if not scm:
        raise ct.WinError(ct.get_last_error())
    try:
        service = api.OpenServiceW(scm, name, 8)  # SERVICE_ENUMERATE_DEPENDENTS
        if not service:
            raise ct.WinError(ct.get_last_error())
        try:
            size, count = ct.c_uint32(), ct.c_uint32()
            if not api.EnumDependentServicesW(service, 3, None, 0, ct.byref(size), ct.byref(count)):
                error = ct.get_last_error()
                if error != 234:  # ERROR_MORE_DATA means there are dependents.
                    raise ct.WinError(error)
                raise ValueError("Other services need this service.")
            if size.value or count.value:
                raise ValueError("Other services need this service.")
        finally:
            api.CloseServiceHandle(service)
    finally:
        api.CloseServiceHandle(scm)


def check(name, *, off):
    """Raise unless `name` is an Intel or HP service right now. Turning one off also needs it to be unlocked."""
    found = next((s for s in scan() if s.name == name), None)
    if not found:
        raise ValueError("Service not permitted.")
    if off and found.reason:
        raise ValueError("Kiln leaves this service on. " + found.reason)
    if off:
        check_dependents(name)
    return found
