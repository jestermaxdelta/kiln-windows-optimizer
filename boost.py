"""Game session. Slow chosen background apps while a game runs, then put every value back.

Uses Windows efficiency mode (EcoQoS plus idle priority) on the user's own processes. Nothing is
closed and nothing needs administrator rights. Every original value is on disk before it changes,
so a crash can be repaired at the next launch.
"""

import atexit
import ctypes as c
import json
import os
import re
import struct
import sys
import threading
import time
import winreg as reg
from collections import defaultdict, namedtuple
from contextlib import contextmanager
from ctypes import wintypes as wt
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from uuid import UUID

from engine import HOME, SYSTEM, atomic, serialized

THROTTLING = r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling", "PowerThrottlingOff"
POLICY_NOTE = (
    "Windows power throttling is turned off on this PC, so Game Boost may only half work: apps get a "
    "lower priority, but efficiency mode may have no effect."
)
MODE_NOTE = (
    "In the Best performance power mode Windows may ignore efficiency mode. Apps still get a lower priority."
)
STATE = HOME / "boost-session.json"
FORMAT = "kiln.boost.v1"
CPUS = os.cpu_count() or 1

NORMAL, IDLE, HIGH, REALTIME, BELOW, ABOVE = 0x20, 0x40, 0x80, 0x100, 0x4000, 0x8000
CLASSES = {NORMAL, IDLE, HIGH, BELOW, ABOVE}
SPEED = 1  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
QUERY, SET, SET_LIMITED = 0x1000, 0x0200, 0x2000
BEST_PERFORMANCE = "ded574b5-45a0-4f42-8737-46345c09c238"

_kernel = c.WinDLL("kernel32", use_last_error=True)
_nt = c.WinDLL("ntdll")
_kernel.OpenProcess.restype = wt.HANDLE
_kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel.CloseHandle.argtypes = [wt.HANDLE]
_kernel.GetPriorityClass.argtypes = [wt.HANDLE]
_kernel.SetPriorityClass.argtypes = [wt.HANDLE, wt.DWORD]
_kernel.GetExitCodeProcess.argtypes = [wt.HANDLE, c.POINTER(wt.DWORD)]
_kernel.GetProcessTimes.argtypes = [wt.HANDLE] + [c.c_void_p] * 4
_kernel.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, c.POINTER(wt.DWORD)]
for _call in (_kernel.GetProcessInformation, _kernel.SetProcessInformation):
    _call.argtypes = [wt.HANDLE, c.c_int, c.c_void_p, wt.DWORD]
_kernel.GetProcessDefaultCpuSets.argtypes = [wt.HANDLE, c.c_void_p, wt.ULONG, c.c_void_p]
_kernel.SetProcessDefaultCpuSets.argtypes = [wt.HANDLE, c.c_void_p, wt.ULONG]
_active = set()  # State files that belong to a session running in this process
_gate = threading.RLock()  # Recovery and the start of a session never overlap
_power_held = threading.Event()  # A session changed the Windows power mode and still has to put it back


class Gone(Exception):
    """The process exited, or its PID now belongs to another process."""


# ---------------------------------------------------------------- app classification

VOICE = "Voice chat"
CAPTURE = "Recording, streaming or remote access"
ANTICHEAT = "Anti-cheat"
SECURITY = "Security software"
INPUT = "Input, controller or cooling tool"
AUDIO = "Audio software"
NETWORK = "Network connection"
DRIVER = "Graphics driver component"
WINDOWS = "Part of Windows"

_LOCKED = {
    VOICE: """discord discordptb discordcanary discorddevelopment discordsystemhelper ts3client_win64
        ts3client_win32 teamspeak mumble ventrilo teams ms-teams zoom skype slack guilded webex
        ciscocollabhost whatsapp whatsapp.root signal telegram viber element rootapp""",
    CAPTURE: """obs64 obs32 obs-browser-page obs-ffmpeg-mux streamlabs xsplit.core xsplitbroadcaster
        gamebar gamebarftserver gamebarpresencewriter medal medalencoder outplayed overwolf
        nvcontainer nvsphelper64 nvsphelper nvidiaapp amdrsserv amdrssrcext radeonsoftware cncmd action
        bandicam bdcam fraps dxtory mirillis camerahub elgatocapture 4kcaptureutility sunshine
        moonlight parsecd steam steamservice gameoverlayui gameoverlayui64 rustdesk anydesk teamviewer
        rtss rtsshooksloader64 msiafterburner presentmon capframex vtubestudio sharex mstsc
        nvidiabroadcast mediasdk_server twitchstudio tiktoklivestudio""",
    ANTICHEAT: """beservice beservice_x64 vgc vgtray faceit faceitclient faceitservice esea eseaclient
        gameguard.des gamemon.des gamemon64.des xigncode xm eaanticheat.gameservice""",
    SECURITY: """msmpeng nissrv securityhealthsystray securityhealthservice mpdefendercoreservice
        smartscreen avastui avastsvc avgui avgsvc aswidsagent mbam mbamtray mbamservice ekrn egui
        bdagent bdservicehost vsserv nortonsecurity nortonui nllsvc mcshield mfemms uihost csfalconservice
        csfalconcontainer sentinelagent sentinelui sophosui savservice avp avpui kavtray 1password
        bitwarden keepassxc keepass glasswire simplewall""",
    INPUT: """lghub lghub_agent lghub_system_tray lghub_updater lcore logioptionsplus
        logioptionsplus_agent logioptions razerappengine rzsynapse razercentral rzsdkserver
        steelseriesgg steelseriesgghost steelseriesengine steelseriesengine3 icue
        corsair.service ds4windows x360ce rewasd rewasdengine rewasdtraymenu joytokey joyxoff
        betterjoyforcemu xpadder antimicrox vjoyconf tobii.eyex streamdeck autohotkey autohotkey64
        autohotkeyu64 autohotkeyu32 autohotkeyux powertoys powertoys.keyboardmanagerengine
        mousewithoutborders barrier barriers barrierc synergy hidhideclient wootility nvda jfw
        magnify vrserver vrmonitor vrcompositor vrdashboard vrwebhelper ovrserver_x64 oculusclient
        virtualdesktop.streamer gameinputsvc gameinputredistservice nzxt cam fancontrol
        armourycrate armourycrate.usersessionhelper asus_framework hwinfo64 ghelper""",
    AUDIO: """voicemeeter voicemeeterpro voicemeeter8 voicemeeter8x64 voicemod voicemoddesktop
        steelseriessonar nahimic nahimic3 nahimicservice nahimicsvc64 rtkauduservice64 rtkngui64
        ravcpl64 ravbg64 dolbydax2api dolbydax2trayicon fxsound editor equalizerapo krisp wavelink
        elgatowavelink soundpad audiorelay audiodg sonicstudio3""",
    NETWORK: """tailscale tailscaled tailscale-ipn wireguard openvpn openvpn-gui nordvpn protonvpn
        protonvpn.client expressvpn mullvad mullvad-daemon zerotier_desktop_ui zerotier-one_x64 hamachi
        hamachi-2 cloudflarewarp warp-svc radminvpn exitlag nping gearup_booster""",
    WINDOWS: """system registry smss csrss wininit winlogon services lsass lsaiso svchost dwm explorer
        fontdrvhost sihost taskhostw ctfmon conhost dllhost rundll32 runtimebroker taskmgr spoolsv
        searchindexer wudfhost applicationframehost shellexperiencehost startmenuexperiencehost
        textinputhost memcompression gamingservices gamingservicesnet""",
}
_LOCKED = {name + ".exe": why for why, names in _LOCKED.items() for name in names.split()}
_LOCKED.update({"system": WINDOWS, "registry": WINDOWS, "secure system": WINDOWS})
_LOCKED.update(
    {
        "streamlabs desktop.exe": CAPTURE,
        "streamlabs obs.exe": CAPTURE,
        "nvidia app.exe": CAPTURE,
        "nvidia overlay.exe": CAPTURE,
        "nvidia share.exe": CAPTURE,
        "nvidia broadcast.exe": CAPTURE,
        "nzxt cam.exe": INPUT,
        "razer synapse.exe": INPUT,
        "razer synapse 3.exe": INPUT,
        "memory compression": WINDOWS,
    }
)
_LOCKED_PATTERN = re.compile(
    r"anti-?cheat|battl.?eye|_be\.exe$|_eac(?:_eos)?\.exe$|^easyanticheat|^start_protected_game", re.I
)

