"""Local capability gates, shared user choices and fixed driver recommendations."""

import ctypes as ct
import re
from uuid import UUID

import engine
import machine
import power_tuning as power
import vendor

BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
SAVER = "a1841308-3541-4fab-bc81-f71556f20b4a"
RESTART_APPS = "extra:apps-restart-on-signin-off"
LAUNCHERS = {
    "steam.exe",
    "epicgameslauncher.exe",
    "battle.net.exe",
    "eadesktop.exe",
    "ealauncher.exe",
    "galaxyclient.exe",
    "riotclientservices.exe",
    "ubisoftconnect.exe",
}

LEFT_OUT = {
    "Defender scan scheduling": "Check for sustained scheduled scan load first. CPU targets are averages and idle-only scans can be deferred.",
    "Security removal": "Keep Defender, Update, SmartScreen, UAC, encryption, memory integrity and CPU mitigations.",
    "Forced MSI mode": "Drivers choose interrupt mode. No demonstrated benefit from forcing it.",
    "High game or service priority": "Can starve audio and input. No repeatable frame-time benefit established.",
    "SystemResponsiveness 0": "Windows treats values below 10 as 20. Use 10 only as an experiment.",
    "MMCSS GPU and SFIO priorities": "These fields are unused. Clock Rate is not a modern timer control.",
    "Platform clock and platform tick": "Boot debugging settings. Timing can get worse.",
    "Disable prefetch or the pagefile": "Can slow launches, lower commit capacity or cause crashes.",
    "Global Resizable BAR": "Some games regress. Use a supported per-game profile and compare.",
    "Native NVMe override": "Unsupported boot driver changes can trigger recovery or stop startup.",
    "Core parking on X3D": "Disrupts workload placement. Skip when CCD layout cannot be verified.",
    "Global network resets": "Would overwrite unrelated adapter or TCP profile settings.",
    "Mouse queues and IRQ priorities": "No reliable benefit. Small queues can drop input.",
    "QoS reserved bandwidth": "A reservation limit is not a permanent bandwidth loss.",
    "TaskbarDa": "Windows may protect this setting. Use Taskbar settings.",
    "Blanket vendor service matches": "Name fragments can match Windows services. Intel and HP count only as whole words, and each service is reviewed by itself.",
    "LargeSystemCache": "Server cache bias can crowd foreground applications out of memory.",
    "Global Win32PrioritySeparation 38": "Often already the desktop scheduling behavior.",
    "Disable IPv6": "Can break Windows networking. Prefer IPv4 only for a diagnosed routing problem.",
    "Security-sensitive optional components": "Do not change authentication, filtering, legacy scripting or SMB protections.",
}
NV_DOC = "https://github.com/NVIDIA/nvapi/blob/main/NvApiDriverSettings.h"
POWER_DOC = "https://learn.microsoft.com/windows/win32/power/power-management-functions"
FRAME_DOC = "https://support.microsoft.com/windows/optimizations-for-windowed-games-in-windows-11-3f006843-2c7e-4ed0-9a5e-f9389e06d0ce"


def network_capabilities(pc, blocked):
    try:
        pc.update(
            machine.ps(r"""
$computer=Get-CimInstance Win32_ComputerSystem
$d=$computer.PartOfDomain
$instances=@{}
$display=@(Get-CimInstance Win32_VideoController | Where-Object {$_.ConfigManagerErrorCode -eq 0 -and $_.PNPDeviceID -like 'PCI*'} | ForEach-Object {
 $device=Get-ItemProperty -LiteralPath ('HKLM:\SYSTEM\CurrentControlSet\Enum\'+$_.PNPDeviceID) -ErrorAction SilentlyContinue
 if ($device.Driver) {$slot=($device.Driver -split '\\')[-1]; $instances[$slot]=$_.PNPDeviceID; $slot}
})
$m=$d -or @(Get-DnsClientNrptPolicy -Effective).Count -gt 0 -or
   (Test-Path 'HKLM:\SYSTEM\CurrentControlSet\Control\CloudDomainJoin\JoinInfo')
$links=@(Get-NetAdapter -Physical | Where-Object Status -eq 'Up')
[pscustomobject]@{display_slots=$display;display_instances=$instances;mobile=($computer.PCSystemType -eq 2);managed=$m;slow_link=($links.Count -eq 1 -and $links[0].ReceiveLinkSpeed -gt 0 -and $links[0].ReceiveLinkSpeed -le 25000000)}
""")
        )
        if pc.get("mobile"):
            pc["desktop"] = False
    except Exception as exc:
        pc["managed"] = True
        blocked["policy"] = str(exc)


