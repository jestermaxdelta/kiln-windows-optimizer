"""Fixed machine operations. Discovery is read-only. No action takes a caller-supplied path."""

import hashlib
import json
import re
import sys
import uuid
import winreg as reg

import psutil

import oem
from engine import Setting, _operation, execute, powershell

CC = r"SYSTEM\CurrentControlSet\Control"
SERVICES = r"SYSTEM\CurrentControlSet\Services"
POLICY = r"SOFTWARE\Policies\Microsoft\Windows"
POWER = CC + r"\Power"
MMCSS = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
DOC = "https://learn.microsoft.com/"
SERV_DOC = DOC + "windows/iot/iot-enterprise/optimize/services"
SC_DOC = DOC + "windows-server/administration/windows-commands/sc-config"
THROTTLE_DOC = DOC + "windows/client-management/mdm/policy-csp-admx-power"
CSP_DOC = DOC + "windows/client-management/mdm/policy-csp-"
FASTBOOT_DOC = (
    DOC + "windows-hardware/drivers/kernel/distinguishing-fast-startup-from-wake-from-hibernation"
)
NIC_DOC = DOC + "powershell/module/netadapter/set-netadapteradvancedproperty"
DISM_DOC = DOC + "powershell/module/dism/disable-windowsoptionalfeature"
POWER_DOC = DOC + "windows-hardware/design/device-experiences/powercfg-command-line-options"
MMA_DOC = DOC + "powershell/module/mmagent/disable-mmagent"
BCD_DOC = DOC + "windows-hardware/drivers/devtest/bcdedit--set"
REG_DOC = DOC + "windows/win32/sysinfo/registry"
DO_DOC = DOC + "windows/client-management/mdm/policy-csp-deliveryoptimization"

NEVER = frozenset(
    s.lower()
    for s in """
Audiosrv AudioEndpointBuilder wuauserv BITS AppXSVC ClipSVC LicenseManager InstallService
TokenBroker wlidsvc NlaSvc WLANSVC Wcmsvc camsvc bthserv DeviceAssociationService defragsvc
VSS NgcSvc NgcCtnrSvc FrameServer TabletInputService CaptureService WinDefend SecurityHealthService
wscsvc BFE mpssvc Appinfo EventLog Schedule CryptSvc DcomLaunch RpcSs SamSs
""".split()
)
XBOX = "Xbox sign-in, Game Pass, Minecraft, cloud saves or controllers may stop working."
SMART = "Smart-card sign-in or readers may stop working. Skip on work PCs."
SENSOR = "Rotation, brightness, presence detection or other sensor features may stop working."
# Exact SCM names. Intel and HP services outside this list are matched and judged by oem.py.
LOW = {
    "DiagTrack": "Microsoft gets less diagnostic data, so its support has less to go on.",
    "MapsBroker": "Offline maps will no longer update.",
    "PcaSvc": "Old software may lose compatibility prompts.",
    "TrkWks": "Shortcuts to moved files may break.",
    "WMPNetworkSvc": "Media Player library sharing stops.",
    "Fax": "Windows fax support stops.",
    "RetailDemo": "Retail demonstration mode stops.",
    "wisvc": "Windows Insider enrollment and preview controls may fail.",
    "PhoneSvc": "Telephony and linked-phone features may fail.",
    "WalletService": "Wallet features may fail.",
    "PushToInstall": "Remote Store installation requests may fail.",
}
VENDOR = oem.KNOWN  # Reviewed Intel and HP services: (what it does, what stops)
INDIVIDUAL = {
    **{s: XBOX for s in ("XblAuthManager", "XblGameSave", "XboxNetApiSvc", "XboxGipSvc")},
    **{s: SMART for s in ("SCardSvr", "ScDeviceEnum")},
    **{s: SENSOR for s in ("SensorDataService", "SensorService", "SensrSvc")},
    **{s: stops for s, (_, stops) in VENDOR.items()},
    "WerSvc": "Crash reports and troubleshooting information may be lost.",
    "dmwappushservice": "Device-management messages may stop. Avoid managed devices.",
    "WSearch": "Search in Explorer, Start and Outlook can become much slower.",
    "Spooler": "All printing stops, including Print to PDF.",
    "LanmanServer": "File and printer sharing stops. Check shares first.",
    "CDPSvc": "Nearby sharing and Phone Link may stop.",
    "CDPUserSvc": "Cross-device features may fail after sign-in.",
    "OneSyncSvc": "Mail, calendar and contact sync may stop.",
    "lfsvc": "Location, automatic time zone and Find my device may fail.",
    "BcastDVRUserService": "Game Bar recording may fail.",
    "NahimicService": "Sound effects and headphone processing may stop.",
    "SSDPSRV": "Network device discovery may stop.",
    "upnphost": "UPnP devices may become unavailable.",
    "fdPHost": "Network discovery may fail.",
    "FDResPub": "Other devices may no longer find this computer.",
    "icssvc": "Mobile hotspot sharing may fail.",
    "WebClient": "WebDAV folders may become inaccessible.",
    "stisvc": "Scanner and camera acquisition may fail.",
    "WiaRpc": "Scanner event notifications may fail.",
    "ShellHWDetection": "AutoPlay and hardware insertion notifications may fail.",
    "workfolderssvc": "Work Folders synchronization stops.",
    "LGHUBUpdaterService": "Logitech software and peripheral profiles may fail.",
    "RzActionSvc": "Razer peripheral actions may stop.",
}
SERVICE = {
    **LOW,
    **INDIVIDUAL,
    "SysMain": "May slow app launches and disrupt memory compression. Avoid on low RAM.",
}