LAUNCHER, BROWSER, UPDATER, RGB, OTHER = "Launcher", "Browser", "Updater", "RGB lighting", "Other"
TOOLS = "Coding tool or terminal"
# Somebody may count on these to keep working in the background, so Kiln never ticks them by itself.
_TOOLS = re.compile(
    r"^(?:t3[ -]?code|codex|claude|cursor|windsurf|code|vscodium|zed|opencode|gemini|aider|node|bun|deno|python[\d.]*w?|pythonw[\d.]*|"
    r"pyw?|uvx?|git|gh|rg|bash|sh|zsh|cmd|powershell|pwsh|windowsterminal|wt|openconsole|wezterm|alacritty|mintty|ssh)(?=[ .(_-])",
    re.I,
)
# Browsers that come with test and automation tools. A script drives them, not a person.
_DRIVEN = re.compile(r"\\(?:ms-playwright[^\\]*|puppeteer|selenium|\.cache|node_modules|site-packages)\\", re.I)
_DEFAULTS = {
    LAUNCHER: """steamwebhelper epicgameslauncher epicwebhelper eadesktop ealauncher ealauncherhelper
        origin originwebhelperservice ubisoftconnect upc uplaywebcore ubisoftgamelauncher
        ubisoftgamelauncher64 battle.net galaxyclient itch riotclientux riotclientuxrender
        socialclubhelper xboxpcapp xboxpcappft playnite.desktopapp playnite.fullscreenapp""",
    BROWSER: """chrome msedge firefox brave opera vivaldi arc zen librewolf waterfox thorium chromium
        floorp duckduckgo""",
    UPDATER: """googleupdate googleupdater microsoftedgeupdate braveupdate jusched jucheck adobearm
        adobe_updater ccxprocess adobegcclient onedrivestandaloneupdater""",
    RGB: """signalrgb signalrgblauncher openrgb rgbfusion mysticlight ledkeeper2 aurawallpaperservice
        lightingservice""",
}
_DEFAULTS = {name + ".exe": kind for kind, names in _DEFAULTS.items() for name in names.split()}
_DEFAULTS.update(
    {
        "rockstar games launcher.exe": LAUNCHER,
        "amazon games.exe": LAUNCHER,
        "amazon games ui.exe": LAUNCHER,
        "galaxyclient helper.exe": LAUNCHER,
        "riot client.exe": LAUNCHER,
    }
)
_SPECIFIC = {
    "steam.exe": "Runs Steam Input, the overlay and game recording",
    "steamservice.exe": "Runs Steam Input, the overlay and game recording",
}

_GAME_FOLDERS = tuple(
    s.lower()
    for s in (
        "\\steamapps\\common\\",
        "\\Epic Games\\",
        "\\GOG Games\\",
        "\\GOG Galaxy\\Games\\",
        "\\Riot Games\\",
        "\\XboxGames\\",
        "\\EA Games\\",
        "\\Origin Games\\",
        "\\Ubisoft Game Launcher\\games\\",
        "\\Rockstar Games\\",
        "\\Roblox\\Versions\\",
    )
)
_NOT_GAMES = re.compile(
    r"crash|setup|install|redist|helper|launcher|updater|report|overlay|wallpaper|server\.exe$|editor|"
    r"^(?:webwallpaper|blender|godot|unity|aseprite|lossless|3dmark|robloxstudio)|service|unins",
    re.I,
)
_WINDIR = str(SYSTEM.parent).rstrip("\\").lower() + "\\"


@dataclass(frozen=True)
class Kind:
    category: str
    selected: bool = False
    locked: str = ""  # Why this can never be slowed. Empty when the user may choose it.


def classify(name, path=None):
    """Judge one executable. `path` is None when Windows would not reveal it."""
    low = name.lower()
    if low in _LOCKED:
        return Kind(_LOCKED[low], locked=_SPECIFIC.get(low, _LOCKED[low]))
    if _LOCKED_PATTERN.search(low):
        return Kind(ANTICHEAT, locked=ANTICHEAT)
    if path is None:
        return Kind(OTHER, locked="Windows did not identify this program")
    folder = path.lower()
    if folder.startswith(_WINDIR):
        return Kind(WINDOWS, locked=WINDOWS)
    if "\\windows defender" in folder or "\\easyanticheat" in folder or "\\battleye\\" in folder:
        return Kind(SECURITY, locked=SECURITY)
    if "\\nvidia corporation\\" in folder or "\\amd\\cnext\\" in folder:
        return Kind(DRIVER, locked=DRIVER)
    if _TOOLS.search(low):
        return Kind(TOOLS)
    kind = _DEFAULTS.get(low)
    return Kind(kind, selected=True) if kind else Kind(OTHER)


# ---------------------------------------------------------------- process access

Proc = namedtuple("Proc", "pid ppid created cpu name session private read written")
_INFO = struct.Struct("<II q I I Q q q q HH4xQ i4x Q Q I I")
_USAGE = struct.Struct("<Q24xQQ")  # PrivatePageCount, then read and write byte counts
_buffer = threading.local()


