"""Fixed-target resolver comparison, link telemetry and IPv4-only DNS settings."""

import base64
import concurrent.futures
import ctypes as c
import ipaddress
import json
import math
import random
import re
import statistics
import time
import uuid
from datetime import datetime

import dns.exception
import dns.message
import dns.query
import dns.rcode
import dns.rdatatype

from engine import SYSTEM, Setting, powershell

PAIRS = {
    "Cloudflare": ["1.1.1.1", "1.0.0.1"],
    "Google": ["8.8.8.8", "8.8.4.4"],
    "Quad9": ["9.9.9.9", "149.112.112.112"],
}
NAMES = (
    "example.com",
    "www.microsoft.com",
    "www.wikipedia.org",
    "www.github.com",
    "www.nvidia.com",
    "www.amd.com",
    "www.python.org",
    "www.mozilla.org",
    "www.apple.com",
    "www.bing.com",
    "www.spotify.com",
    "discord.com",
)
SNAPSHOT = r"""
$a=Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -PolicyStore ActiveStore |
 Where-Object {$_.State -ne 'Dead'} | Sort-Object { $_.RouteMetric+$_.InterfaceMetric } | Select-Object -First 1
if (!$a) {throw 'No default IPv4 route.'}
$nic=Get-NetAdapter -InterfaceIndex $a.InterfaceIndex
$idx=$nic.ifIndex
$ip=Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 |
 Where-Object {$_.AddressState -eq 'Preferred' -and !$_.SkipAsSource} | Select-Object -First 1
$servers=Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv4
$path='HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\'+$nic.InterfaceGuid
$manual=(Get-ItemProperty -LiteralPath $path).NameServer
$tcp=Get-NetTCPSetting -SettingName Internet -ErrorAction SilentlyContinue
$rss=Get-NetOffloadGlobalSetting -ErrorAction SilentlyContinue
$stats=$nic | Get-NetAdapterStatistics -ErrorAction SilentlyContinue
$managed=(Get-CimInstance Win32_ComputerSystem).PartOfDomain -or @(Get-DnsClientNrptPolicy -Effective).Count -gt 0
[ordered]@{name=$nic.Name; guid=$nic.InterfaceGuid; address=$ip.IPAddress; gateway=$a.NextHop;
 rss="$($rss.ReceiveSideScaling)";tcp="$($tcp.AutoTuningLevelLocal)";policy="$($tcp.AutoTuningLevelGroupPolicy)"
 speed=$nic.LinkSpeed; description=$nic.InterfaceDescription; servers=@($servers.ServerAddresses);
 manual="$manual"; physical=[bool]$nic.HardwareInterface; managed=[bool]$managed
 mtu=(Get-NetIPInterface -InterfaceIndex $idx -AddressFamily IPv4).NlMtu
 errors=($stats.ReceivedPacketErrors+$stats.OutboundPacketErrors)
 drops=($stats.ReceivedDiscardedPackets+$stats.OutboundDiscardedPackets)
} | ConvertTo-Json -Compress
"""


def ipv4(value):
    addr = ipaddress.IPv4Address(value)
    if addr.is_unspecified or addr.is_multicast or addr.is_reserved:
        raise ValueError("Unsupported resolver address.")
    return str(addr)


def adapter():
    info = json.loads(powershell(SNAPSHOT))
    info["guid"] = str(uuid.UUID(info["guid"]))
    info["address"] = ipv4(info["address"])
    info["servers"] = [ipv4(x) for x in info["servers"] if x]
    info["static"] = [ipv4(x) for x in re.split(r"[,;\s]+", info.pop("manual").strip()) if x]
    return info


def lookup(ip, name, source):
    # dnspython checks transaction, source and question. Require a usable A answer.
    q = dns.message.make_query(name, dns.rdatatype.A)
    start = time.perf_counter()
    try:
        answer = dns.query.udp(q, ip, source=source, timeout=1.3, raise_on_truncation=True)
        latency = 1000 * (time.perf_counter() - start)
        if answer.rcode() == dns.rcode.NOERROR and answer.resolve_chaining().answer:
            return round(latency, 2)
    except (dns.exception.DNSException, OSError, ValueError):
        pass
    return None