FEATURE = {
    "Microsoft-Windows-Subsystem-Linux": "Linux distributions may not launch.",
    "VirtualMachinePlatform": "WSL 2 and virtualized workloads may stop.",
    "HypervisorPlatform": "Emulators and virtualization clients may stop.",
    "Client-ProjFS": "Projected file systems may fail.",
    "Windows-Identity-Foundation": "Older identity-aware applications may fail.",
    "WorkFolders-Client": "Work Folders may stop syncing.",
    "TIFFIFilter": "Search inside TIFF documents may fail.",
    "TelnetClient": "Telnet commands become unavailable.",
    "TFTP": "TFTP transfers become unavailable.",
    "SimpleTCP": "Legacy TCP services stop.",
    "MSRDC-Infrastructure": "Remote differential compression clients may fail.",
    "Printing-XPSServices-Features": "Print to XPS becomes unavailable.",
    "MediaPlayback": "Windows media playback features may stop.",
}
for prefix, names, cost in [
    (
        "IIS-",
        """ApplicationDevelopment ApplicationInit ASP ASPNET ASPNET45 BasicAuthentication CGI
    CommonHttpFeatures CustomLogging DefaultDocument DirectoryBrowsing FTPExtensibility FTPServer FTPSvc
    HealthAndDiagnostics HostableWebCore HttpCompressionDynamic HttpCompressionStatic HttpErrors HttpLogging
    HttpRedirect HttpTracing IIS6ManagementCompatibility IISCertificateMappingAuthentication
    ISAPIExtensions ISAPIFilter LegacyScripts LegacySnapIn LoggingLibraries ManagementConsole
    ManagementScriptingTools ManagementService Metabase NetFxExtensibility NetFxExtensibility45
    Performance RequestMonitor ServerSideIncludes StaticContent WebDAV WebServer WebServerManagementTools
    WebServerRole WebSockets WMICompatibility""",
        "Sites, local development or IIS management may fail.",
    ),
    (
        "WAS-",
        "ConfigurationAPI NetFxEnvironment ProcessModel WindowsActivationService",
        "Service activation or IIS workloads may fail.",
    ),
    (
        "WCF-",
        "HTTP-Activation HTTP-Activation45 MSMQ-Activation45 NonHTTP-Activation Pipe-Activation45 TCP-Activation45",
        "Applications using WCF activation may fail.",
    ),
]:
    FEATURE.update({prefix + name: cost for name in names.split()})

# Keep historic IDs resolvable for undo. Only independent leaf features are offered.
LEAVES = {
    "TelnetClient",
    "TFTP",
    "SimpleTCP",
    "TIFFIFilter",
    "Client-ProjFS",
    "MSRDC-Infrastructure",
    "Windows-Identity-Foundation",
    "WorkFolders-Client",
    "Printing-XPSServices-Features",
}
USER_TEMPLATES = {"CDPUserSvc", "OneSyncSvc", "BcastDVRUserService"}

BUFFERS = {"*ReceiveBuffers", "*TransmitBuffers"}
NIC = {
    k: "Power draw may rise. Test link stability."
    for k in """
*DeviceSleepOnDisconnect *EEE *EnableDynamicPowerGating *SelectiveSuspend AllowAllSpeedsLPLU
AutoPowerSaveModeEnabled EeePhyEnable EnableAspm EnableD0PHYFlexibleSpeed EnableD3ColdInS0
EnableGreenEthernet EnablePHYFlexibleSpeed EnablePowerManagement EnableSavePowerNow
GigaLite PowerSavingMode ReduceSpeedOnPowerDown SavePowerNowEnabled
""".split()
}
NIC.update(
    {
        k: "Remote wake or connected standby may stop working."
        for k in """
*ModernStandbyWoLMagicPacket *WakeOnMagicPacket *WakeOnPattern EnablePHYWakeUp EnablePME
ForceWakeFromMagicPacketOnModernStandby S5WakeOnLan WakeFromS5 WakeOnLink
""".split()
    }
)
NIC.update(
    {
        k: "More CPU use and lower throughput. Test one at a time."
        for k in """
*InterruptModeration *RSS *LsoV2IPv4 *LsoV2IPv6 *TCPChecksumOffloadIPv4 *TCPChecksumOffloadIPv6
*UDPChecksumOffloadIPv4 *UDPChecksumOffloadIPv6 *IPChecksumOffloadIPv4
""".split()
    }
)
NIC.update({k: "Uses more memory and may increase latency." for k in BUFFERS})


def dword(path, name):
    try:
        with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, path, 0, reg.KEY_READ | reg.KEY_WOW64_64KEY) as h:
            value, kind = reg.QueryValueEx(h, name)
            if kind != reg.REG_DWORD:
                raise ValueError("Unexpected registry type.")
            return value
    except FileNotFoundError:
        return None


def service_allowed(name, *, off=False):
    """Refuse everything that is neither reviewed here nor an Intel or HP service at this moment."""
    if name.lower() in NEVER:
        raise ValueError("Service not permitted.")
    if name not in SERVICE or off and name in VENDOR:
        oem.check(name, off=off)