class DirectX(engine.Setting):
    def __init__(self, vrr):
        self.flags = ["SwapEffectUpgradeEnable"]
        if vrr:
            self.flags.append("VRROptimizeEnable")
        super().__init__(
            "dx:windowed" + ("-vrr" if vrr else ""),
            "Graphics",
            "Optimize windowed games" + (" and enable variable refresh" if vrr else ""),
            "Use modern presentation in compatible games.",
            "Presentation",
            "gpu",
            "registry",
            (engine.GRAPHICS, "DirectXUserGlobalSettings"),
            [1, ""],
            tier="core",
            activation="relaunch",
            impact=80,
            cost="Some games or overlays may need a per-game exception.",
            evidence=("documented feature", FRAME_DOC),
            gate=lambda pc: pc["build"] >= 22621 and (not vrr or pc.get("vrr") is True),
        )

    def wanted(self, before):
        if before is not None and before[0] != 1:
            raise ValueError("Unknown DirectX preference type.")
        text = before[1] if before else ""
        for name in self.flags:
            pattern = re.compile(rf"(?i)(^|;)(\s*{name}\s*=\s*)([^;]*)")
            matches = list(pattern.finditer(text))
            if len(matches) > 1 or matches and matches[0][3].strip() not in ("0", "1"):
                raise ValueError("Ambiguous DirectX preference.")
            if matches:
                text = pattern.sub(r"\g<1>\g<2>1", text)
            elif name == "VRROptimizeEnable":
                text += ("" if not text or text.endswith(";") else ";") + name + "=1;"
            # Windowed optimizations can already be enabled by default.
        return [1, text] if text else before


def user_extras(pc):
    yield DirectX(pc.get("vrr") is True)
    for name, sub, cost in [
        ("StartupDelayInMSec", "Serialize", "Starting apps together can make sign-in slower."),
        ("WaitForIdleState", "Serialize", "May increase contention at sign-in."),
        (
            "ShouldPrelaunchFileExplorer",
            "Advanced",
            "The first Explorer window may take longer to open.",
        ),
    ]:
        yield engine.Setting(
            "shell:" + name,
            "Windows",
            "Disable " + name,
            cost,
            "Sign-in",
            "rocket",
            "registry",
            (engine.CV + "\\Explorer\\" + sub, name),
            [4, 0],
            tier="experimental",
            cost=cost,
            gate=lambda p, n=name: (
                n != "ShouldPrelaunchFileExplorer" or p["build"] >= 26100 and p["small"]
            ),
        )


def launcher(item):
    """Only offer a direct launcher command for individual review. Never follow a wrapper."""
    command = engine.registry(engine.RUN, item.where[1])
    if not command or command[0] not in (1, 2):
        return False
    match = re.match(r'\s*(?:"([^"]+)"|([^\s"]+))(?:\s|$)', command[1])
    return bool(match and (match[1] or match[2]).rsplit("\\", 1)[-1].casefold() in LAUNCHERS)