def summarize(samples):
    valid = sorted(x for x in samples if x is not None)
    mid = statistics.median(valid) if valid else None
    return dict(
        n=len(valid),
        attempts=len(samples),
        median=round(mid, 2) if valid else None,
        p95=valid[math.ceil(0.95 * len(valid)) - 1] if valid else None,
        jitter=round(statistics.median(abs(x - mid) for x in valid), 2) if valid else None,
    )


def rank(results):
    # Prefer successful lookups. Never recommend a provider if either endpoint failed.
    return sorted(
        results,
        key=lambda r: (
            not r["complete"],
            -r["n"],
            r["median"] if r["median"] is not None else math.inf,
            r["p95"] or math.inf,
        ),
    )


def connection(info):
    return tuple(
        info[k] for k in ("guid", "address", "gateway", "managed", "physical", "servers", "static")
    )


def ping(ip):
    # Read the fixed header shared by ICMP_ECHO_REPLY and ICMP_ECHO_REPLY32.
    api = c.WinDLL(str(SYSTEM / "iphlpapi.dll"))
    ptr, dword = c.c_void_p, c.c_uint32
    api.IcmpCreateFile.restype = ptr
    api.IcmpCloseHandle.argtypes = [ptr]
    api.IcmpSendEcho.argtypes = [ptr, dword, ptr, c.c_ushort, ptr, ptr, dword, dword]
    api.IcmpSendEcho.restype = dword
    dest = int.from_bytes(ipaddress.IPv4Address(ipv4(ip)).packed, "little")
    handle = api.IcmpCreateFile()
    if not handle or handle == ptr(-1).value:
        raise OSError("Windows could not open an ICMP session.")
    try:
        payload = c.create_string_buffer(32)
        reply = (dword * 64)()
        count = api.IcmpSendEcho(handle, dest, payload, 32, None, reply, c.sizeof(reply), 900)
        if count and reply[0] == dest and reply[1] == 0:
            return reply[2]
    finally:
        api.IcmpCloseHandle(handle)
    return None


def path_test(reviewed, probe=ping):
    info = adapter()
    if not info["physical"] or info["managed"] or connection(info) != connection(reviewed):
        raise ValueError("Connection changed or restricted. Refresh first.")
    gateway = ipv4(info["gateway"])
    targets = {"Router": gateway, "Cloudflare": "1.1.1.1"}
    samples = {k: [] for k in targets}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
        for _ in range(20):
            start = time.monotonic()
            jobs = {k: workers.submit(probe, v) for k, v in targets.items()}
            for key, job in jobs.items():
                samples[key].append(job.result())
            time.sleep(max(0, 0.5 - (time.monotonic() - start)))
    if connection(adapter()) != connection(info):
        raise ValueError("The connection changed. Rerun the test.")
    return dict(connection=connection(info), rows={k: summarize(v) for k, v in samples.items()})


def run_test():
    info = adapter()
    data = benchmark(info)
    check = adapter()
    if connection(check) != connection(info):
        raise ValueError("Connection changed during testing. Refresh and run again.")
    return data


def benchmark(info, probe=lookup, rounds=3):
    if not info["physical"] or info["managed"]:
        raise ValueError("Direct resolver tests are disabled for virtual and managed connections.")
    ips = list(dict.fromkeys(info["servers"][:2] + sum(PAIRS.values(), [])))
    samples = {ip: [] for ip in ips}
    names = []
    for _ in range(rounds):
        batch = list(NAMES)
        random.SystemRandom().shuffle(batch)
        names.extend(batch)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ips)) as workers:
        for name in names:
            random.SystemRandom().shuffle(ips)
            tasks = {ip: workers.submit(probe, ip, name, info["address"]) for ip in ips}
            for ip, future in tasks.items():
                samples[ip].append(future.result())
            time.sleep(0.08)
    rows = []
    for ip, values in samples.items():
        stats = summarize(values)
        provider = next((k for k, v in PAIRS.items() if ip in v), None)
        primary = bool(provider and PAIRS[provider][0] == ip)
        complete = stats["n"] == len(names)
        if provider:
            complete = all(None not in samples[a] for a in PAIRS[provider])
        rows.append(
            dict(
                ip=ip,
                provider=provider,
                primary=primary,
                complete=complete,
                current=ip in info["servers"],
                **stats,
            )
        )
    return dict(
        when=datetime.now().strftime("%H:%M:%S"),
        connection=connection(info),
        servers=info["servers"],
        rows=rank(rows),
    )