def table():
    """Every process in one kernel call, keyed by PID. Times are in 100 ns units."""
    buf = getattr(_buffer, "data", None) or c.create_string_buffer(1 << 20)
    needed = wt.ULONG()
    for _ in range(6):
        status = _nt.NtQuerySystemInformation(5, buf, len(buf), c.byref(needed)) & 0xFFFFFFFF
        if status != 0xC0000004:
            break
        buf = c.create_string_buffer(max(len(buf) * 2, needed.value + 65536))
    if status:
        raise OSError(f"Windows did not list processes ({status:#x}).")
    _buffer.data = buf
    base, offset, result = c.addressof(buf), 0, {}
    while True:
        step, _, _, _, _, _, created, user, kernel, size, _, text, _, pid, ppid, _, session = (
            _INFO.unpack_from(buf, offset)
        )
        name = ""
        if text and base <= text < base + len(buf):
            name = c.wstring_at(text, size // 2)
        private, read, written = _USAGE.unpack_from(buf, offset + 200)
        result[pid] = Proc(pid, ppid, created, user + kernel, name, session, private, read, written)
        if not step:
            return result
        offset += step


def _handle(pid, created, access=QUERY):
    """Open a process and prove that it is still the reviewed one."""
    handle = _kernel.OpenProcess(access, False, pid)
    if not handle:
        error = c.get_last_error()
        if error == 87:
            raise Gone
        raise PermissionError(error, "Windows denied access to this process.")
    try:
        times = [wt.FILETIME() for _ in range(4)]
        if not _kernel.GetProcessTimes(handle, *map(c.byref, times)):
            raise c.WinError(c.get_last_error())
        code = wt.DWORD()
        _kernel.GetExitCodeProcess(handle, c.byref(code))
        if (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) != created or code.value != 259:
            raise Gone
        return handle
    except BaseException:
        _kernel.CloseHandle(handle)
        raise


@contextmanager
def _open(pid, created, access=QUERY):
    """A handle to the reviewed process. While it is open, Windows cannot give the PID to another."""
    handle = _handle(pid, created, access)
    try:
        yield handle
    finally:
        _kernel.CloseHandle(handle)


def _pin(pid, created):
    """A read-only handle that keeps a slowed app's PID from being reused, or None. See _proven()."""
    try:
        return _handle(pid, created)
    except (OSError, Gone):
        return None


def image(pid, created):
    """Full executable path, or None when Windows will not say."""
    try:
        with _open(pid, created) as handle:
            size = wt.DWORD(32768)
            text = c.create_unicode_buffer(size.value)
            if _kernel.QueryFullProcessImageNameW(handle, 0, text, c.byref(size)):
                return text.value
    except (OSError, Gone):
        pass
    return None


class _Throttle(c.Structure):
    _fields_ = [("version", wt.ULONG), ("control", wt.ULONG), ("state", wt.ULONG)]


def _read(handle):
    """[priority class, throttling control mask, throttling state mask]. Unreadable parts are None."""
    priority = _kernel.GetPriorityClass(handle) or None
    info = _Throttle(1, 0, 0)
    if _kernel.GetProcessInformation(handle, 4, c.byref(info), c.sizeof(info)):
        return [priority, info.control, info.state]
    return [priority, None, None]


def _write_priority(handle, value):
    if not _kernel.SetPriorityClass(handle, value):
        raise c.WinError(c.get_last_error())


def _write_throttle(handle, control, state):
    info = _Throttle(1, control, state)
    if not _kernel.SetProcessInformation(handle, 4, c.byref(info), c.sizeof(info)):
        raise c.WinError(c.get_last_error())


def _now():
    stamp = wt.FILETIME()
    _kernel.GetSystemTimeAsFileTime(c.byref(stamp))
    return stamp.dwHighDateTime << 32 | stamp.dwLowDateTime


def tree(root, processes):
    """The PIDs under one process. A parent must be older than its child, or the PID was reused."""
    children = defaultdict(list)
    for p in processes.values():
        children[p.ppid].append(p)
    found, queue = set(), [processes[root]] if root in processes else []
    while queue:
        parent = queue.pop()
        found.add(parent.pid)
        queue += [p for p in children[parent.pid] if p.pid not in found and p.created >= parent.created]
    return found


# ---------------------------------------------------------------- active audio


def com_call(pointer, slot, *args):
    """Call one COM method by vtable slot. Integers pass as 32-bit values."""
    vtable = c.cast(pointer, c.POINTER(c.POINTER(c.c_void_p))).contents
    kinds = [c.c_uint32 if isinstance(a, int) else c.c_void_p for a in args]
    return c.WINFUNCTYPE(c.c_long, c.c_void_p, *kinds)(vtable[slot])(pointer, *args)


def com_get(pointer, slot, *args):
    out = c.c_void_p()
    status = com_call(pointer, slot, *args, c.byref(out))
    if status < 0 or not out.value:
        raise OSError(f"Windows component call failed ({status & 0xFFFFFFFF:#x}).")
    return out


def com_ask(pointer, slot, *args):
    """Call a COM method whose answer matters. A refusal is an error, never an empty answer."""
    status = com_call(pointer, slot, *args)
    if status < 0:
        raise OSError(f"Windows component call failed ({status & 0xFFFFFFFF:#x}).")


def com_id(text):
    return (c.c_ubyte * 16).from_buffer_copy(UUID(text).bytes_le)


def release(pointer):
    if pointer and pointer.value:
        com_call(pointer, 2)


def audio_pids():
    """PIDs playing or recording sound right now. None when Windows would not say."""
    ole = c.WinDLL("ole32")
    started = ole.CoInitializeEx(None, 0)
    if started < 0 and started & 0xFFFFFFFF != 0x80010106:  # Already initialised another way is fine.
        return None
    held = []

    def keep(pointer):
        held.append(pointer)
        return pointer

    try:
        devices = c.c_void_p()
        status = ole.CoCreateInstance(
            com_id("bcde0395-e52f-467c-8e3d-c4579291692e"),
            None,
            c.c_uint32(23),
            com_id("a95664d2-9614-4f35-a746-de8db63617e6"),
            c.byref(devices),
        )
        if status < 0:
            return None
        keep(devices)
        endpoints = keep(com_get(devices, 3, 2, 1))  # Every active speaker and microphone
        count = c.c_uint32()
        com_ask(endpoints, 3, c.byref(count))
        found = set()
        for index in range(count.value):
            device = keep(com_get(endpoints, 4, index))
            manager = keep(com_get(device, 3, com_id("77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f"), 23, None))
            sessions = keep(com_get(manager, 5))
            total = c.c_int()
            com_ask(sessions, 3, c.byref(total))
            for number in range(total.value):
                control = keep(com_get(sessions, 4, number))
                state, pid = c.c_int(), wt.DWORD()
                com_ask(control, 3, c.byref(state))
                if state.value != 1:
                    continue
                detail = keep(com_get(control, 0, com_id("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d")))
                com_ask(detail, 14, c.byref(pid))
                if pid.value:
                    found.add(pid.value)
        return found
    except OSError:
        return None
    finally:
        for pointer in reversed(held):
            release(pointer)
        if started >= 0:
            ole.CoUninitialize()


# ---------------------------------------------------------------- games and choices


@dataclass(frozen=True)
class Game:
    pid: int
    created: int
    name: str
    path: str


@dataclass(frozen=True)
class App:
    """One program file the user can pick. `key` is its full path in lower case, and that is what a Session takes.

    A program Windows does not identify has only its name as key. It is always locked.
    """

    key: str
    name: str
    category: str
    selected: bool
    locked: str
    pids: tuple[int, ...]
    path: str = ""


def windows_games():
    """Executables that Windows itself has matched as games for this user."""
    root, found = r"System\GameConfigStore\Children", set()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, root) as key:
            for index in range(reg.QueryInfoKey(key)[0]):
                try:
                    with reg.OpenKey(key, reg.EnumKey(key, index)) as child:
                        found.add(str(reg.QueryValueEx(child, "MatchedExeFullPath")[0]).lower())
                except OSError:
                    continue
    except OSError:
        pass
    return frozenset(found)


def is_game(path, known=frozenset()):
    if not path:
        return False
    name = path.rpartition("\\")[2]
    if classify(name, path).locked or name.lower() in _DEFAULTS or _NOT_GAMES.search(name):
        return False
    low = path.lower()
    return low in known or any(folder in low for folder in _GAME_FOLDERS)


def _game(proc, known):
    path = image(proc.pid, proc.created)
    return Game(proc.pid, proc.created, proc.name, path) if is_game(path, known) else None


def running_games(processes=None):
    """Detected games in this desktop session, largest first. Child processes are left out."""
    processes = processes or table()
    mine, known = processes[os.getpid()].session, windows_games()
    games = {}
    for p in processes.values():
        if p.session == mine and p.pid > 4 and (game := _game(p, known)):
            games[p.pid] = game
    for pid in list(games):
        for child in tree(pid, processes) - {pid}:
            games.pop(child, None)
    return sorted(games.values(), key=lambda g: -processes[g.pid].private)


def foreground_pid():
    """The process that owns the focused window, or None."""
    user, pid = c.windll.user32, wt.DWORD()
    user.GetForegroundWindow.restype = wt.HWND
    if window := user.GetForegroundWindow():
        user.GetWindowThreadProcessId(wt.HWND(window), c.byref(pid))
    return pid.value or None


def foreground_game():
    """The focused game, if there is one. Cheap enough to call every few seconds."""
    proc = table().get(foreground_pid())
    return _game(proc, windows_games()) if proc else None


def _game_folder(path):
    """The folder that belongs to the game, so its helpers and anti-cheat are never slowed."""
    low = path.lower()
    marker = "\\steamapps\\common\\"
    if marker in low:
        end = low.index(marker) + len(marker)
        return low[:end] + low[end:].partition("\\")[0] + "\\"
    folder = low.rpartition("\\")[0] + "\\"
    return "" if folder.count("\\") < 3 or folder.startswith(_WINDIR) else folder


def _is_kiln(path):
    """True for Kiln's own executable. Runs from source are only recognised by process tree."""
    return bool(getattr(sys, "frozen", False) and path and path.lower() == sys.executable.lower())


def _reason(proc, path, game, protected, session):
    """Why this process must be left alone, checked again for every process at every use."""
    if proc.pid in protected:
        return "The game or Kiln itself"
    if proc.session != session:
        return "Runs outside your desktop session"
    if _is_kiln(path):
        return "Kiln itself"
    folder = _game_folder(game.path) if game else ""
    if folder and path and path.lower().startswith(folder):
        return "Belongs to the game"
    return classify(proc.name, path).locked


def _protected(game, processes):
    pids = tree(os.getpid(), processes)
    own = processes.get(os.getpid())
    parent = processes.get(own.ppid) if own else None
    if parent and parent.name.lower() == own.name.lower():  # Launcher stub of the same program
        pids.add(parent.pid)
    if game and (root := processes.get(game.pid)) and root.created == game.created:
        pids |= tree(game.pid, processes)
    return pids


def available(game=None, processes=None, audio=audio_pids, find=image):
    """List background apps with safe defaults. Locked apps carry the reason they are left alone."""
    processes = processes or table()
    session = processes[os.getpid()].session
    playing = audio()
    protected = _protected(game, processes)
    groups, paths, driven = defaultdict(list), {}, set()
    for p in processes.values():
        if p.pid > 4 and p.session == session:
            paths[p.pid] = find(p.pid, p.created)
            groups[(paths[p.pid] or p.name).lower()].append(p)
            if _TOOLS.search(p.name):
                driven |= tree(p.pid, processes)
    result = []
    for key, members in groups.items():
        reasons = [_reason(p, paths[p.pid], game, protected, session) for p in members]
        free = [p for p, why in zip(members, reasons) if not why]
        locked = "" if free else reasons[0]
        example = free[0] if free else members[0]
        kind = classify(example.name, paths[example.pid])
        path = paths[example.pid] or ""
        # A browser that a script or a coding agent started is at work, also when nobody looks at it.
        selected = kind.selected and bool(free) and not _DRIVEN.search(path) and not any(p.pid in driven for p in members)
        if free and playing and any(p.pid in playing for p in members):
            locked, selected = "Playing or recording sound", False
        elif playing is None and kind.category == BROWSER:
            selected = False  # A call or music may be running in it.
        result.append(
            App(key, members[0].name, kind.category, selected, locked, tuple(p.pid for p in members), path)
        )
    return sorted(result, key=lambda a: (not a.selected, bool(a.locked), a.key))


