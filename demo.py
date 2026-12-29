"""A pretend PC for the smoke test, the docs pictures and UI tests.

The real engine, checks and pages run against values held in memory. Every reader and writer that
would reach Windows is replaced, and anything left over raises instead of writing. All names, apps
and numbers are made up.
"""

import hashlib
import json
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil

import bench
import boost
import catalog
import debloat
import desktop
import driver_api
import elevation
import engine
import hwcheck
import machine
import maintenance
import monitor
import netlab
import oem
import power_tuning
import senders
import tuning
import vendor

GIB, MIB = 2**30, 2**20
BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
PLANS = {BALANCED: "Balanced", "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": "High performance", "a1841308-3541-4fab-bc81-f71556f20b4a": "Power saver"}  # fmt: skip
CARD = "NVIDIA GeForce RTX 4070"
SERVICES = {  # name: (display name, start, delayed)
    "DiagTrack": ("Connected User Experiences and Telemetry", 2, 0),
    "MapsBroker": ("Downloaded Maps Manager", 2, 1),
    "RetailDemo": ("Retail Demo Service", 4, 0),
    "SysMain": ("SysMain", 2, 0),
    "XblAuthManager": ("Xbox Live Auth Manager", 3, 0),
    "XblGameSave": ("Xbox Live Game Save", 3, 0),
    "XboxNetApiSvc": ("Xbox Live Networking Service", 3, 0),
    "XboxGipSvc": ("Xbox Accessory Management Service", 4, 0),
    "DSAService": ("Intel Driver & Support Assistant", 2, 1),
    "DSAUpdateService": ("Intel Driver & Support Assistant Updater", 2, 1),
    "igccservice": ("Intel Graphics Command Center Service", 2, 0),
    "HPAppHelperCap": ("HP App Helper HSA Service", 2, 0),
    "HPDiagsCap": ("HP Diagnostics HSA Service", 2, 0),
    "HPSysInfoCap": ("HP System Info HSA Service", 4, 0),
    "HPTechPulseCore": ("HP TechPulse Core", 2, 1),
    "RstMwService": ("Intel(R) Rapid Storage Technology Service", 2, 0),
    "HotKeyServiceUWP": ("HP Hotkey UWP Service", 2, 0),
    "SCardSvr": ("Smart Card", 3, 0),
    "WerSvc": ("Windows Error Reporting Service", 3, 0),
}
LOOKALIKES = {"shpamsvc": "Shared PC Account Manager", "hpatchmon": "Hotpatch Monitoring Service"}
DRIVERS = "C:\\Windows\\System32\\DriverStore\\FileRepository\\"
HP_HELPERS = DRIVERS + "hpcustomcapcomp.inf_amd64_0123456789abcdef\\x64\\"
OEM = {  # What the pretend registry knows about the Intel and HP services above. The rest lives in Program Files.
    "HPTechPulseCore": ("C:\\Program Files\\HP\\HP TechPulse\\TechPulseCore.exe", "Provides HP TechPulse analytics"),
    "HPAppHelperCap": (HP_HELPERS + "AppHelperCap.exe", ""),
    "HPDiagsCap": (HP_HELPERS + "DiagsCap.exe", ""),
    "HPSysInfoCap": (HP_HELPERS + "SysInfoCap.exe", ""),
    "igccservice": (DRIVERS + "igcc_dch.inf_amd64_0123456789abcdef\\OneApp.IGCC.WinService.exe", ""),
    "RstMwService": (DRIVERS + "iastorvd.inf\\RstMwService.exe", ""),
    "HotKeyServiceUWP": (DRIVERS + "hpqkbsoftwarecompnent.inf\\HotKeyServiceUWP.exe", ""),
}
RUN = {
    "Spotify": '"C:\\Apps\\Spotify\\Spotify.exe" --autostart',
    "Discord": '"C:\\Apps\\Discord\\Update.exe" --processStart Discord.exe',
    "Steam": '"C:\\Program Files (x86)\\Steam\\steam.exe" -silent',
    "EpicGamesLauncher": '"C:\\Program Files (x86)\\Epic Games\\Launcher\\EpicGamesLauncher.exe" -silent',
    "OneDrive": '"C:\\Program Files\\Microsoft OneDrive\\OneDrive.exe" /background',
    "Opera GX": '"C:\\Apps\\Opera GX\\launcher.exe" --autostart',
}
APPS = [  # name, category, ticked, locked
    ("chrome.exe", boost.BROWSER, True, ""),
    ("steamwebhelper.exe", boost.LAUNCHER, True, ""),
    ("EpicGamesLauncher.exe", boost.LAUNCHER, True, ""),
    ("OneDrive.exe", boost.CLOUD if hasattr(boost, "CLOUD") else boost.OTHER, True, ""),
    ("Spotify.exe", boost.OTHER, False, "Playing or recording sound"),
    ("Notion.exe", boost.OTHER, False, ""),
    ("GitHubDesktop.exe", boost.OTHER, False, ""),
    ("WindowsTerminal.exe", boost.TOOLS, False, ""),
    ("Discord.exe", boost.VOICE, False, boost.VOICE),
    ("steam.exe", boost.LAUNCHER, False, "Runs Steam Input, the overlay and game recording"),
    ("EasyAntiCheat_EOS.exe", boost.ANTICHEAT, False, boost.ANTICHEAT),
    ("explorer.exe", boost.WINDOWS, False, boost.WINDOWS),
    ("ShellExperienceHost.exe", boost.WINDOWS, False, boost.WINDOWS),
    ("SearchHost.exe", boost.WINDOWS, False, boost.WINDOWS),
    ("LogiOptionsPlus.exe", boost.INPUT, False, boost.INPUT),
    ("StarfallArena-Helper.exe", boost.OTHER, False, "Belongs to the game"),
]
GAME = boost.Game(4100, 1, "StarfallArena.exe", "C:\\Games\\steamapps\\common\\Starfall Arena\\StarfallArena.exe")