def service_state(name):
    service_allowed(name)
    path = SERVICES + "\\" + name
    start = dword(path, "Start")
    if start not in (2, 3, 4) or not ((dword(path, "Type") or 0) & 48):
        raise ValueError("Missing service or unsupported start type.")
    delay = dword(path, "DelayedAutoStart")
    if delay not in (None, 0, 1):
        raise ValueError("Unknown delayed start state.")
    return [start, delay]


def service_change(name, value):
    service_allowed(name, off=value[0] == 4)
    mode = {2: "delayed-auto" if value[1] else "auto", 3: "demand", 4: "disabled"}[value[0]]
    execute("sc.exe", "config", name, "start=", mode)
    # SCM may encode ordinary automatic as either absent or zero.
    if service_state(name)[1] != value[1]:
        write_dword((SERVICES + "\\" + name, "DelayedAutoStart"), value[1])


def write_dword(where, value):
    key, name = where
    with reg.CreateKeyEx(
        reg.HKEY_LOCAL_MACHINE, key, 0, reg.KEY_SET_VALUE | reg.KEY_WOW64_64KEY
    ) as handle:
        if value is None:
            reg.DeleteValue(handle, name)
        else:
            reg.SetValueEx(handle, name, 0, reg.REG_DWORD, value)


def ps(code, timeout=45):
    return json.loads(
        powershell(
            "$ProgressPreference='SilentlyContinue'; "
            + code.strip()
            + " | ConvertTo-Json -Depth 5 -Compress",
            timeout,
        )
    )


def nic_data():
    return ps(r"""
$a = @(Get-NetAdapter -Physical | Where-Object Status -in 'Up','Disconnected')
$result = foreach ($n in $a) {
  $name = [System.Management.Automation.WildcardPattern]::Escape($n.Name)
  foreach ($p in (Get-NetAdapterAdvancedProperty -Name $name -AllProperties)) {
    if ($p.Name -ne $n.Name -or $p.RegistryValue.Count -ne 1) {continue}
    [pscustomobject]@{guid=$n.InterfaceGuid; name=$n.Name; key=$p.RegistryKeyword;
      version=$n.DriverVersion; pnp=$n.PnPDeviceID; type=$p.RegistryDataType;
      value=$p.RegistryValue[0]; choices=$p.ValidRegistryValues; labels=$p.ValidDisplayValues;
      low=$p.NumericParameterMinValue; high=$p.NumericParameterMaxValue; step=$p.NumericParameterStepValue;
      wired=($n.MediaType -eq '802.3'); speed=$n.ReceiveLinkSpeed}
  }
}
[pscustomobject]@{items=@($result)}
""")["items"]


def nic_values(p, *, restoring=False, original=None):
    key = p["key"]
    if key not in NIC or not re.fullmatch(r"\d+", str(p["value"])):
        raise ValueError("Unrecognized adapter value.")
    current = int(p["value"])
    if str(current) != str(p["value"]) or str(p.get("type", "1")) != "1":
        raise ValueError("Unrecognized driver encoding.")
    if not key.startswith("*"):
        mapping = dict(zip(map(str, p.get("choices") or []), p.get("labels") or []))
        if str(mapping.get("0")).lower() not in ("disabled", "off", "no"):
            raise ValueError("No driver confirmation that zero means disabled.")
    choices = {int(x) for x in p.get("choices") or [] if str(x).isdigit()}
    if not restoring and key == "*RSS" and not (p.get("wired") and 0 < (p.get("speed") or 0) <= 10**9):
        raise ValueError("RSS experiment requires a wired link at 1 Gbps or below.")
    if key in BUFFERS:
        if choices:
            target = max(choices)
        else:
            lo, hi, step = (int(p[k]) for k in ("low", "high", "step"))
            if not 0 <= lo <= hi <= 0x7FFFFFFF or step < 1:
                raise ValueError("Missing driver range.")
            choices = range(lo, hi + 1, step)
            target = choices[-1]
    else:
        target = 0
    if original is not None and original not in choices:
        raise ValueError("Driver no longer supports the original adapter value.")
    if current not in choices or target not in choices:
        raise ValueError("Driver does not advertise this transition.")
    return current, target


def nic_identity(p):
    if not p.get("pnp"):
        raise ValueError("Missing adapter identity.")
    return str(uuid.UUID(p["guid"])), p["key"], str(p["pnp"]).casefold()


def nic_change(where, value, expected):
    guid, key, _ = where
    if key not in NIC or type(value) is not int or type(expected) is not int:
        raise ValueError("Unknown adapter transition.")
    powershell(rf"""
$n=@(Get-NetAdapter -Physical | Where-Object {{([guid]$_.InterfaceGuid).ToString('D') -eq '{uuid.UUID(guid)}'}})
if ($n.Count -ne 1 -or $n[0].Status -notin 'Up','Disconnected') {{throw 'Adapter changed'}}
$name=[System.Management.Automation.WildcardPattern]::Escape($n[0].Name)
$p=@(Get-NetAdapterAdvancedProperty -Name $name -AllProperties | Where-Object {{$_.RegistryKeyword -eq '{key}' -and $_.Name -eq $n[0].Name}})
if ($p.Count -ne 1 -or $p[0].RegistryValue[0] -ne '{expected}') {{throw 'Property changed'}}
$p[0] | Set-NetAdapterAdvancedProperty -RegistryValue '{value}' -NoRestart -Confirm:$false
""")