# ---------------------------------------------------------------- power mode (off by default)


class PowerMode:
    """The Windows power mode for mains power, as chosen in Settings.

    The same documented calls as the "Best performance while plugged in" setting. `effective` is the
    mode Windows runs right now, which can differ from the chosen one. It is only used for advice and
    never written back.
    """

    def __init__(self, library=None, plugged=None):
        self.effective_getter = None
        try:
            self.lib = library or c.WinDLL("powrprof.dll", winmode=0x800)
            self.effective_getter = getattr(self.lib, "PowerGetEffectiveOverlayScheme", None)
            self.setter = self.lib.PowerSetUserConfiguredACPowerMode
            self.getter = self.lib.PowerGetUserConfiguredACPowerMode
        except (OSError, AttributeError):
            self.setter = self.getter = None
        self.plugged = plugged or on_mains
        self.real = library is None

    @property
    def supported(self):
        return bool(self.setter and self.getter)

    @property
    def fits(self):
        """Windows only follows the power mode in the Balanced plan."""
        import power_tuning
        import tuning

        return not self.real or power_tuning._active() == tuning.BALANCED

    @staticmethod
    def _ask(getter):
        raw = (c.c_ubyte * 16)()
        if getter(raw):
            raise OSError("Windows did not report the power mode.")
        return str(UUID(bytes_le=bytes(raw)))

    def read(self):
        return self._ask(self.getter)

    def effective(self):
        if not self.effective_getter:
            raise OSError("Windows does not report the power mode in force.")
        return self._ask(self.effective_getter)

    def write(self, value):
        guid = (c.c_uint32 * 4).from_buffer_copy(UUID(value).bytes_le)
        # x64 passes a 16-byte GUID argument by address, which is how ctypes passes this array.
        if status := self.setter(guid):
            raise OSError(f"Windows declined the power mode ({status}).")
        if self.read() != value:
            raise OSError("The power mode did not take effect.")


def holds_power():
    """True while a session owns the Windows power mode. Kiln's own setting then keeps off it."""
    return _power_held.is_set()


def throttling_off():
    """True when the policy that turns off power throttling is set, None when Windows will not say."""
    try:
        access = reg.KEY_READ | reg.KEY_WOW64_64KEY
        with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, THROTTLING[0], 0, access) as key:
            return reg.QueryValueEx(key, THROTTLING[1])[0] == 1
    except FileNotFoundError:
        return False
    except OSError:
        return None


def limits(mode=None):
    """What weakens efficiency mode right now, as sentences. Only reads.

    Microsoft files both the policy and EcoQoS under "power throttling" and says Best performance opts
    every app out of it. It does not say what happens to an app that was tagged EcoQoS on purpose, and
    Windows keeps reporting the tag either way. So Kiln warns instead of claiming the full effect.
    """
    if throttling_off():
        return [POLICY_NOTE]
    try:
        mode = mode or PowerMode()
        if mode.effective() == BEST_PERFORMANCE:
            return [MODE_NOTE]
    except (OSError, ValueError, AttributeError):
        pass
    return []


def on_mains():
    class Status(c.Structure):
        _fields_ = [(n, c.c_ubyte) for n in ("ac", "flag", "percent", "saver")] + [
            ("life", wt.DWORD),
            ("full", wt.DWORD),
        ]

    status = Status()
    return bool(_kernel.GetSystemPowerStatus(c.byref(status))) and status.ac == 1


# ---------------------------------------------------------------- CPU sets (experimental, off by default)

CpuSet = namedtuple("CpuSet", "id group logical core cache efficiency")


def cpu_layout():
    size = wt.ULONG()
    _kernel.GetSystemCpuSetInformation(None, 0, c.byref(size), None, 0)
    buf = c.create_string_buffer(size.value)
    if not size.value or not _kernel.GetSystemCpuSetInformation(buf, size, c.byref(size), None, 0):
        raise c.WinError(c.get_last_error())
    offset, rows = 0, []
    while offset < size.value:
        length, kind, ident, group, logical, core, cache, _, efficiency = struct.unpack_from(
            "<IIIHBBBBB", buf, offset
        )
        if kind == 0:
            rows.append(CpuSet(ident, group, logical, core, cache, efficiency))
        offset += length or size.value
    return rows


def game_cpu_sets(layout):
    """One thread per core without core 0. Raises when this CPU should not be tuned this way."""
    cores = defaultdict(list)
    for row in layout:
        cores[row.group, row.core].append(row)
    if len({r.group for r in layout}) != 1 or len({r.efficiency for r in layout}) != 1:
        raise ValueError("This CPU mixes core types. Windows already places games on them.")
    if len({r.cache for r in layout}) != 1:
        raise ValueError("This CPU has more than one cache group. Moving a game could slow it down.")
    if len(cores) < 8:
        raise ValueError(f"This CPU has {len(cores)} cores. The experiment needs at least 8.")
    rows = [min(cores[key], key=lambda r: r.logical) for key in sorted(cores)]
    return [r.id for r in rows[1:]]


def _get_sets(handle):
    count = wt.ULONG()
    _kernel.GetProcessDefaultCpuSets(handle, None, 0, c.byref(count))
    ids = (wt.ULONG * max(1, count.value))()
    if not _kernel.GetProcessDefaultCpuSets(handle, ids, len(ids), c.byref(count)):
        raise c.WinError(c.get_last_error())
    return list(ids[: count.value])


def _set_sets(handle, ids):
    data = (wt.ULONG * len(ids))(*ids) if ids else None
    if not _kernel.SetProcessDefaultCpuSets(handle, data, len(ids)):
        raise c.WinError(c.get_last_error())
    if sorted(_get_sets(handle)) != sorted(ids):
        raise OSError("Windows did not keep the CPU assignment.")


def _clear_sets(handle, ids, *, partial=False):
    """Take back exactly what Kiln assigned. Any other value is a later choice by the game.

    `partial` is only for the moment right after a refused call, when Windows may have kept a part.
    """
    current = set(_get_sets(handle))
    if current and (current <= set(ids) if partial else current == set(ids)):
        _set_sets(handle, [])


# ---------------------------------------------------------------- state file


def _valid_row(row):
    def state(value):
        return (
            isinstance(value, list)
            and len(value) == 3
            and value[0] in CLASSES
            and all(v is None or type(v) is int and 0 <= v <= 0xFFFFFFFF for v in value[1:])
            and (value[1] is None) == (value[2] is None)
        )

    def fits(row):  # Efficiency mode is either readable in all three or in none.
        return len({row[k][1] is None for k in ("before", "after", "observed")}) == 1

    return (
        isinstance(row, dict)
        and type(row.get("pid")) is int
        and row["pid"] > 4
        and type(row.get("created")) is int
        and type(row.get("since")) is int
        and isinstance(row.get("name"), str)
        and all(state(row.get(k)) for k in ("before", "after", "observed"))
        and isinstance(row.get("todo"), list)
        and all(part in PARTS for part in row["todo"])
        and row.get("trying", "") in ("", *PARTS)
        and fits(row)
        and not (row.get("trying") == THROTTLE and row["before"][1] is None)
        and not (row.get("trying") and row["trying"] in row["todo"])
        and type(row.get("until")) is int
        and type(row.get("inferred")) is bool
    )