def classify(item, pc):
    if item.id in ("AutoGameModeEnabled", "HistoricalCaptureEnabled"):
        item.tier, item.impact, item.activation = "core", 85, "relaunch"
        item.gate = lambda p: item.id != "HistoricalCaptureEnabled" or p.get("capture") is True
    if item.id in ("EnableTransparency", "MinAnimate", "TaskbarAnimations"):
        item.tier, item.impact = ("core" if pc["small"] else "max"), 20
    if item.id == "MenuShowDelay":
        item.tier = "max"
    if item.id.startswith("extra:input-touchpad"):
        item.gate = lambda p: p.get("touchpad") is True
    if item.mode == "index" and item.key.startswith("parking") and not pc["desktop"]:
        item.tier = "experimental"  # Steady heat costs a laptop more speed than parking does.
    if item.mode == "plan":
        if item.target in (
            "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
            "e9a42b02-d5df-448d-aa00-03f14749eb61",
        ):
            item.tier = "max"
        item.cost += " No FPS gain measured. Changing plans invalidates plan-specific edits."
    if item.mode == "power":
        _, key, source = item.where
        item.activation = "immediate"
        if key == "max":  # What this limit does is documented for every value.
            item.evidence = (
                "documented feature",
                machine.DOC
                + "windows-hardware/customize/power-settings/options-for-perf-state-engine-maxperformance",
            )
        if source == "AC" and (key, item.target) in (("epp", 0), ("min", 100), ("max", 100)):
            item.tier, item.impact = "max", 40
            if key == "max" and pc.get("managed") is False:
                item.tier, item.impact = "core", 94
                item.cost = "Keep the plugged-in ceiling if you use it to limit heat."
            if key in ("min", "epp") and not pc["desktop"]:  # Steady heat lowers a laptop's own boost.
                item.tier = "experimental"
            item.gate = lambda p: p["ac"]
            item.cost += " More heat and power. No FPS gain measured."
    return item


class Overlay(engine.Setting):
    def __init__(self):
        super().__init__(
            "overlay:ac",
            "Power",
            "Best performance while plugged in",
            "Request the Windows performance overlay.",
            "AC",
            "zap",
            "overlay",
            "ac",
            "ded574b5-45a0-4f42-8737-46345c09c238",
            tier="core",
            activation="immediate",
            cost="May increase heat and fan noise. Can weaken the efficiency mode Game Boost uses.",
            evidence=(
                "documented feature",
                machine.DOC + "windows/win32/api/powrprof/nf-powrprof-powergetuserconfiguredacpowermode",
            ),
            gate=lambda p: p["build"] >= 22000 and p["ac"] and not p["desktop"],
            impact=90,
        )

    def read(self):
        if not all(
            hasattr(power._power, name)
            for name in ("PowerGetUserConfiguredACPowerMode", "PowerSetUserConfiguredACPowerMode")
        ):
            raise ValueError("Windows does not expose the chosen AC power mode.")
        value = (ct.c_ubyte * 16)()
        power._check(power._power.PowerGetUserConfiguredACPowerMode(ct.byref(value)))
        return str(UUID(bytes_le=bytes(value)))

    def write_checked(self, value, expected):
        import boost

        if boost.holds_power():
            raise ValueError("Game Boost is using the power mode right now. Stop the boost and try again.")
        if self.read() != expected or self.target not in (value, expected):
            raise ValueError("Power mode changed.")
        if value == self.target and (not machine.capabilities()["ac"] or power._active() != BALANCED):
            raise ValueError("Requires Balanced on AC power.")
        power._check(power._power.PowerSetUserConfiguredACPowerMode(power._guid(str(UUID(value)))))

    def describe(self, value):
        return "Best performance" if value == self.target else str(value)

    def location(self):
        return "Power mode on AC"


INDEX = {
    "parking": (power._CPU, "0cc5b647-c1df-4637-891a-dec35c318583", 100, "Keep CPU cores awake", 100),
    "parking1": (
        power._CPU,
        "0cc5b647-c1df-4637-891a-dec35c318584",
        100,
        "Keep class 1 cores awake",
        100,
    ),
    "idle": (power._CPU, "5d76a2ca-e8c0-402f-a133-2158492d58ad", 1, "Disable CPU idle states", 1),
    "boost": (power._CPU, "be337238-0d82-4146-a960-4f3749d470c7", 2, "Request aggressive CPU boost", 6),
    "aspm": (
        "501a4d13-42af-4429-9fd1-a8218c268e20",
        "ee12f906-d277-404b-b6da-e5fa1a576df5",
        0,
        "Disable PCIe link power saving",
        2,
    ),
    "usb": (
        "2a737441-1930-4402-8d77-b2bebba308a3",
        "48e6b7a6-50f5-4782-a5d4-53bb8f07e226",
        0,
        "Disable USB selective suspend",
        1,
    ),
}