def boot_state():
    # No BCD write with encrypted disks, pending encryption, Secure Boot or unknown status.
    return ps(r"""
$v=@(Get-BitLockerVolume)
if (!$v.Count -or @($v | Where-Object {$_.VolumeStatus -ne 'FullyDecrypted' -or $_.ProtectionStatus -ne 'Off'}).Count) {throw 'Encryption status blocks this experiment'}
if (Confirm-SecureBootUEFI) {throw 'Secure Boot is enabled'}
$store=Invoke-CimMethod -Namespace root/wmi -ClassName BcdStore -MethodName OpenStore -Arguments @{File=''}
if (!$store.ReturnValue) {throw 'Cannot open BCD'}
$loader=Invoke-CimMethod -InputObject $store.Store -MethodName OpenObject -Arguments @{Id='{fa926493-6f1c-4193-a414-58f0b2456d1e}'}
if (!$loader.ReturnValue) {throw 'No current boot entry'}
$all=Invoke-CimMethod -InputObject $loader.Object -MethodName EnumerateElements
if (!$all.ReturnValue) {throw 'Cannot enumerate boot entry'}
$e=@($all.Elements | Where-Object Type -eq 0x260000A5)
if (!$loader.Object.Id -or $e.Count -gt 1 -or ($e.Count -and $e[0].Boolean -isnot [bool])) {throw 'Unknown boot setting'}
[pscustomobject]@{id=$loader.Object.Id; value=$(if ($e.Count) {[bool]$e[0].Boolean} else {$null})}
""")


def feature_state(name):
    state = ps(f"(Get-WindowsOptionalFeature -Online -FeatureName '{name}').State.ToString()")
    if state not in ("Enabled", "Disabled", "DisablePending", "EnablePending"):
        raise ValueError("Missing feature payload or unsupported state.")
    return state


def hibernation():
    enabled = dword(POWER, "HibernateEnabled")
    if enabled == 0:
        return None
    from power_tuning import _capabilities

    # winnt.h HIBERFILE_TYPE_* refers to the live SYSTEM_POWER_CAPABILITIES field.
    caps = _capabilities()
    kind, percent = caps.hiber_type, dword(POWER, "HiberFileSizePercent")
    if (
        enabled != 1
        or not caps.hiber_file
        or kind not in (1, 2)
        or percent is None
        or not 0 <= percent <= 100
    ):
        raise ValueError("Unknown hibernation configuration.")
    if kind == 1 and percent or kind == 2 and 0 < percent < 40:
        raise ValueError("Cannot reproduce this custom file size.")
    return [kind, percent]


def memory_state():
    return ps("Get-MMAgent | Select-Object MemoryCompression,PageCombining")


def tcp_state():
    t = ps(
        "Get-NetTCPSetting -SettingName Internet | Select-Object @{n='level';e={\"$($_.AutoTuningLevelLocal)\"}},@{n='policy';e={\"$($_.AutoTuningLevelGroupPolicy)\"}}"
    )
    if t["policy"] != "NotConfigured" or t["level"] not in ("Normal", "Restricted"):
        raise ValueError("Managed or unsupported TCP profile.")
    return t["level"]