def load_state(path=STATE):
    data = json.loads(path.read_text("utf-8"))
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("Unknown session file.")
    owner, sets, power = data.get("owner"), data.get("cpu_sets"), data.get("power")
    if not isinstance(data.get("game", ""), str | None):
        raise ValueError("Unknown game.")
    if not (isinstance(owner, list) and len(owner) == 2 and all(type(v) is int for v in owner)):
        raise ValueError("Unknown session owner.")
    if not isinstance(data.get("rows"), list) or not all(map(_valid_row, data["rows"])):
        raise ValueError("Damaged session records.")
    for change in (sets, power):
        if change is not None and (not isinstance(change, dict) or type(change.get("trying", False)) is not bool):
            raise ValueError("Damaged session change.")
    if sets is not None and not (
        isinstance(sets, dict)
        and type(sets.get("pid")) is int
        and type(sets.get("created")) is int
        and isinstance(sets.get("ids"), list)
        and all(type(v) is int for v in sets["ids"])
    ):
        raise ValueError("Damaged CPU records.")
    if power is not None:
        if not isinstance(power, dict):
            raise ValueError("Damaged power records.")
        UUID(power["before"]), UUID(power["after"])
    return data


# ---------------------------------------------------------------- applying and restoring


THROTTLE, PRIORITY = PARTS = "throttle", "priority"


@dataclass
class Row:
    """One slowed process. On disk `todo` holds only changes that were really made.

    `trying` names the one change Kiln had started when the file was last written. If Kiln dies there,
    nobody can tell whose value the process has, so the next launch reports it and leaves it alone.
    """

    pid: int
    created: int
    name: str
    before: list  # What to put back
    after: list
    since: int
    inferred: bool = False  # The original was inherited from a process Kiln had already slowed.
    observed: list = None  # What was really read. Differs from `before` only when that is inferred.
    todo: list = None  # Parts Kiln may have changed and has not put back yet
    until: int = 0  # When the priority was put back. Later children inherited nothing.
    trying: str = ""

    def __post_init__(self):
        self.observed = list(self.before) if self.observed is None else self.observed
        # Earlier builds asked for both halves always, even for one Windows never showed.
        possible = self.parts()
        self.todo = possible if self.todo is None else [p for p in self.todo if p in possible]

    def parts(self):
        """The halves that differ between what Kiln sets and what it puts back."""
        same = self.after[1] is None or self.before[1] is None or self.after[1:] == self.before[1:]
        return [p for p, off in ((THROTTLE, same), (PRIORITY, self.after[0] == self.before[0])) if not off]

    @property
    def ident(self):
        return self.pid, self.created


def _apply(row, note=lambda: None):
    """Change one process only if it still holds the values that were read.

    `note` writes the records to disk. It runs right before each change, with that change in `trying`.
    """
    with _open(row.pid, row.created, QUERY | SET) as handle:
        current = _read(handle)
        row.todo = [PRIORITY] if row.inferred and current[0] == row.observed[0] else []
        if current != row.observed:
            raise ValueError("Changed by the app during review")

        def change(part, write, *values):
            row.trying = part
            try:
                note()
            except OSError:
                row.trying = ""
                raise
            try:
                write(handle, *values)
            except OSError:
                # Windows may have kept a part of it. The caller looks at once and takes that back.
                row.trying = ""
                row.todo.append(part)
                raise
            row.trying = ""
            row.todo.append(part)

        if row.after[1:] != row.observed[1:]:
            change(THROTTLE, _write_throttle, *row.after[1:])
        if row.after[0] != row.observed[0]:
            change(PRIORITY, _write_priority, row.after[0])
        if _read(handle) != row.after:
            raise OSError("Windows did not keep the change")


def _undo_throttle(handle, row):
    """Only Kiln's own bit goes back. Other power flags the app set meanwhile stay."""
    now = _read(handle)[1:]
    if now[0] is None:
        raise OSError("Windows did not show the current efficiency mode")
    mine, wanted, found = ([v & SPEED for v in x] for x in (row.after[1:], row.before[1:], now))
    if found == wanted:
        return False
    if found != mine:
        return True
    _write_throttle(handle, *(v & ~SPEED | w for v, w in zip(now, wanted)))
    after = _read(handle)[1:]
    if after[0] is None or [v & SPEED for v in after] != wanted:
        raise OSError("Windows did not restore the efficiency mode")
    return False


def _undo_priority(handle, row):
    now = _read(handle)[0]
    if now is None:
        raise OSError("Windows did not show the current priority")
    if now == row.before[0]:
        return False
    if now != row.after[0]:
        return True
    _write_priority(handle, row.before[0])
    if _read(handle)[0] != row.before[0]:
        raise OSError("Windows did not restore the priority")
    return False


def _undo(handle, row):
    """Put each part back by itself. Values the app has since changed stay as they are.

    A part leaves `todo` only once its state is known, so a value Windows would not show is tried
    again later instead of being mistaken for one the app changed.
    """
    kept, errors = False, []
    for part, work in ((THROTTLE, _undo_throttle), (PRIORITY, _undo_priority)):
        if part not in row.todo:
            continue
        try:
            kept |= work(handle, row)
        except OSError as exc:
            errors.append(str(exc.strerror or exc))
            continue
        row.todo.remove(part)
        if part == PRIORITY:
            row.until = _now()
    if errors:
        raise OSError(". ".join(errors))
    return "kept" if kept else "restored"


def _unclear(row):
    """True when Kiln died during a change and the process now has the value Kiln wanted."""
    part, row.trying = row.trying, ""
    try:
        with _open(row.pid, row.created) as handle:
            now = _read(handle)
    except (OSError, Gone):
        return False
    if part == PRIORITY:
        return now[0] == row.after[0] != row.before[0]
    return now[1] is not None and [v & SPEED for v in now[1:]] == [v & SPEED for v in row.after[1:]]


def _restore(row):
    """Returns restored, kept (the app changed it itself), gone or "" when nothing was changed."""
    if not row.todo:
        return ""
    try:
        with _open(row.pid, row.created, QUERY | SET) as handle:
            return _undo(handle, row)
    except Gone:
        return "gone"


def _inherited(row):
    """What a child of a slowed process would have had. Windows passes on idle and below normal."""
    return row.before[0] if row.before[0] in (IDLE, BELOW) else NORMAL


def _proven(row, processes, pins):
    """True when a PID in `processes` surely means this row's process, not one that reused its number."""
    found = processes.get(row.pid)
    return row.ident in pins or bool(found and found.created == row.created)


def _started_by(row, proc, processes, pins):
    """True when `proc` surely started while this row's process ran at the priority Kiln gave it."""
    return (
        row.pid == proc.ppid
        and row.created <= proc.created
        and row.since <= proc.created
        and (not row.until or proc.created <= row.until)
        and _proven(row, processes, pins)
    )


LOWERED = "It may still run at low priority, because an app Kiln slowed started it. Restart it if it feels slow"


def _guarded(proc, session, path):
    """Programs Kiln never opens, not even to look at a low priority they inherited."""
    if proc.pid <= 4 or proc.session != session or path is None:
        return True
    return classify(proc.name, path).category in (ANTICHEAT, SECURITY, WINDOWS, DRIVER)


def _lowered_children(rows, processes, session, skip=(), pins=(), game=""):
    """(rows ready to restore, names left alone) for new processes that inherited a low priority.

    Without this, a game started by a slowed launcher would itself run at idle priority. Only a
    verified game is repaired. Windows does not tell an inherited priority from one the program chose,
    so everything else keeps its value and is named instead.
    """
    # A prepared priority change is not proof that a child inherited anything.
    # Undo moves a completed priority from todo to its ending timestamp.
    parents = [
        r for r in rows
        if (PRIORITY in r.todo or r.until) and r.after[0] != r.before[0] and r.after[0] != _inherited(r)
    ]
    by_pid = defaultdict(list)
    for row in parents:
        by_pid[row.pid].append(row)
    found, left, known = [], [], {r.ident for r in rows} | set(skip)
    folder, games = _game_folder(game) if game else "", None
    for p in sorted(processes.values(), key=lambda p: p.created):
        if p.ppid not in by_pid or (p.pid, p.created) in known:
            continue
        parent = next((r for r in by_pid[p.ppid] if _started_by(r, p, processes, pins)), None)
        path = image(p.pid, p.created) if parent else None
        if not parent or _guarded(p, session, path):
            continue
        try:
            with _open(p.pid, p.created) as handle:
                low = _read(handle)[0]
        except (OSError, Gone):
            continue
        if low != parent.after[0]:
            continue
        games = windows_games() if games is None else games
        mine = folder and path.lower().startswith(folder) and not classify(p.name, path).locked
        if not (mine or is_game(path, games)):
            left.append(p.name)
            continue
        before, after = [_inherited(parent), None, None], [low, None, None]
        row = Row(p.pid, p.created, p.name, before, after, p.created, True, list(after), [PRIORITY])
        found.append(row)
        by_pid[p.pid].append(row)  # Its own children may have inherited the value as well.
    return found, left