class World:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.refuse = {}  # Control or service name: why the pretend Windows says no
        self.late = {}  # The same, but the value is written before the error comes back
        self.opened = []
        self.removed = []
        self.closed = []
        self.elevated = 0
        self.consent = elevation.ASKS
        self.boot = time.time() - 6 * 3600
        self.hertz = 60
        self.pc = dict(build=26200, ram=16 * GIB, small=False, desktop=True, ac=True, x3d=False)
        self.values = {}
        cv, adv = engine.CV, engine.CV + "\\Explorer\\Advanced"
        self.registry = {
            ("Software\\Microsoft\\GameBar", "AutoGameModeEnabled"): [4, 0],
            (cv + "\\GameDVR", "HistoricalCaptureEnabled"): [4, 1],
            (cv + "\\GameDVR", "AppCaptureEnabled"): [4, 1],
            ("System\\GameConfigStore", "GameDVR_Enabled"): [4, 1],
            (engine.GRAPHICS, "DirectXUserGlobalSettings"): [1, "SwapEffectUpgradeEnable=0;"],
            (cv + "\\Themes\\Personalize", "EnableTransparency"): [4, 1],
            (adv, "TaskbarAnimations"): [4, 1],
            ("Control Panel\\Desktop\\WindowMetrics", "MinAnimate"): [1, "1"],
            ("Control Panel\\Desktop", "MenuShowDelay"): [1, "400"],
            ("Control Panel\\Desktop", "DragFullWindows"): [1, "1"],
        }
        for name, command in RUN.items():
            self.registry[engine.RUN, name] = [1, command]
        self.registry[engine.APPROVED, "Opera GX"] = [3, "030000000000000000000000"]
        self.hklm = {(machine.POWER, "HibernateEnabled"): 1, (machine.POWER, "HiberFileType"): 1, (machine.POWER, "HiberFileSizePercent"): 0,
                     (machine.CC + r"\Session Manager\Power", "HiberbootEnabled"): 1,
                     (machine.CC + r"\FileSystem", "NtfsDisableLastAccessUpdate"): 2}  # fmt: skip
        for name, (_, start, delay) in SERVICES.items():
            key = machine.SERVICES + "\\" + name
            self.hklm.update({(key, "Start"): start, (key, "Type"): 32, (key, "DelayedAutoStart"): delay})
        self.memory = {"MemoryCompression": True, "PageCombining": True}
        self.features = {"Microsoft-Windows-Subsystem-Linux": "Enabled", "Printing-XPSServices-Features": "Enabled"}
        self.tcp = "HighlyRestricted"
        self.nic = {"*InterruptModeration": 1, "*LsoV2IPv4": 1, "*EEE": 1, "*WakeOnMagicPacket": 1}
        self.driver = {"cache": [10240, False], "limit": [0, True], "background": [0, True],
                       "power": [5, True], "texture": [0, True], "refresh": [0, True], "threads": [0, True],
                       "vsync": [0x60925292, True]}  # fmt: skip
        self.dns = []
        self.power = {("epp", "AC"): 25, ("min", "AC"): 5, ("max", "AC"): 100, ("display", "AC"): 900, ("sleep", "AC"): 0}
        self.index = {"parking": 10, "parking1": 0, "boost": 1, "aspm": 1, "usb": 1, "idle": 0}

    def tidy(self):
        """Put the basics right, like a stock desktop. Only extras and hardware advice are left."""
        self.registry.update({
            ("Software\\Microsoft\\GameBar", "AutoGameModeEnabled"): [4, 1],
            (engine.CV + "\\GameDVR", "HistoricalCaptureEnabled"): [4, 0],
            (engine.GRAPHICS, "DirectXUserGlobalSettings"): [1, "SwapEffectUpgradeEnable=1;"],
        })  # fmt: skip
        self.hertz, self.tcp = 165, "Normal"
        self.driver["vsync"] = [0, True]

    # User settings --------------------------------------------------------------------

    def where(self, setting):
        return (str(setting.where[0]), setting.where[1])

    def read(self, setting):
        if setting.mode == "plan":
            return self.values.get("plan", BALANCED)
        if setting.mode == "pref":
            raise FileNotFoundError("The app is not installed.")
        if setting.mode == "startup" and setting.where[1] not in RUN:
            raise ValueError("The launch command changed or was removed.")
        return self.registry.get(self.where(setting))

    def write(self, setting, value, expected=...):
        self.guard(setting.id)
        if expected is not ... and self.read(setting) != expected:
            raise ValueError("Setting changed before the write.")
        if setting.mode == "plan":
            self.values["plan"] = value
        elif setting.mode in ("registry", "startup", "gpu"):
            self.registry[self.where(setting)] = value
        else:
            raise AssertionError("Unexpected write: " + setting.id)
        for key, why in self.late.items():
            if key in setting.id:
                raise OSError(why)

    def guard(self, name):
        for key, why in self.refuse.items():
            if key in name:
                raise PermissionError(why)

    def live(self, key):
        """The running session follows the stored value, like Windows after a verified change."""
        stored = {s.id: s for s in catalog.catalog({})}[key]
        value = self.read(stored)
        return None, None, desktop.field(key, value) if value else 1

    # Machine settings -----------------------------------------------------------------

    def execute(self, program, *args, **_):
        if program == "sc.exe":
            _, name, _, mode = args
            self.guard("service:" + name)
            key = machine.SERVICES + "\\" + name
            self.hklm[key, "Start"] = {"auto": 2, "delayed-auto": 2, "demand": 3, "disabled": 4}[mode]
        elif args[:1] == ("/hibernate",):
            if args[1] in ("on", "off"):
                self.hklm[machine.POWER, "HibernateEnabled"] = int(args[1] == "on")
        elif program == "fsutil.exe":
            self.hklm[machine.CC + r"\FileSystem", "NtfsDisableLastAccessUpdate"] = int(args[-1])
        else:
            raise AssertionError(f"Unexpected command: {program}")
        return ""

    def powershell(self, code, *_, **__):
        if "-MMAgent -" in code:
            verb, name = code.split("-MMAgent -")
            self.memory[name.strip()] = verb == "Enable"
        elif "WindowsOptionalFeature" in code:
            name = code.split("-FeatureName '", 1)[1].split("'", 1)[0]
            self.features[name] = "EnablePending" if "Enable-WindowsOptionalFeature" in code else "DisablePending"
            return "KilnRestart=1"
        elif "Set-NetTCPSetting" in code:
            self.tcp = "Normal" if "Local Normal" in code else "Restricted"
        else:
            raise AssertionError("Unexpected PowerShell: " + code[:80])
        return ""

    def set_dword(self, where, value):
        self.guard(where[1])
        self.hklm[where] = value

    def ps(self, code, *_):
        if "Get-WindowsOptionalFeature" in code:
            return {"items": [{"FeatureName": k, "state": v} for k, v in self.features.items()]}
        raise AssertionError("Unexpected query: " + code[:80])

    def tcp_state(self):
        if self.tcp not in ("Normal", "Restricted"):
            raise ValueError("Managed or unsupported TCP profile.")
        return self.tcp

    @staticmethod
    def service_facts(name):
        path, about = OEM.get(name, (f"C:\\Program Files\\{name}\\{name}.exe", ""))
        return dict(ImagePath=path, Description=about, Type=16)

    def adapters(self):
        return [
            dict(guid="{11111111-2222-3333-4444-555555555555}", name="Ethernet", key=key, version="10.50", pnp="PCI\\DEMO", type=1,
                 value=str(value), choices=["0", "1"], labels=["Disabled", "Enabled"], low=None, high=None, step=None, wired=True, speed=10**9)
            for key, value in self.nic.items()
        ]  # fmt: skip

    def nic_change(self, where, value, expected):
        self.guard("nic:" + where[1])
        self.nic[where[1]] = value

    def drivers(self, brand, edit=None):
        if edit:
            _, key, before, after = edit
            self.guard("driver:" + key)
            if self.driver[key] != before:
                raise ValueError("The driver value changed.")
            self.driver[key] = after
        return [("base", key, value, CARD) for key, value in self.driver.items()]

    def power_settings(self):
        out = []
        for code, source in self.power:
            for target in power_tuning._CONTROLS[code].choices(source):
                out.append(power_tuning.PowerSetting(BALANCED, code, source, target))
        return out

    def set_power(self, setting, value, expected):
        if self.power[setting.where[1:]] != expected:
            raise ValueError("Power setting changed.")
        self.power[setting.where[1:]] = value

    def set_index(self, setting, value, expected):
        self.guard(setting.id)
        self.index[setting.key] = value

    def exchange(self, request):
        """The administrator helper, in this process and with its own pretend history file."""
        elevation.check_reviewed()
        self.elevated += 1
        history = engine.Journal(self.folder / "protected.json")
        with patch.object(elevation, "authorized", return_value=True):
            for answer in elevation.dispatch(request, elevation.inventory, history):
                yield json.loads(elevation.encode(answer))

    # Network --------------------------------------------------------------------------

    def adapter(self):
        servers = self.dns or ["192.0.2.1"]
        return dict(guid="11111111-2222-3333-4444-555555555555", name="Ethernet", address="192.0.2.20", gateway="192.0.2.1",
                    servers=servers, static=self.dns, physical=True, managed=False, mtu=1500, errors=0, drops=3, speed="1 Gbps",
                    description="Example Gigabit Adapter", rss="Enabled", tcp=self.tcp, policy="NotConfigured")  # fmt: skip

    def set_network(self, setting, value, expected):
        if setting.mode == "dns":
            self.dns = list(value)
        else:
            self.guard(setting.id)
            self.tcp = value

    def dns_test(self, cancel=None):
        speeds = {"1.1.1.1": 8.4, "1.0.0.1": 8.9, "8.8.8.8": 13.2, "8.8.4.4": 13.9, "9.9.9.9": 17.5, "149.112.112.112": 18.1, "192.0.2.1": 21.6}
        with patch.object(netlab.time, "sleep"):
            return netlab.benchmark(self.adapter(), lambda ip, name, source: speeds[ip] + len(name) % 5 / 2, cancel=cancel)

    def path_test(self, info, probe=None, cancel=None):
        busy = getattr(self, "transfer", False)
        steps = {"Router": [1, 1, 2, 1], "Cloudflare": [54, 61, 71, 66] if busy else [11, 12, 11, 13]}
        self.transfer = True
        return dict(connection=netlab.connection(info), at=time.monotonic(), mbps=94.2 if busy else 0.4,
                    rows={k: netlab.summarize(v * 5) for k, v in steps.items()})  # fmt: skip

    # Checks ---------------------------------------------------------------------------

    def facts(self):
        """Readings for the real rules. They follow the pretend settings, so a second scan shows progress."""
        user = self.registry
        text = (user.get((engine.GRAPHICS, "DirectXUserGlobalSettings")) or [1, ""])[1]
        module = dict(speed=6000, running=4800, size=8 * GIB, part="DEMO-6000", type=34, form=8)
        busy = lambda name, kind, cpu, private, **more: dict(name=name, category=kind, locked=False, processes=4, cpu=cpu, private=private, written=0.0, encode=0.0, gpu=0.0, **more)  # noqa: E731
        on = [k for k in RUN if not str((user.get((engine.APPROVED, k)) or [3, "02"])[1]).startswith("03")]
        return {
            "displays": [dict(device="\\\\.\\DISPLAY1", adapter="x", primary=True, width=2560, height=1440, hertz=self.hertz, rates=[60, 120, 165])],
            "memory": dict(modules=[module, dict(module)], model="Example Desktop"),
            "commit": dict(commit=9 * GIB, limit=24 * GIB, peak=11 * GIB, total=16 * GIB, available=8 * GIB),
            "graphics": dict(adapters=[dict(name=CARD, vendor=4318, device=1, subsystem=1, video=12 * GIB, luid=7, bar=16 * GIB, scheduling=(True, True), msi=1)], saving=7),
            "preferences": dict(games={}, windowed=int("SwapEffectUpgradeEnable=1" in text), game_mode=(user.get(("Software\\Microsoft\\GameBar", "AutoGameModeEnabled")) or [4, 1])[1]),
            "power": dict(plan=BALANCED, overlay=None, plugged=True, battery=False, saver=False, maximum={"AC": 100, "DC": 100}),
            "storage": dict(free=212 * GIB, total=931 * GIB, spinning=False),
            "security": dict(memory_integrity=True),
            "leftovers": dict(boot=[], sysmain=2, cache=0, paging=0, trim=0, nvme=[]),
            "tcp": dict(level={"Normal": 3, "Restricted": 2}.get(self.tcp, 1), managed=False),
            "firmware": dict(date="2025-03-10", cpu="AMD Ryzen 7 7700 8-Core Processor", tpm=True),
            "startup": [dict(name=k, source="Your Run key", on=k in on, exe=k.lower().replace(" ", "") + ".exe") for k in RUN],
            "tasks": dict(signin=[], optimise=True),
            "activity": dict(seconds=5.0, counters=True, games=[], apps={"chrome.exe": busy("chrome.exe", boost.BROWSER, 6.4, 1900 * MIB), "epicgameslauncher.exe": busy("EpicGamesLauncher.exe", boost.LAUNCHER, 3.1, 420 * MIB)}),
            "driver": dict(vsync=0x60925292, limit=0, vrr=None),
        }  # fmt: skip

    def scan(self, probes=None, progress=None, cancel=None):
        def probe(name):
            def read():
                time.sleep(0.01)
                if name == "boot":
                    raise hwcheck.Unavailable("Boot timing needs administrator rights.")
                return self.facts()[name]

            return read, 5

        return SCAN({name: probe(name) for name in probes or hwcheck.PROBES}, progress, cancel)

    # Apps, storage and measurements ---------------------------------------------------

    def store(self, desktop=True):
        def app(name, package, category, tier, removable, reason, size, consequence="", kind="store", **more):
            return dict(id=f"{kind}:{package or name}", name=name, package=package, version="1.4.2", category=category, tier=tier, reason=reason,
                        kind=kind, removable=removable, size_mb=size, consequence=consequence, required_by=[], publisher="Example", **more)  # fmt: skip

        rows = [
            app("Microsoft News", "Microsoft.BingNews", "News & info", "light", True, "Headlines and news feed app.", 32, "The app goes away. News in the browser still works."),
            app("Weather", "Microsoft.BingWeather", "News & info", "light", True, "Weather forecast app.", 41, "The app goes away."),
            app("Solitaire Collection", "Microsoft.MicrosoftSolitaireCollection", "Games", "light", True, "Card games with ads.", 212, "Your saved games may be lost."),
            app("Clipchamp", "Clipchamp.Clipchamp", "Creativity", "review", True, "Video editor.", 298, "Local projects can be deleted. Export them first."),
            app("Phone Link", "Microsoft.YourPhone", "Phone", "review", True, "Connects your phone to this PC.", 187, "Calls, messages and photos from your phone stop."),
            app("Microsoft Store", "Microsoft.WindowsStore", "Windows", "protected", False, "Needed to install and update Store apps.", 96),
            app("Visual C++ Runtime", "Microsoft.VCLibs.140.00", "Framework", "protected", False, "Shared framework used by other apps.", 9),
            app("Example Paint Studio", "", "Desktop software", "protected", False, "Uninstall it in Windows Settings.", 1240, kind="desktop"),
            app("Example Office", "", "Desktop software", "protected", False, "Uninstall it in Windows Settings.", 3100, kind="desktop"),
        ]  # fmt: skip
        return [r for r in rows if r["id"] not in self.removed]

    def workloads(self):
        totals = {"chrome.exe": [6.4, 1912, 18], "Discord.exe": [1.2, 611, 6], "StarfallArena.exe": [31.5, 5230, 1], "steamwebhelper.exe": [0.9, 540, 7],
                  "EpicGamesLauncher.exe": [3.1, 422, 5], "Notion.exe": [0.4, 388, 5], "OneDrive.exe": [0.2, 141, 1], "Spotify.exe": [0.8, 310, 5]}  # fmt: skip
        windows = [(1, 10, 1.0, "chrome.exe", "Holiday ideas"), (2, 10, 1.0, "chrome.exe", "Keyboard reviews"), (3, 11, 1.0, "Notion.exe", "Shopping list")]
        return totals, [w for w in windows if w not in self.closed]

    def old_files(self):
        folder, stamp = maintenance.TEMP, time.time_ns()
        files = [("setup-a81f.tmp", 84 * MIB, 40), ("render-cache.tmp", 31 * MIB, 23), ("~df2b71.tmp", 512 * 1024, 11)]
        return [(folder / n, (i, stamp - days * 86400 * 10**9, size)) for i, (n, size, days) in enumerate(files) if n not in self.removed]

    def delete(self, entries):
        self.removed += [p.name for p, _ in entries]
        return f"{len(entries)} files deleted."

    def snapshot(self, seconds=10, *, step=1.0, cancel=None):
        n = self.runs = getattr(self, "runs", 0) + 1
        gain = 0 if n <= 3 else 0.1
        return bench.Background(seconds, 10, 95.0 + n % 3 * 0.4 + gain, 0.3 + n % 2 * 0.05, 0.2, 7.5, int(9.1 * GIB) + n % 3 * 60 * MIB, 24 * GIB, 8 * GIB, 212)

    def measure(self, game, condition, scene, seconds=30, *, state="", record=None, cancel=None, eased=False):
        n = self.runs = getattr(self, "runs", 0) + 1
        base = [142.1, 143.6, 141.4, 142.8][n % 4] + getattr(self, "gain", 0.0) * (condition == "B")
        fixed = dict(scene=scene, game=game.name.lower(), display="2560x1440@165", driver="32.0", mains=True, windows="10.0", basis="msbetweenappstart", generated=False, mode="Hardware: Independent Flip", seconds=str(seconds))
        metrics = dict(fps=base, low=base * 0.71, p99=1000 / base * 1.62, shown=base)
        return bench.Run(condition, metrics, fixed, state, (), 6.0, time.time() + n, f"run {n}", eased), None