class Machine(Setting):
    def __init__(
        self,
        mode,
        key,
        where,
        target,
        title,
        cost,
        tier="experimental",
        doc=REG_DOC,
        gate=None,
        activation="reboot",
        impact=1,
        evidence="",
    ):
        super().__init__(
            f"{mode}:{key}",
            "System",
            title,
            cost,
            mode,
            "settings",
            mode,
            where,
            target,
            cost,
            tier,
            "machine",
            activation,
            cost,
            (evidence or ("mechanism" if doc != REG_DOC else "unproven"), doc),
            gate,
            impact,
        )

    def location(self):
        return self.id

    def describe(self, value):
        if self.mode == "service":
            return {2: "Delayed automatic" if value[1] else "Automatic", 3: "Manual", 4: "Disabled"}[
                value[0]
            ]
        if self.mode == "hibernate":
            return "Off" if value is None else ("Full" if value[0] == 2 else "Reduced")
        return "Unset" if value is None else str(value)

    def read(self):
        w = self.where
        if self.mode == "hklm":
            if hasattr(self, "device_instance"):
                device = r"SYSTEM\CurrentControlSet\Enum" + "\\" + self.device_instance
                with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, device) as sub:
                    linked = reg.QueryValueEx(sub, "Driver")[0]
                if not w[0].casefold().endswith(("\\class\\" + linked).casefold()):
                    raise ValueError("The display device moved. Rescan before changing it.")
                if not self.recovering:
                    with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, w[0]) as sub:
                        if reg.QueryValueEx(sub, "DriverVersion")[0] != self.driver:
                            raise ValueError("The display driver changed since review.")
            return dword(*w)
        if self.mode == "service":
            return service_state(w)
        if self.mode == "mma":
            return memory_state()[w]
        if self.mode == "feature":
            return feature_state(w)
        if self.mode == "nic":
            rows = [p for p in nic_data() if nic_identity(p) == w]
            restoring = getattr(self, "recovering", False)
            if len(rows) != 1 or not restoring and str(rows[0]["version"]) != self.driver:
                raise ValueError("Adapter or driver changed.")
            current, target = nic_values(rows[0], restoring=restoring)
            if not restoring and target != self.target:
                raise ValueError("Supported range changed.")
            return current
        if self.mode == "hibernate":
            return hibernation()
        if self.mode == "bcd":
            state = boot_state()
            if state["id"] != w:
                raise ValueError("Boot entry changed.")
            return state["value"]
        if self.mode == "tcp":
            return tcp_state()
        if self.mode == "ntfs":
            value = dword(CC + r"\FileSystem", "NtfsDisableLastAccessUpdate")
            if value is None or value & 0x7FFFFFFC:
                raise ValueError("Unknown NTFS policy.")
            return value & 3
        raise ValueError("Unknown machine operation.")

    def wanted(self, before):
        if self.mode == "service" and before[0] == 4:
            return before
        if self.mode == "feature" and before != "Enabled":
            raise ValueError("Only enabled features can be disabled.")
        if self.id == "hklm:repair-paging" and before != 1:
            raise ValueError("No explicit kernel paging override to repair.")
        if self.id == "hklm:prefer4" and before not in (None, 0, 32):
            raise ValueError("Preserve existing IPv6 policy.")
        if self.id == "hklm:split" and before and before >= self.target:
            return before
        if self.mode == "ntfs" and before in (1, 3):
            return before
        return self.target

    def verify(self, value):
        if self.mode == "feature":
            observed = self.read()
            if observed == {"Enabled": "EnablePending", "Disabled": "DisablePending"}.get(value):
                return "restart pending"
            if observed == value:
                # DISM can report a final state even when servicing still needs a restart.
                return "restart pending" if getattr(self, "_restart_for", None) == value else "effective"
            raise ValueError("Windows did not confirm the feature change.")
        return super().verify(value)

    def intermediate(self, source, destination):
        if self.mode == "service":
            # SCM can leave the old flag or normalize it before the registry step.
            states = [[destination[0], x] for x in (None, 0, source[1])]
        elif self.mode == "hibernate" and destination:
            # /on can recreate a system-managed file before /size and /type.
            states = [[1, 0], [2, 0], [2, 40]]
        else:
            states = []
        return [state for state in states if state != destination]

    def write_checked(self, value, expected):
        from elevation import authorized

        row = _operation.get() or {}
        retry = (
            row.get("id") == self.id
            and row.get("before") == value
            and expected in row.get("intermediate", ())
        )
        pending = self.mode == "feature" and expected == "DisablePending" and value == "Enabled"
        if not authorized() or not (self.target in (value, expected) or retry or pending):
            raise PermissionError("Use the approved administrator batch.")
        if self.read() != expected:
            raise ValueError("Machine state changed during review.")
        w = self.where
        if self.mode == "hklm":
            write_dword(w, value)
        elif self.mode == "service":
            service_change(w, value)
        elif self.mode == "mma":
            verb = "Enable" if value else "Disable"
            powershell(f"{verb}-MMAgent -{w}")
        elif self.mode == "feature":
            verb = {"Enabled": "Enable", "Disabled": "Disable"}[value]
            restart = powershell(
                "$ProgressPreference='SilentlyContinue'; "
                f"$result={verb}-WindowsOptionalFeature -Online -FeatureName '{w}' -NoRestart -WarningAction SilentlyContinue; "
                "if ($null -eq $result.RestartNeeded) {throw 'Missing servicing result'}; "
                "Write-Output ('KilnRestart=' + [int][bool]$result.RestartNeeded)",
                300,
            )
            flags = [line for line in restart.splitlines() if line.startswith("KilnRestart=")]
            if flags not in (["KilnRestart=1"], ["KilnRestart=0"]):
                raise ValueError("Windows did not confirm the restart requirement.")
            self._restart_for = value if flags == ["KilnRestart=1"] else None
        elif self.mode == "nic":
            if getattr(self, "recovering", False):
                rows = [p for p in nic_data() if nic_identity(p) == w]
                if len(rows) != 1 or nic_values(rows[0], restoring=True, original=value)[0] != expected:
                    raise ValueError("Adapter changed during restore.")
            nic_change(w, value, expected)
        elif self.mode == "hibernate":
            if value and (value[0] not in (1, 2) or value[0] == 1 and value[1]):
                raise ValueError("Unknown hibernation file type.")
            execute("powercfg.exe", "/hibernate", "on" if value else "off")
            if value:
                if value[0] == 1:
                    execute("powercfg.exe", "/hibernate", "/size", "0")
                execute("powercfg.exe", "/hibernate", "/type", "full" if value[0] == 2 else "reduced")
                if value[0] == 2:
                    execute("powercfg.exe", "/hibernate", "/size", str(value[1]))
        elif self.mode == "bcd":
            args = (
                ["/deletevalue", "{current}", "disabledynamictick"]
                if value is None
                else ["/set", "{current}", "disabledynamictick", "yes" if value else "no"]
            )
            execute("bcdedit.exe", *args)
        elif self.mode == "tcp":
            if value not in ("Normal", "Restricted"):
                raise ValueError("Unsupported TCP value.")
            powershell(
                f"Set-NetTCPSetting -SettingName Internet -AutoTuningLevelLocal {value} -Confirm:$false"
            )
        elif self.mode == "ntfs":
            execute("fsutil.exe", "behavior", "set", "disablelastaccess", str(value))
        else:
            raise ValueError("Unknown operation.")

    def write(self, value):
        raise PermissionError("Use the approved administrator batch.")