@dataclass(frozen=True)
class Recovery:
    restored: int = 0
    kept: int = 0
    gone: int = 0
    failed: tuple[str, ...] = ()
    message: str = ""
    unsure: tuple[str, ...] = ()  # May still be slowed. Kiln cannot tell, so it left them alone.


def _restore_all(rows, sets, power, mode=None, skip=(), pins=(), journal=lambda rows: None, game=""):
    """Put back everything recorded.

    Returns (counts, failures, rows, sets and power still to do, names nobody can be sure about).
    """
    counts, failed, left, unsure = {"restored": 0, "kept": 0, "gone": 0}, [], [], []
    for row in rows:
        if row.trying and _unclear(row):
            unsure.append(row.name)
        try:
            if done := _restore(row):
                counts[done] += 1
        except OSError as exc:
            failed.append(f"{row.name}: {exc.strerror or exc}")
            left.append(row)
    try:
        now = table()  # A fresh list, so nothing started since is missed.
        children, low = _lowered_children(rows, now, now[os.getpid()].session, skip, pins, game)
        unsure += low
        if children:
            journal([*left, *children])
        for row in children:
            try:
                _restore(row)
            except OSError as exc:
                failed.append(f"{row.name}: {exc.strerror or exc}")
                left.append(row)
    except OSError as exc:
        failed.append(str(exc))
    if sets:
        try:
            if sets.get("trying"):  # Kiln died during the call. The value may be the game's own.
                with _open(sets["pid"], sets["created"]) as handle:
                    if set(_get_sets(handle)) & set(sets["ids"]):
                        unsure.append(sets.get("name") or "The game")
            else:
                with _open(sets["pid"], sets["created"], QUERY | SET_LIMITED) as handle:
                    _clear_sets(handle, sets["ids"])
            sets = None
        except Gone:
            sets = None
        except OSError as exc:
            failed.append(f"Game CPU assignment: {exc.strerror or exc}")
    if power:
        mode = mode or PowerMode()
        try:
            if not mode.supported:
                raise OSError("Windows no longer offers this power mode control.")
            if not mode.plugged():
                # Windows stores one mode per power source. Writing now would change the battery one.
                raise OSError("The power mode is restored once the PC is plugged in again.")
            _swap_power(mode, power, unsure)
            power = None
        except OSError as exc:
            failed.append(str(exc))
    return counts, failed, left, sets, power, tuple(dict.fromkeys(unsure))


@serialized
def _swap_power(mode, power, unsure):
    """Put the chosen power mode back, unless it was changed since. Shares Kiln's one writer lock."""
    if mode.read() == power["after"]:
        if power.get("trying"):
            unsure.append(POWER_NAME)
        else:
            mode.write(power["before"])


def _dump(path, owner, rows, sets, power, game="", *, durable=True):
    """Write the records. A process does not outlive a power cut, so notes about one need no disk flush."""
    data = dict(format=FORMAT, owner=owner, rows=[asdict(r) for r in rows], cpu_sets=sets, power=power, game=game)
    raw = json.dumps(data).encode()
    if durable:
        return atomic(path, raw)
    draft = path.with_name(path.name + ".draft")
    draft.write_bytes(raw)
    for wait in (0.01, 0.05, 0.2, None):  # A virus scanner may hold the file for a moment.
        try:
            return os.replace(draft, path)
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def _alive(pid, created):
    try:
        with _open(pid, created):
            return True
    except Gone:
        return False
    except OSError:
        return True


def recover(path=STATE, mode=None):
    """Repair what an interrupted session left behind. Call once at launch, before any session."""
    with _gate:
        return _recover(Path(path), mode)


def _recover(path, mode):
    if path in _active:
        raise RuntimeError("A game session is already running.")
    if not path.exists():
        return Recovery()
    try:
        data = load_state(path)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        aside = path.with_suffix(f".unreadable-{int(time.time())}.json")
        os.replace(path, aside)
        return Recovery(
            failed=(str(exc),),
            message=f"The last game session file could not be read. It was kept as {aside.name}. "
            "Restarting the apps that still feel slow resets them.",
        )
    owner = data["owner"]
    if owner != [os.getpid(), table()[os.getpid()].created] and _alive(*owner):
        raise RuntimeError("Another Kiln window is running a game session.")
    # Older writers persisted proposed edits as completed. Matching the current
    # value cannot distinguish their work from a choice made by the app itself.
    changes = [*data["rows"], data.get("cpu_sets"), data.get("power")]
    if any(change and "trying" not in change for change in changes):
        names = _still_open(data)
        warn(names, path)  # First, so a crash here cannot lose the warning
        aside = path.with_suffix(f".unconfirmed-{time.time_ns()}.json")
        os.rename(path, aside)
        return Recovery(
            unsure=names,
            message=f"Kiln cannot tell which changes the previous version made. It left them alone and saved {aside.name}.",
        )
    rows = [Row(**{k: r[k] for k in Row.__dataclass_fields__ if k in r}) for r in data["rows"]]
    game = data.get("game") or ""
    counts, failed, left, sets, power, unsure = _restore_all(
        rows,
        data.get("cpu_sets"),
        data.get("power"),
        mode=mode,
        journal=lambda todo: _dump(path, owner, todo, data.get("cpu_sets"), data.get("power"), game),
        game=game,
    )
    warn(unsure, path)
    if left or sets or power:
        _dump(path, owner, left, sets, power, game)
    else:
        _forget(path, owner)
    return Recovery(**counts, failed=tuple(failed), unsure=unsure)


POWER_NAME = "The Windows power mode"


def _notice_file(path):
    return Path(path or STATE).with_name("boost-notice.json")


def notice(path=None):
    """Names that may still be slowed and that nobody has confirmed reading about. Kept until dismiss().

    POWER_NAME comes last. It has its own field in the file, so no number of apps can push it out.
    """
    try:
        data = json.loads(_notice_file(path).read_text("utf-8"))
        names, power = data["names"], data.get("power") is True
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return []
    names = [n for n in names if isinstance(n, str)] if isinstance(names, list) else []
    power |= POWER_NAME in names  # Where earlier versions kept it
    return [*(n for n in names if n != POWER_NAME), *([POWER_NAME] if power else [])]


def warn(names, path=None):
    """Remember these for the next starts as well, until the person has seen them."""
    if names:
        everything = list(dict.fromkeys([*notice(path), *names]))
        data = dict(names=[n for n in everything if n != POWER_NAME], power=POWER_NAME in everything)
        atomic(_notice_file(path), json.dumps(data).encode())


def dismiss(path=None):
    _notice_file(path).unlink(missing_ok=True)


def _still_open(data):
    """What an older record names and that is still there. A program that closed since is fine again."""
    names = [r["name"] for r in data["rows"] if _alive(r["pid"], r["created"])]
    if (sets := data.get("cpu_sets")) and _alive(sets["pid"], sets["created"]):
        names.append(sets.get("name") or Path(data.get("game") or "").name or next(
            (p.name for p in table().values() if p.pid == sets["pid"]), "Your game"))  # fmt: skip
    if data.get("power"):
        names.append(POWER_NAME)
    return tuple(dict.fromkeys(names))


def _forget(path, owner):
    """Empty the records first, so a file Windows will not delete cannot undo anything later."""
    _dump(path, owner, [], None, None, durable=False)
    path.unlink(missing_ok=True)


# ---------------------------------------------------------------- the session


@dataclass(frozen=True)
class Usage:
    """CPU as a share of the whole PC. `before` is None when an app started mid-session."""

    app: str
    processes: int
    before: float | None
    during: float | None
    path: str = ""


@dataclass(frozen=True)
class Report:
    game: str
    state: str  # starting, running, restoring or finished
    reason: str = ""  # game closed, stopped, Kiln closed or an error
    seconds: float = 0.0
    usage: tuple[Usage, ...] = ()
    before: float | None = None
    during: float | None = None
    slowed: int = 0
    restored: int = 0
    kept: int = 0
    gone: int = 0
    repaired: int = 0
    spared: tuple[str, ...] = ()  # App and reason, for anything the session left alone
    failed: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    kiln: float | None = None  # Kiln's own session cost as a share of the whole PC


@dataclass
class _Total:
    before: float | None = None
    ticks: int = 0
    seen: set = field(default_factory=set)