def place(name):
    return f"C:\\Apps\\{name[:-4]}\\{name}"


class Session:
    """The same surface as boost.Session. It changes no process at all."""

    def __init__(self, game, apps, *, on_change=None, power_mode=False, cpu_sets=False, **_):
        self.game, self.apps, self.on_change, self.power = game, sorted(apps), on_change, power_mode
        self._report = boost.Report(game.name, "starting")

    def show(self, state, seconds=0.0, **more):
        shares = {"chrome.exe": (6.4, 1.1), "steamwebhelper.exe": (0.9, 0.3), "epicgameslauncher.exe": (3.1, 0.4), "onedrive.exe": (0.2, 0.1)}
        names = {place(a[0]).lower(): a[0] for a in APPS}
        usage = tuple(boost.Usage(names.get(k, k), 4, *shares.get(names.get(k, k).lower(), (0.4, 0.2)), k) for k in self.apps)
        notes = ("Best performance power mode is on until the game closes.",) if self.power else ()
        self._report = boost.Report(
            self.game.name, state, seconds=seconds, usage=usage, before=sum(u.before for u in usage), during=sum(u.during for u in usage),
            slowed=4 * len(usage), notes=notes, kiln=0.1, spared=("Spotify.exe: Playing or recording sound",), **more,
        )  # fmt: skip
        if self.on_change:
            self.on_change(self._report)

    def start(self):
        self.show("running", 1.0)

    def report(self):
        return self._report

    def stop(self, reason="stopped", timeout=20):
        if self._report.state != "finished":
            self.show("finished", 2712.0, reason=reason, restored=4 * len(self.apps))
        return self._report