def recommendation(rows):
    matched = [r for r in rows if r["complete"]]
    return matched[0] if matched else None


def id_string(value):
    return str(uuid.UUID(value))


def setter(guid, expected, desired):
    """Construct a constrained elevated operation with no filenames or raw user input."""
    guid = id_string(guid)

    def addresses(values):
        if type(values) is not list or len(values) > 8 or any(type(x) is not str for x in values):
            raise ValueError("Unexpected DNS settings.")
        return ",".join(ipv4(x) for x in values)

    original = addresses(expected)
    target = addresses(desired)
    verb = (
        ("-ServerAddresses @('" + target.replace(",", "','") + "')")
        if target
        else "-ResetServerAddresses"
    )
    return (
        r"""
$ErrorActionPreference='Stop'
try {
 $n=@(Get-NetAdapter -Physical | Where-Object {([guid]$_.InterfaceGuid).ToString('D') -eq 'GUID_VALUE'})
 if ($n.Count -ne 1 -or $n[0].Status -ne 'Up') {exit 2}
 if ((Get-CimInstance Win32_ComputerSystem).PartOfDomain -or @(Get-DnsClientNrptPolicy -Effective).Count -gt 0) {exit 6}
 $p='HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\'+$n[0].InterfaceGuid
 $stored=((Get-ItemProperty -LiteralPath $p).NameServer -split '[,;\s]+' | Where-Object {$_}) -join ','
 if ($stored -ne 'OLD_VALUE') {exit 3}
 $v4=Get-DnsClientServerAddress -InterfaceIndex $n[0].ifIndex -AddressFamily IPv4
 if (!$v4) {exit 4}
 $v4 | Set-DnsClientServerAddress VERB_VALUE -Confirm:$false
 exit 0
} catch { exit 5 }
""".replace("GUID_VALUE", guid)
        .replace("OLD_VALUE", original)
        .replace("VERB_VALUE", verb)
    )


def elevated(script):
    script = "$env:PSModulePath=$PSHOME+'\\Modules'\n" + script
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = powershell(
        "$p=Start-Process -FilePath ($PSHOME+'\\powershell.exe') -Verb RunAs -WindowStyle Hidden -Wait -PassThru -ArgumentList '-NoProfile -NonInteractive -EncodedCommand "
        + encoded
        + "'; $p.ExitCode",
        timeout=150,
    ).strip()
    if result != "0":
        raise RuntimeError(
            "Windows declined the change or the adapter settings changed. Rescan the network."
        )