def capabilities():
    battery = psutil.sensors_battery()
    ram = psutil.virtual_memory().total
    cpu = ""
    with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
        cpu = reg.QueryValueEx(k, "ProcessorNameString")[0]
    return dict(
        build=sys.getwindowsversion().build,
        client=sys.getwindowsversion().product_type == 1,
        ram=ram,
        small=ram <= 8 * 2**30,
        desktop=battery is None,
        ac=battery is None or battery.power_plugged is True,
        x3d="X3D" in cpu.upper(),
    )


def registry_items(pc):
    def item(
        key, path, name, target, title, cost, tier="experimental", doc=REG_DOC, gate=None, evidence=""
    ):
        return Machine(
            "hklm", key, (path, name), target, title, cost, tier, doc, gate, evidence=evidence
        )

    yield item(
        "fastboot",
        CC + r"\Session Manager\Power",
        "HiberbootEnabled",
        0,
        "Turn off Fast Startup",
        "Full shutdown may resolve driver problems but slow boot.",
        doc=FASTBOOT_DOC,
    )
    yield item(
        "repair-paging",
        CC + r"\Session Manager\Memory Management",
        "DisablePagingExecutive",
        0,
        "Allow Windows to page idle kernel code again",
        "Removes a diagnostic override after reboot. Keep it for specialised tracing.",
        "core",
        DOC + "windows-hardware/test/wpt/wpr-command-line-options",
        lambda p: p["small"] and p.get("client") is True and p.get("managed") is False,
    )
    yield item(
        "executive",
        CC + r"\Session Manager\Memory Management",
        "DisablePagingExecutive",
        1,
        "Keep pageable kernel code resident",
        "Consumes RAM. No FPS gain measured.",
        "manual",
        gate=lambda p: p["ram"] >= 15 * 2**30,
    )
    yield item(
        "timer",
        CC + r"\Session Manager\kernel",
        "GlobalTimerResolutionRequests",
        1,
        "Allow system-wide timer requests",
        "Can raise idle CPU use and battery drain.",
        gate=lambda p: p["build"] >= 22000,
    )
    yield item(
        "prefer4",
        SERVICES + r"\Tcpip6\Parameters",
        "DisabledComponents",
        32,
        "Prefer IPv4",
        "For broken IPv6 routes only. IPv6 stays enabled.",
        doc=DOC + "troubleshoot/windows-server/networking/configure-ipv6-in-windows",
    )
    yield item(
        "split",
        CC,
        "SvcHostSplitThresholdInKB",
        8 * 1024**2 + 1024,
        "Group more Windows services",
        "May save memory. A failed host can affect more services.",
        "experimental",
        DOC + "windows/application-management/svchost-service-refactoring",
        lambda p: p["small"],
    )
    yield item(
        "power",
        POWER + r"\PowerThrottling",
        "PowerThrottlingOff",
        1,
        "Disable background power throttling",
        # Boost asks for efficiency mode, which Microsoft calls power throttling too. Never a preset.
        "Can cancel the efficiency mode Game Boost uses. More heat and competition for CPU time.",
        doc=THROTTLE_DOC,
        evidence="unproven",
    )
    yield item(
        "presence",
        POWER + r"\PowerThrottling",
        "DisableUserPresenceQos",
        1,
        "Keep performance when idle",
        "Useful for unattended benchmarks. Higher idle power.",
        doc=DOC + "windows/win32/procthread/quality-of-service",
    )
    yield item(
        "mmcss",
        MMCSS,
        "SystemResponsiveness",
        10,
        "Change the MMCSS background share",
        "Background audio and other work may suffer.",
        doc=DOC + "windows/win32/procthread/multimedia-class-scheduler-service",
    )
    yield item(
        "throttle",
        MMCSS,
        "NetworkThrottlingIndex",
        0xFFFFFFFF,
        "Test unrestricted multimedia network processing",
        "May increase CPU load or audio glitches.",
    )
    yield item(
        "mpo",
        CC + r"\GraphicsDrivers",
        "DisableOverlays",
        1,
        "Test disabling display overlays",
        "For mixed-refresh flicker only. Driver support varies and power draw can rise.",
    )
    yield item(
        "hags",
        CC + r"\GraphicsDrivers",
        "HwSchMode",
        2,
        "Request hardware GPU scheduling",
        "Driver dependent. Revert if frame pacing worsens.",
        gate=lambda p: p.get("hags_supported"),
    )
    yield item(
        "maintenance",
        r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Schedule\Maintenance",
        "MaintenanceDisabled",
        1,
        "Test disabling automatic maintenance",
        "May defer important maintenance. No measured gain.",
        "manual",
    )
    yield item(
        "telemetry",
        POLICY + r"\DataCollection",
        "AllowTelemetry",
        1,
        "Request required diagnostics only",
        "Reduces optional diagnostics. No performance claim.",
        "manual",
        CSP_DOC + "system#allowtelemetry",
        evidence="documented feature",
    )
    yield item(
        "report",
        POLICY + r"\Windows Error Reporting",
        "Disabled",
        1,
        "Disable Windows error reporting",
        "Fewer crash diagnostics. No performance claim.",
        "manual",
        CSP_DOC + "errorreporting",
        evidence="documented feature",
    )
    yield item(
        "background",
        POLICY + r"\AppPrivacy",
        "LetAppsRunInBackground",
        2,
        "Block background Store apps",
        "Mail, notifications and sync may stop.",
        "manual",
        CSP_DOC + "privacy#letappsruninbackground",
        evidence="documented feature",
    )
    for name, target, label in [
        ("DODownloadMode", 0, "Disable update peer sharing"),
        ("DOPercentageMaxBackgroundBandwidth", 25, "Limit background updates to 25%"),
    ]:
        yield item(
            name,
            POLICY + r"\DeliveryOptimization",
            name,
            target,
            label,
            "Updates may take longer. Only for congested connections.",
            "experimental",
            DO_DOC,
            lambda p: p.get("slow_link") is True,
        )