class Session:
    """Slow `apps` (keys from available()) until the game closes, stop() is called or Kiln exits.

    start() returns at once. All work happens on one background thread. report() is safe from any
    thread. `power_mode` and `cpu_sets` are optional extras and stay off unless the user asks.
    """

    def __init__(
        self,
        game,
        apps,
        *,
        path=STATE,
        poll=2.0,
        sample=3.0,
        power_mode=False,
        cpu_sets=False,
        audio=audio_pids,
        on_change=None,
        mode=None,
        layout=cpu_layout,
    ):
        self.game, self.apps = game, frozenset(k.lower() for k in apps)
        # Only programs with one of these names are looked at. Then the whole path decides.
        self._files = frozenset(k.rpartition("\\")[2] for k in self.apps)
        self._names = {}  # The name to show for each path
        self.path, self.poll, self.sample = Path(path), poll, sample
        self.want_power, self.want_sets = power_mode, cpu_sets
        self.audio, self.on_change, self.layout = audio, on_change, layout
        self.mode = mode
        self.rows, self.sets, self.power = {}, None, None
        self._halt = threading.Event()
        self._why = "stopped"
        self._lock = threading.Lock()
        self._report = Report(game.name, "starting")
        self._thread = threading.Thread(target=self._run, name="Kiln game session", daemon=True)
        self._totals = defaultdict(_Total)
        self._cpu, self._paths, self._seen, self._spared = {}, {}, set(), {}
        self._pins = {}  # Read-only handles to slowed apps, so their PIDs cannot be reused meanwhile
        self._unheard = 0  # Checks in a row that Windows would not say who plays sound
        self._repaired = 0
        self._failed, self._notes = [], []
        self._family = {(game.pid, game.created)}

    # Public ------------------------------------------------------------------------

    def start(self):
        if not _alive(self.game.pid, self.game.created):
            raise ValueError("The game has already closed.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _gate:
            recover(self.path, self.mode)
            if self.path.exists():
                raise RuntimeError("Finish restoring the previous game session first.")
            self._claim()
        atexit.register(self._exit)
        self._thread.start()
        return self

    def stop(self, reason="stopped", timeout=20):
        """Restore everything and return the report. Only state "finished" means that it is done.

        Waits for the session thread, so call it from a worker and not from a window.
        """
        if not self._halt.is_set():
            self._why = reason
            self._halt.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout)
        return self.report()

    def report(self):
        with self._lock:
            return self._report

    # Worker ------------------------------------------------------------------------

    def _exit(self):
        self.stop("Kiln closed")

    def _claim(self):
        own = table()[os.getpid()]
        self.owner = [own.pid, own.created]
        draft = self.path.with_suffix(f".{own.pid}.tmp")
        try:
            _dump(draft, self.owner, [], None, None)
            os.rename(draft, self.path)  # Fails if another window claimed it first.
        except FileExistsError:
            raise RuntimeError("Another Kiln window is running a game session.") from None
        finally:
            draft.unlink(missing_ok=True)
        _active.add(self.path)

    def _save(self, *more, durable=True):
        rows = [*self.rows.values(), *more]
        _dump(self.path, self.owner, rows, self.sets, self.power, self.game.path, durable=durable)

    def _note_attempt(self):
        self._save(durable=False)

    def _publish(self, state, **extra):
        usage, before, ticks = [], None, 0
        elapsed = max(0.0, time.monotonic() - self._applied) if self._applied else 0.0
        span = elapsed * CPUS * 1e7
        for key, total in sorted(self._totals.items()):
            if not total.seen:
                continue
            during = 100 * total.ticks / span if span else None
            usage.append(Usage(self._names.get(key, key), len(total.seen), total.before, during, key))
            if total.before is not None:
                before = (before or 0.0) + total.before
            ticks += total.ticks
        lifetime = max(0.001, time.monotonic() - self._began) * CPUS
        report = Report(
            game=self.game.name,
            state=state,
            seconds=elapsed,
            usage=tuple(usage),
            before=before,
            during=100 * ticks / span if span and usage else None,
            slowed=sum(len(t.seen) for t in self._totals.values()),
            repaired=self._repaired,
            spared=tuple(f"{self._names.get(k, k)}: {v}" for k, v in sorted(self._spared.items())),
            failed=tuple(self._failed),
            notes=tuple(self._notes),
            kiln=100 * (time.thread_time() - self._thread_start) / lifetime,
        )
        with self._lock:
            self._report = replace(report, **extra)
        if self.on_change:
            try:
                self.on_change(self._report)
            except Exception:
                self.on_change = None  # A broken listener must never stop the restore.

    def _run(self):
        self._began, self._thread_start, self._applied = time.monotonic(), time.thread_time(), None
        try:
            self._work()
        except Exception as exc:  # Restoring matters more than the cause.
            self._why = f"error: {exc}"
            self._failed.append(str(exc))
        finally:
            try:
                self._finish()
            finally:
                _active.discard(self.path)
                atexit.unregister(self._exit)

    def _work(self):
        first = table()
        self._playing(first)  # Learn who belongs to the game before anything can exit.
        started = time.monotonic()
        if self._halt.wait(self.sample):
            return
        now = table()
        self._session = now[os.getpid()].session
        if not self._playing(now):
            self._why = "game closed"
            return
        self._baseline(first, now, max(0.001, time.monotonic() - started))
        self._slow(now)
        self._extras(now)
        for text in limits(self.mode):
            self._note(text)
        self._applied = time.monotonic()
        self._publish("running")
        while not self._halt.wait(self.poll):
            now = table()
            self._count(now)
            if not self._playing(now):
                self._why = "game closed"
                return
            self._slow(now)
            self._prune(now)
            self._publish("running")

    def _baseline(self, first, now, elapsed):
        for p in now.values():
            old = first.get(p.pid)
            if p.session == self._session and old and old.created == p.created and (key := self._chosen(p)):
                total = self._totals[key]
                share = 100 * (p.cpu - old.cpu) / (elapsed * CPUS * 1e7)
                total.before = (total.before or 0.0) + share

    def _playing(self, now):
        """The session lasts while the game, or something it started from its own folder, is running."""
        folder = _game_folder(self.game.path)
        for p in sorted(now.values(), key=lambda p: p.created):
            if (p.pid, p.created) in self._family:
                continue
            if not any(pid == p.ppid and created <= p.created for pid, created in self._family):
                continue
            holder = now.get(
                p.ppid
            )  # A launcher may have exited. Its number may be someone else's by now.
            if (
                holder
                and (holder.pid, holder.created) not in self._family
                and holder.created <= p.created
            ):
                continue
            low = (self._path(p) or "").lower()
            if folder and low.startswith(folder) and is_game(low, {low}):
                self._family.add((p.pid, p.created))
        return any((p.pid, p.created) in self._family for p in now.values())

    def _path(self, proc):
        key = proc.pid, proc.created
        if key not in self._paths:
            self._paths[key] = image(*key)
        return self._paths[key]

    def _key(self, proc):
        """The full path in lower case, or "" when Windows does not say. Also works for a Row."""
        return (self._path(proc) or "").lower()

    def _chosen(self, proc):
        """The key of a program the user picked, or "". The same name in another folder is another program."""
        if proc.name.lower() not in self._files or (key := self._key(proc)) not in self.apps:
            return ""
        self._names.setdefault(key, proc.name)
        return key

    def _hear(self, now):
        """Spare apps that play or record. False when Windows would not say, so nothing new is slowed."""
        playing = self.audio()
        if playing is None:
            self._unheard += 1
            self._note("Windows did not say which apps use sound, so Kiln held back for a while.")
            if self._unheard >= 3:  # One missed answer is common when a headset is plugged in.
                for key in {self._key(r) for r in self.rows.values()} - {""}:
                    self._spare(key, "Kiln could not check whether it uses sound")
            return False
        self._unheard = 0
        names = now if playing <= now.keys() else {**now, **table()}
        for key in {self._chosen(names[pid]) for pid in playing if pid in names} - {""}:
            self._spare(key, "Playing or recording sound")
        return True

    def _slow(self, now):
        """Slow chosen processes that are new. Each one is judged and recorded before it changes."""
        heard = self._hear(now)
        protected = _protected(self.game, now)
        for pid, created in self._family:
            if pid in now and now[pid].created == created:
                protected |= tree(pid, now)
        fresh, judged = [], set(self._seen)
        for p in sorted(now.values(), key=lambda p: p.created):
            ident = p.pid, p.created
            if p.pid <= 4 or ident in self._seen:
                continue
            key = self._chosen(p)
            if key and not heard:
                continue
            self._seen.add(ident)
            if not key and p.name.lower() in self._files and p.session == self._session and not self._path(p):
                self._skip(p, "Windows did not identify this program")
            if not key or key in self._spared:
                continue
            why = _reason(p, self._path(p), self.game, protected, self._session)
            if why:
                self._skip(p, why)
                continue
            try:
                with _open(p.pid, p.created, QUERY | SET) as handle:
                    before = _read(handle)
            except Gone:
                continue
            except OSError:
                self._skip(p, "Windows denied access. It may run as administrator")
                continue
            if before[0] is None:
                self._skip(p, "Windows did not show its priority")
                continue
            if before[0] not in CLASSES:
                self._skip(p, "Runs at realtime priority")
                continue
            row = Row(p.pid, p.created, p.name, before, list(before), _now())
            parent = next(
                (r for r in self.rows.values() if _started_by(r, p, now, self._pins)),
                None,
            )
            if parent and before[0] == parent.after[0] != parent.before[0]:
                row.before = [_inherited(parent), *before[1:]]
                row.inferred = True
            row.after[0] = IDLE
            if before[1] is not None:
                row.after[1:] = [before[1] | SPEED, before[2] | SPEED]
            if row.after == row.before:
                continue  # Already in efficiency mode by its own choice.
            # Nothing is changed yet, so nothing may be put back. An inherited priority is owed already.
            row.todo = [PRIORITY] if row.inferred else []
            fresh.append(row)
        # A chosen app may already have started something that must run at full speed.
        judged |= {(r.pid, r.created) for r in fresh}
        self._free_children(list(self.rows.values()), now, judged)
        if not fresh:
            return
        self._save(*fresh)  # Originals reach the disk before any process changes.
        self.rows.update({row.ident: row for row in fresh})
        for row in fresh:
            if pin := _pin(*row.ident):
                self._pins[row.ident] = pin
            try:
                _apply(row, self._note_attempt)
            except Gone:
                self._drop(row.ident)
                continue
            except (OSError, ValueError) as exc:
                self._failed.append(f"{row.name}: {getattr(exc, 'strerror', None) or exc}")
                try:
                    _restore(row)
                    self._drop(row.ident)
                except OSError:
                    pass  # Keep the record. The end of the session tries again.
                continue
            total = self._totals[self._key(row)]
            total.seen.add((row.pid, row.created))
            if row.pid in now:
                self._cpu[row.pid, row.created] = now[row.pid].cpu
        self._save(durable=False)  # Every change that was made is now on record as made.

    def _drop(self, ident):
        self.rows.pop(ident, None)
        if pin := self._pins.pop(ident, None):
            _kernel.CloseHandle(pin)

    def _note(self, text):
        self._notes = list(dict.fromkeys([*self._notes, text]))[:40]

    def _skip(self, proc, why):
        self._note(f"{proc.name}: {why}")

    def _free_children(self, rows, now, skip):
        """Give new programs the priority they would have had if Kiln had not slowed their parent."""
        found, left = _lowered_children(rows, now, self._session, skip, self._pins, self.game.path)
        for name in left:
            self._note(f"{name}: {LOWERED}")
        if not found:
            return
        self._save(*found)  # On disk first, so a crash halfway can be finished later.
        for row in found:
            try:
                self._repaired += _restore(row) == "restored"
            except OSError as exc:
                self._failed.append(f"{row.name}: {exc.strerror or exc}")
                self.rows[row.ident] = row
        self._save()

    def _spare(self, key, why):
        """Put one app back to normal for the rest of the session."""
        if key in self._spared:
            return
        self._spared[key] = why
        rows = [r for r in self.rows.values() if self._key(r) == key]
        for row in rows:
            try:
                _restore(row)
            except OSError as exc:
                self._failed.append(f"{row.name}: {exc.strerror or exc}")
        self._free_children(rows, table(), self._seen)
        for row in rows:
            if not row.todo:
                self._drop(row.ident)
        self._save()

    def _extras(self, now):
        if self.want_sets:
            try:
                if any(classify(p.name).category == ANTICHEAT for p in now.values()):
                    raise ValueError("An anti-cheat is running, so Kiln leaves the game's cores alone.")
                ids = game_cpu_sets(self.layout())
                with _open(self.game.pid, self.game.created, QUERY | SET_LIMITED) as handle:
                    if _get_sets(handle):
                        raise ValueError("The game already has a CPU assignment.")
                    game = self.game
                    self.sets = dict(pid=game.pid, created=game.created, ids=ids, name=game.name, trying=True)
                    self._save()
                    try:
                        _set_sets(handle, ids)
                    except OSError:
                        # Only take back what Windows really accepted. If that is unknown, the record
                        # stays and the end of the session looks again.
                        self.sets["trying"] = False
                        self._save()
                        _clear_sets(handle, ids, partial=True)
                        self.sets = None
                        self._save()
                        raise
                    self.sets.update(ids=sorted(_get_sets(handle)), trying=False)
                    self._save()
                self._notes.append(
                    f"Experimental: the game runs on {len(ids)} CPU threads, one per core and none on the first core."
                )
            except (OSError, ValueError, Gone) as exc:
                # One attempt only. A refused handle usually means anti-cheat, and that is respected.
                self._notes.append(f"CPU assignment skipped. {getattr(exc, 'strerror', None) or exc}")
        if self.want_power:
            try:
                self._best_performance()
                self._notes.append("Best performance power mode is on until the game closes.")
            except OSError as exc:
                self._notes.append(f"Power mode left alone. {exc}")

    @serialized
    def _best_performance(self):
        """Holds Kiln's one writer lock, so a change on the Tweaks page cannot land in between."""
        mode = self.mode = self.mode or PowerMode()
        if not mode.supported:
            raise OSError("This Windows version does not offer it.")
        if not mode.plugged():
            raise OSError("The PC is on battery.")
        if not mode.fits:
            raise OSError("It only works with the Balanced power plan.")
        before = mode.read()
        if before == BEST_PERFORMANCE:
            raise OSError("It is already on.")
        self.power = dict(before=before, after=BEST_PERFORMANCE, trying=True)
        self._save()
        _power_held.set()
        try:
            mode.write(BEST_PERFORMANCE)
        except OSError:
            if mode.read() == BEST_PERFORMANCE:
                mode.write(before)
            self.power = None
            _power_held.clear()
            self._save()
            raise
        self.power["trying"] = False
        self._save()

    def _count(self, now):
        for ident, old in list(self._cpu.items()):
            p = now.get(ident[0])
            if p and p.created == ident[1]:
                self._totals[self._key(p)].ticks += p.cpu - old
                self._cpu[ident] = p.cpu
            else:
                self._cpu.pop(ident)

    def _prune(self, now):
        """Drop records of exited processes. Their children were already checked this round."""
        live = {(p.pid, p.created) for p in now.values()}
        if closed := [i for i in self.rows if i not in live]:
            for ident in closed:
                self._drop(ident)
            self._save()
        self._seen &= live
        self._paths = {k: v for k, v in self._paths.items() if k in live}

    def _finish(self):
        """Always ends in state "finished", also when a file or a restore causes trouble."""
        self._halt.set()
        counts, left = {}, list(self.rows.values())
        try:
            self._count(table())
        except OSError:
            pass
        try:
            if self._applied is not None:
                self._publish("restoring")
            counts, failed, left, self.sets, self.power, unsure = _restore_all(
                left,
                self.sets,
                self.power,
                self.mode,
                self._seen,
                self._pins,
                lambda rows: _dump(self.path, self.owner, rows, self.sets, self.power, self.game.path),
                self.game.path,
            )
            self._failed += failed
            for name in unsure:
                self._note(f"{name}: {LOWERED}")
        except Exception as exc:  # The records stay, so the next launch tries again.
            self._failed.append(f"Not everything was put back: {exc}")
        for ident in list(self._pins):
            self._drop(ident)
        self.rows = {(r.pid, r.created): r for r in left}
        if not self.power:
            _power_held.clear()
        try:
            if left or self.sets or self.power:
                self._save()  # The next launch tries these again.
            else:
                _forget(self.path, self.owner)
        except OSError as exc:
            self._failed.append(f"Kiln could not clean up its session file: {exc.strerror or exc}")
        self._publish("finished", reason=self._why, **counts)