class Resolver(Setting):
    def __init__(self, guid, provider, reviewed=None):
        self.reviewed = connection(reviewed) if reviewed else None
        guid = id_string(guid)
        choices = {ip: [ip, *[x for x in pair if x != ip]] for pair in PAIRS.values() for ip in pair}
        if provider not in (*choices, "Automatic"):
            raise ValueError("Unknown provider.")
        super().__init__(
            f"dns:{guid}:{provider}",
            "Network",
            "IPv4 DNS · " + provider,
            "Overrides this adapter’s IPv4 resolver list. Can affect private hostnames, local filtering and privacy.",
            "DNS",
            "network",
            "dns",
            guid,
            choices.get(provider, []),
            "Requires administrator approval. Avoid on VPNs, work or school networks. IPv6, browser DNS and encrypted DNS rules may still take precedence.",
        )

    def inspect(self):
        info = adapter()
        if info["guid"] != self.where or not info["physical"] or info["managed"]:
            raise ValueError("Reconnect the original unmanaged physical adapter and rescan.")
        if info["static"] and info["static"] != info["servers"]:
            raise ValueError(
                "The effective DNS list differs from the saved settings. Check VPN or policy overrides."
            )
        return info

    def read(self):
        return self.inspect()["static"]

    def ready(self):
        if self.reviewed and self.reviewed != connection(self.inspect()):
            raise ValueError("Network changed after testing. Refresh and run the test again.")

    def write(self, value):
        raise ValueError("Use a reviewed change.")

    def write_checked(self, value, prior):
        if value != self.target and prior != self.target:
            raise ValueError("Unexpected DNS transition.")
        if len(prior) > 8:
            raise ValueError("Too many DNS servers to restore.")
        elevated(setter(self.where, prior, value))
        # Give the DNS client time to pick up a changed adapter setting.
        time.sleep(0.6)
        if value and value == self.target:
            info = self.inspect()
            if not any(lookup(ip, "example.com", info["address"]) is not None for ip in value):
                elevated(setter(self.where, value, prior))
                raise RuntimeError(
                    "Neither resolver answered after applying. Requested restoration of previous DNS. Verify in Network."
                )

    def describe(self, value):
        return ", ".join(value) if value else "Automatic (DHCP)"

    def location(self):
        return "IPv4 adapter " + self.where


STACK = {
    "rss": (
        "Receive-side scaling",
        "Enabled",
        ("Enabled", "Disabled"),
        "Let capable adapters distribute receive processing across processors. The adapter and driver must also support RSS.",
    ),
    "tcp": (
        "TCP receive window",
        "Normal",
        ("Normal", "Disabled", "Restricted", "HighlyRestricted", "Experimental"),
        "Restore automatic window growth for TCP downloads on high-bandwidth or higher-latency links. This does not tune UDP games.",
    ),
}


def stack_script(key, before, after):
    _, target, allowed, _ = STACK[key]
    if before not in allowed or after not in allowed or target not in (before, after):
        raise ValueError("Unexpected network option.")
    if key == "rss":
        command = rf"""
        if ((Get-NetOffloadGlobalSetting).ReceiveSideScaling -ne '{before}') {{exit 3}}
        Set-NetOffloadGlobalSetting -ReceiveSideScaling {after} -Confirm:$false
        """
    else:
        command = rf"""
        $t=Get-NetTCPSetting -SettingName Internet
        if ($t.AutoTuningLevelGroupPolicy -ne 'NotConfigured' -or $t.AutoTuningLevelLocal -ne '{before}') {{exit 3}}
        & "$env:SystemRoot\System32\netsh.exe" interface tcp set global autotuninglevel={after.lower()}
        if ($LASTEXITCODE) {{exit 4}}
        """
    return "$ErrorActionPreference='Stop'\ntry {\n" + command + "\nexit 0\n} catch {exit 5}"


class StackSetting(Setting):
    def __init__(self, key):
        name, target, _, why = STACK[key]
        super().__init__(
            "stack:" + key,
            "Network",
            name,
            why,
            "Windows",
            "network",
            "stack",
            key,
            target,
            "System-wide change requiring administrator approval. Avoid on managed PCs. Close active transfers first and retest new connections.",
        )

    def read(self):
        info = adapter()
        if (
            info["managed"]
            or not info["physical"]
            or self.where == "tcp"
            and info["policy"] != "NotConfigured"
        ):
            raise ValueError("Network policy or adapter prevents changes.")
        val = info[self.where]
        if val not in STACK[self.where][2]:
            raise ValueError("Windows did not report a supported state.")
        return val

    def describe(self, value):
        return value

    def location(self):
        return "Windows networking • all adapters"

    def write_checked(self, value, expected):
        elevated(stack_script(self.where, expected, value))

    def write(self, value):
        raise ValueError("Use a reviewed change.")


def resolve(key):
    if key.startswith("dns:"):
        _, guid, provider = key.split(":")
        return Resolver(guid, provider)
    if key.startswith("stack:"):
        return StackSetting(key.split(":", 1)[1])