def display_items(pc, *, restoring=False):
    if not restoring and not pc["desktop"]:
        return
    parent = CC + r"\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, parent) as key:
        for i in range(reg.QueryInfoKey(key)[0]):
            slot = reg.EnumKey(key, i)
            if slot not in pc.get("display_slots", ()) or not re.fullmatch(r"[0-9]{4}", slot):
                continue
            path = parent + "\\" + slot
            with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, path) as sub:
                try:
                    hw = reg.QueryValueEx(sub, "MatchingDeviceId")[0].lower()
                    version = reg.QueryValueEx(sub, "DriverVersion")[0]
                except FileNotFoundError:
                    continue
            instance = pc.get("display_instances", {}).get(slot)
            if not instance:
                continue
            token = hashlib.sha256(f"{hw}/{instance.casefold()}".encode()).hexdigest()[:24]
            if hw.startswith(r"pci\ven_10de&"):
                item = Machine(
                    "hklm",
                    "pstate-" + token,
                    (path, "DisableDynamicPstate"),
                    1,
                    "Test fixed NVIDIA performance state",
                    "Undocumented. May raise power and heat continuously.",
                    "manual",
                )
            elif hw.startswith(r"pci\ven_1002&"):
                item = Machine(
                    "hklm",
                    "ulps-" + token,
                    (path, "EnableUlps"),
                    0,
                    "Test disabling AMD ultra-low power",
                    "Undocumented. May raise idle power.",
                    "manual",
                )
            else:
                continue
            item.device_instance = instance
            item.driver = version
            item.recovering = restoring
            yield item