class Index(engine.Setting):
    def __init__(self, plan, key):
        self.plan, self.key = str(UUID(plan)), key
        group, guid, target, title, self.limit = INDEX[key]
        self.control = power._Control(group, guid, title, "zap", "", (target,), ())
        super().__init__(
            f"index:{self.plan}:{key}",
            "Power",
            title + " on AC",
            "Test this plan on AC power.",
            "AC",
            "zap",
            "index",
            (self.plan, key),
            target,
            # Microsoft advises to leave USB suspend on, so it is never part of a preset.
            tier="experimental" if key in ("idle", "usb") else "max",
            activation="immediate",
            cost="Increases heat and idle power. No FPS gain measured. May reduce sustained performance.",
            evidence=("mechanism", POWER_DOC),
            gate=self.eligible,
            impact=15,
        )

    def eligible(self, pc):
        return (
            pc["ac"]
            and (not self.key.startswith("parking") or pc.get("x3d") is False)
            and (self.key != "idle" or pc.get("desktop") and pc.get("cooling_confirmed"))
        )

    def read(self):
        power._require_active(self.plan)
        power._check(power._power.PowerSettingAccessCheck(0, power._guid(self.control.guid)))
        value = power._read(self.plan, self.control.group, self.control.guid, "AC")
        if not 0 <= value <= self.limit:
            raise ValueError("Unexpected power index.")
        return value

    def write_checked(self, value, expected):
        if self.read() != expected or type(value) is not int or not 0 <= value <= self.limit:
            raise ValueError("Power index changed or unsupported.")
        if value == self.target and not self.eligible(
            {**machine.capabilities(), "cooling_confirmed": getattr(self, "cooling_confirmed", False)}
        ):
            raise ValueError("Power or CPU requirements no longer met.")
        power._write(self.plan, self.control, "AC", value)
        power._require_active(self.plan)
        power._check(power._power.PowerSetActiveScheme(None, power._guid(self.plan)))

    def describe(self, value):
        return str(value)

    def location(self):
        return "Active AC plan " + self.plan


def drivers(pc, blocked, *, admin=False, restoring=False):
    from driver_api import inspect_driver

    if not (engine.SYSTEM / "nvapi64.dll").is_file():
        return
    rows = inspect_driver("nv") if admin else vendor.query("nv")
    for token, key, current, name in rows:
        if not vendor.valid(key, current):
            blocked["nv:" + key] = str(current)
            continue
        for target in vendor.choices(key):
            s = vendor.DriverSetting(token, key, target)
            s.observed = current
            s.driver = name
            s.evidence = ("driver", NV_DOC)
            if admin:
                s.scope = "machine"
            if key == "power" and target == 1:
                s.tier, s.impact = "max", 45
                s.cost += " No FPS gain measured. Prefer per-game profiles."
            if key == "cache" and target == 10240 and current[0] is not None and 0 < current[0] < target:
                s.tier, s.impact = ("core" if current[0] <= 1024 else "max"), 75
                s.cost = "Uses up to 10 GB. Helps only when compiled shaders would otherwise be evicted."
            if not restoring and not s.applies(pc):
                blocked[s.id] = "Power source, driver or available disk space prevents this choice."
                continue
            yield s


def admin_drivers(pc, blocked, restoring):
    try:
        return {s.id: s for s in drivers(pc, blocked, admin=True, restoring=restoring)}
    except Exception as exc:
        blocked["nv"] = str(exc)
        return {}


def resolve(key):
    if key == "overlay:ac":
        return Overlay()
    if key.startswith("index:"):
        _, plan, code = key.split(":")
        return Index(plan, code)
    return next((s for s in user_extras({"vrr": key == "dx:windowed-vrr"}) if s.id == key), None)