SCAN = hwcheck.scan


def digest(command):
    return hashlib.sha256(bytes([1]) + command.encode()).hexdigest()


@contextmanager
def pretend(folder, world=None):
    """Swap every reader and writer that could reach Windows. Yields the World behind them."""
    folder = Path(folder)
    w = world or World(folder)
    (folder / "System32").mkdir(exist_ok=True)
    (folder / "System32" / "nvapi64.dll").touch()

    def forbidden(*args, **_):
        raise AssertionError(f"This would reach Windows: {str(args)[:120]}")

    apps = lambda game=None, **_: [boost.App(place(n).lower(), n, c, t, k, tuple(range(100 * i, 100 * i + 1 + i * 7 % 5)), place(n)) for i, (n, c, t, k) in enumerate(APPS)]  # noqa: E731
    base, info = engine.Setting, SimpleNamespace
    swaps = [
        (engine, "HOME", folder), (engine, "SYSTEM", folder / "System32"),
        # These defaults were fixed when engine was imported, so changing HOME alone would miss them.
        (engine.Journal.__init__, "__defaults__", (folder / "changes.json",)), (engine.Journal.recover.__func__, "__defaults__", (folder / "changes.json",)),
        (engine, "execute", forbidden), (engine, "powershell", forbidden),
        (engine, "registry", lambda key, name: w.registry.get((str(key), name))),
        (engine, "plans", lambda: PLANS), (engine, "startup", lambda: {k: digest(v) for k, v in RUN.items()}),
        (catalog, "startup", lambda: {k: digest(v) for k, v in RUN.items()}),
        (engine, "logon_id", lambda: 7), (psutil, "boot_time", lambda: w.boot), (senders, "settings", lambda: []),
        (base, "read", w_method(w.read)), (base, "write", w_method(w.write)), (base, "write_checked", w_method(w.write)),
        (base, "ready", lambda s: None), (desktop, "snapshot", w.live), (desktop, "activate", forbidden), (desktop, "spi", forbidden),
        (machine, "capabilities", lambda: dict(w.pc)), (machine, "execute", w.execute), (machine, "powershell", w.powershell),
        (machine, "ps", w.ps), (machine, "dword", lambda path, name: w.hklm.get((path, name))), (machine, "write_dword", w.set_dword),
        (machine, "display_items", lambda pc, **_: []), (machine, "nic_data", w.adapters), (machine, "nic_change", w.nic_change),
        (machine, "feature_state", lambda name: w.features[name]), (machine, "memory_state", lambda: dict(w.memory)),
        (machine, "tcp_state", w.tcp_state), (oem, "facts", w.service_facts), (oem, "windows", lambda: "C:\\Windows"), (oem, "resolved", lambda path: path), (oem, "check_dependents", lambda name: None), (machine, "boot_state", lambda: (_ for _ in ()).throw(ValueError("Secure Boot is enabled"))),
        (psutil, "win_service_iter", lambda: [info(name=lambda n=n: n, display_name=lambda d=d: d) for n, d in
                                              [*((k, v[0]) for k, v in SERVICES.items()), *LOOKALIKES.items()] if d]),
        (tuning, "network_capabilities", lambda pc, blocked: pc.update(managed=False, mobile=False, slow_link=False, display_slots=[])),
        (tuning.Overlay, "read", w_method(lambda s: (_ for _ in ()).throw(ValueError("Requires Balanced on AC power.")))),
        (tuning.Overlay, "write_checked", forbidden),
        (tuning.Index, "read", w_method(lambda s: w.index.get(s.key, 0))), (tuning.Index, "write_checked", w_method(w.set_index)),
        (power_tuning, "discover", w.power_settings), (power_tuning, "_active", lambda: w.values.get("plan", BALANCED)),
        (power_tuning.PowerSetting, "read", w_method(lambda s: w.power[s.where[1:]])),
        (power_tuning.PowerSetting, "write_checked", w_method(w.set_power)), (power_tuning.PowerSetting, "write", forbidden),
        (power_tuning.PowerSetting, "ready", lambda s: None),
        (vendor, "query", w.drivers), (vendor, "probe", lambda: {"nv": w.drivers("nv")}), (driver_api, "inspect_driver", w.drivers),
        (elevation, "exchange", w.exchange), (elevation, "consent", lambda: w.consent), (elevation, "launch", forbidden),
        (netlab, "adapter", w.adapter), (netlab, "run_test", w.dns_test), (netlab, "path_test", w.path_test),
        (netlab, "elevated", forbidden), (netlab, "powershell", forbidden), (netlab, "lookup", forbidden), (netlab, "ping", forbidden),
        (netlab.Resolver, "write_checked", w_method(w.set_network)), (netlab.StackSetting, "write_checked", w_method(w.set_network)),
        (hwcheck, "scan", w.scan),
        (boost, "STATE", folder / "session.json"), (boost, "running_games", lambda *_: [GAME]), (boost, "foreground_game", lambda: None), (boost, "foreground_pid", lambda: None),
        (boost, "available", apps), (boost, "Session", Session), (boost, "STATE", folder / "boost-session.json"), (boost, "throttling_off", lambda: w.hklm.get(boost.THROTTLING) == 1), (boost, "limits", lambda mode=None: [boost.POLICY_NOTE] if boost.throttling_off() else []), (boost, "recover", lambda *_: boost.Recovery()),
        (boost, "table", lambda: {}), (boost, "_open", forbidden), (boost, "PowerMode", lambda *_: info(supported=True, plugged=lambda: True)),
        (boost, "cpu_layout", lambda: []), (boost, "game_cpu_sets", lambda layout: list(range(7))),
        (monitor, "Monitor", lambda: info(sample=lambda: [23.0 + time.time() % 7, 52.0, 34.0 + time.time() % 11, 212.0, 0.8, 0.2, 7.7], gpu=info(close=lambda: None))),
        (monitor, "workloads", w.workloads), (monitor, "desktop_windows", lambda: w.workloads()[1]),
        (monitor, "request_close", w.closed.append), (monitor, "hardware", lambda: {}), (monitor, "processes", lambda: [(1912, "chrome.exe", 18)]),
        (debloat, "inventory", w.store), (debloat, "remove", lambda e: w.removed.append(e["id"])),
        (maintenance, "TEMP", Path(folder) / "Temp"), (maintenance, "old_files", w.old_files),
        (maintenance, "delete_files", w.delete),
        (maintenance, "large_files", lambda f, cancel=None: [(48 * GIB, "D:/Games/old-install.zip"), (9 * GIB, "D:/Videos/clip-2023.mkv")]),
        (bench, "can_capture", lambda: True), (bench, "find_presentmon", lambda *_: Path("PresentMon.exe")),
        (bench, "measure", w.measure), (bench, "snapshot", w.snapshot), (bench, "context", lambda scene, game="": dict(scene=scene, game=game)),
    ]  # fmt: skip
    # A pretend registry must also cover the write path the base class would normally take.
    active = [patch.object(owner, name, value) for owner, name, value in swaps]
    for p in active:
        p.start()
    try:
        yield w
    finally:
        for p in reversed(active):
            p.stop()


def w_method(call):
    """A world function as a method, so settings pass themselves in."""
    return lambda setting, *args: call(setting, *args)