def discover(pc, blocked, *, privileged=False, restoring=False, requested=None):
    """Yield settings with a single discovery snapshot. The writer always reads again."""

    def needs(mode):
        return requested is None or any(key.startswith(mode + ":") for key in requested)

    def emit(item, before=...):
        if requested is not None and item.id not in requested:
            return
        try:
            if not restoring and not item.applies(pc):
                raise ValueError("Requires confirmed hardware or workload support.")
            if before is ...:
                before = item.read()
            if (
                not restoring
                and item.mode == "service"
                and item.tier == "max"
                and before[0] not in (2, 4)
            ):
                item.tier = "experimental"
            if not restoring and item.mode == "hklm":
                if item.where[0].startswith(POLICY) and (pc.get("managed", True) or before is not None):
                    raise ValueError("Existing policy or management status prevents edits.")
                if item.id == "hklm:hags" and before != 1:
                    raise ValueError("Leave default hardware scheduling alone.")
            item.observed = before
            yield item
        except Exception as exc:
            blocked[item.id] = str(exc)

    for item in registry_items(pc):
        yield from emit(item)
    try:
        for item in display_items(pc, restoring=restoring) if needs("hklm") else ():
            yield from emit(item)
    except OSError as exc:
        blocked["display"] = str(exc)
    try:
        services = {s.name().lower(): s for s in psutil.win_service_iter()} if needs("service") else {}
        for svc in oem.scan({s.name(): s.display_name() or s.name() for s in services.values()}):
            if svc.name.lower() in NEVER:
                continue
            if svc.reason and not restoring:
                blocked[svc.id] = "Kiln leaves this service on. " + svc.reason
                pc.setdefault("locked_services", {})[svc.id] = svc
                continue
            item = Machine(
                "service",
                svc.id.partition(":")[2],
                svc.name,
                [4, None],
                "Disable " + svc.display,
                VENDOR[svc.name][1] if svc.known else f"{oem.UNKNOWN}. {oem.RISK}",
                "manual",
                SC_DOC,
                evidence="unproven",
            )
            item.about = svc.about
            yield from emit(item)
        for name, cost in SERVICE.items():
            if name in USER_TEMPLATES:
                if any(key.startswith(name.lower() + "_") for key in services):
                    blocked["service:" + name] = (
                        "Per-user service. Review the owning app instead of editing a temporary instance."
                    )
                continue
            if name == "TrkWks" and name.lower() in services and not restoring:
                blocked["service:TrkWks"] = (
                    "Exact delayed-start restore requires registry writes that administrators may lack."
                )
                continue
            svc = services.get(name.lower())
            if not svc:
                if name in VENDOR or name.startswith(("Xbox", "Xbl")):
                    blocked["service:" + name] = "Not installed. " + cost
                continue
            if name in VENDOR:
                continue  # Handled above, together with the other Intel and HP services
            tier = "max" if name in LOW else "manual"
            if name == "SysMain":
                tier = "experimental"
                if not restoring and pc["small"] and not pc.get("sysmain_busy_hdd"):
                    blocked["service:SysMain"] = "Keep on for low memory unless busy on a hard drive."
                    continue
            yield from emit(
                Machine(
                    "service",
                    name,
                    name,
                    [4, None],
                    "Disable " + svc.display_name(),
                    cost + " Changes next start only. No FPS gain measured.",
                    tier,
                    SERV_DOC,
                )
            )
    except (OSError, psutil.Error) as exc:
        blocked["services"] = str(exc)
    try:
        for prop in nic_data() if needs("nic") else ():
            key = prop["key"]
            if key not in NIC:
                continue
            try:
                guid, _, instance = identity = nic_identity(prop)
            except (KeyError, ValueError) as exc:
                blocked["nic:" + key] = str(exc)
                continue
            token = hashlib.sha256(f"{guid}/{instance}".encode()).hexdigest()[:20]
            try:
                current, target = nic_values(prop, restoring=restoring)
            except (TypeError, ValueError) as exc:
                blocked[f"nic:{token}:{key}"] = str(exc)
                continue
            label = "Maximize " if key in BUFFERS else "Disable "
            adapter = Machine(
                "nic",
                token + ":" + key,
                identity,
                target,
                label + key.lstrip("*") + " on " + prop["name"],
                NIC[key],
                "experimental",
                NIC_DOC,
            )
            adapter.driver = str(prop["version"])
            adapter.recovering = restoring
            yield from emit(adapter, current)
    except Exception as exc:
        blocked["nic"] = str(exc)
    yield from emit(
        Machine(
            "hibernate",
            "off",
            "hibernate",
            None,
            "Disable hibernation",
            "Also disables hybrid sleep and Fast Startup. Save work before shutdown.",
            "manual",
            POWER_DOC,
        )
    )
    yield from emit(
        Machine(
            "ntfs",
            "lastaccess",
            "lastaccess",
            1,
            "Disable NTFS access timestamps",
            "May affect backup and archival tools.",
            "experimental",
            DOC + "windows-server/administration/windows-commands/fsutil-behavior",
        )
    )
    if not pc.get("managed", True) or restoring:
        yield from emit(
            Machine(
                "tcp",
                "restricted",
                "Internet",
                "Restricted",
                "Restrict TCP window growth",
                "Can sharply reduce downloads. Try router queue management first.",
                "experimental",
                DOC + "powershell/module/nettcpip/set-nettcpsetting",
                activation="reconnect",
            )
        )
    if not privileged:
        blocked.update(
            {
                "feature": "Administrator scan required for enabled Windows features.",
                "mma:MemoryCompression": f"Administrator scan required. Disabling compression can slow low-memory PCs. RAM {pc['ram'] / 2**30:.1f} GiB.",
                "mma:PageCombining": "Administrator scan required.",
                "bcd": "Administrator scan required to check boot protection.",
            }
        )
        return
    if needs("mma"):
        try:
            memory = memory_state()
            for name in ("MemoryCompression", "PageCombining"):
                if type(memory[name]) is bool:
                    yield from emit(
                        Machine(
                            "mma",
                            name,
                            name,
                            False,
                            "Disable " + name,
                            f"Can slow low-memory PCs. Installed usable RAM {pc['ram'] / 2**30:.1f} GiB.",
                            "manual" if name == "MemoryCompression" else "experimental",
                            MMA_DOC,
                        ),
                        memory[name],
                    )
        except Exception as exc:
            blocked["mma"] = str(exc)
    if needs("feature"):
        try:
            # Manual apply/undo needs one allowlisted name. Full DISM enumeration
            # can take over a minute on every helper launch on Server.
            query = "Get-WindowsOptionalFeature -Online"
            if requested is not None:
                names = [name for name in FEATURE if "feature:" + name in requested]
                if not names:
                    raise ValueError("Unknown Windows feature.")
                if len(names) == 1:
                    query += " -FeatureName '" + names[0] + "'"
            states = ps(
                "[pscustomobject]@{items=@("
                + query
                + " | Select-Object FeatureName,@{n='state';e={$_.State.ToString()}})}",
                120,
            )
            for feature in states["items"]:
                name = feature["FeatureName"]
                # Server 2025 returns Disabled with RestartNeeded=True, then refuses
                # both PowerShell and DISM undo (ERROR_NOT_SUPPORTED) until reboot.
                if (
                    not restoring
                    and name == "Client-ProjFS"
                    and pc.get("client") is False
                    and pc["build"] >= 26100
                ):
                    blocked["feature:" + name] = (
                        "Windows Server can refuse to restore Projected File System before a restart."
                    )
                    continue
                if (
                    not restoring
                    and name in FEATURE
                    and name not in LEAVES
                    and feature["state"] == "Enabled"
                ):
                    blocked["feature:" + name] = "Dependencies cannot be restored individually."
                if name in FEATURE and (restoring or name in LEAVES and feature["state"] == "Enabled"):
                    yield from emit(
                        Machine(
                            "feature",
                            name,
                            name,
                            "Disabled",
                            "Disable " + name,
                            FEATURE[name] + " Check dependencies before proceeding.",
                            "manual",
                            DISM_DOC,
                        ),
                        feature["state"],
                    )
        except Exception as exc:
            blocked["feature"] = str(exc)
    if needs("bcd") and (restoring or pc["desktop"]):
        try:
            boot = boot_state()
            key = hashlib.sha256(boot["id"].encode()).hexdigest()[:24]
            yield from emit(
                Machine(
                    "bcd",
                    key,
                    boot["id"],
                    True,
                    "Disable dynamic tick",
                    "More idle power. No gain measured. Enabling BitLocker or Secure Boot later blocks undo.",
                    "manual",
                    BCD_DOC,
                ),
                boot["value"],
            )
        except Exception as exc:
            blocked["bcd"] = str(exc)
