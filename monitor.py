"""Read-only host monitoring. Never substitute zero for a missing GPU counter."""

import ctypes as c
import json
import re
import shutil
import time
from collections import defaultdict

import psutil

from engine import SYSTEM, powershell

GB = 1024**3


class Value(c.Structure):
    _fields_ = [("status", c.c_uint32), ("value", c.c_double)]


class Item(c.Structure):
    _fields_ = [("name", c.c_wchar_p), ("value", Value)]


class Engines:
    def __init__(self):
        self.query = c.c_void_p()
        self.counter = c.c_void_p()
        self.by_engine = {}
        self.error = ""
        pdh = self.pdh = c.WinDLL("pdh.dll")
        if pdh.PdhOpenQueryW(None, 0, c.byref(self.query)) == 0:
            pdh.PdhAddEnglishCounterW(
                self.query, r"\GPU Engine(*)\Utilization Percentage", 0, c.byref(self.counter)
            )
            self.percent()

    def percent(self):
        self.by_engine = {}
        if not self.counter.value or self.pdh.PdhCollectQueryData(self.query):
            self.error = "GPU engine counters unavailable."
            return None
        size, count = c.c_ulong(), c.c_ulong()

        def read(buf):
            return self.pdh.PdhGetFormattedCounterArrayW(
                self.counter, 0x200, c.byref(size), c.byref(count), buf
            )

        read(None)
        if not 0 < size.value < 16_000_000:
            return None
        buf = c.create_string_buffer(size.value)
        if read(buf):
            return None
        items = c.cast(buf, c.POINTER(Item))
        engines = defaultdict(float)
        for i in range(count.value):
            item = items[i]
            if item.value.status in (0, 1):
                # Multiple client processes can occupy the same physical engine.
                engines[item.name.partition("_luid_")[2]] += item.value.value
        self.by_engine = dict(engines)
        self.error = "" if engines else "No valid GPU samples."
        return min(100.0, max(engines.values())) if engines else None

    def close(self):
        if self.query.value:
            self.pdh.PdhCloseQuery(self.query)
            self.query = c.c_void_p()


def hardware():
    data = json.loads(
        powershell(r"""
    $ram = @(Get-CimInstance Win32_PhysicalMemory)
    $os = Get-CimInstance Win32_OperatingSystem
    $cpu = @(Get-CimInstance Win32_Processor)[0]
    $gpu = @(Get-CimInstance Win32_VideoController)
    [ordered]@{os=$os.Caption; build=$os.BuildNumber; cpu=$cpu.Name.Trim()
    adapters=@($gpu | Where-Object {$_.ConfigManagerErrorCode -eq 0 -and $_.PNPDeviceID -like 'PCI*'}).Count
    gpu=($gpu.Name -join ' + ');driver=($gpu.DriverVersion -join ', ')
    modules=$ram.Count; speeds=($ram.ConfiguredClockSpeed -join ' / ')
    cores=$cpu.NumberOfCores; threads=$cpu.NumberOfLogicalProcessors
    page=(Get-CimInstance Win32_ComputerSystem).AutomaticManagedPagefile
    } | ConvertTo-Json -Compress
    """)
    )
    data["speeds"] = re.sub(r"\b0\b", "?", data["speeds"]) or "Unknown"
    return data


def processes():
    grouped = defaultdict(lambda: [0, 0])
    for p in psutil.process_iter(["name", "memory_info"]):
        n, m = p.info["name"], p.info["memory_info"]
        if n and m and n not in ("System Idle Process", "System"):
            grouped[n][0] += m.private
            grouped[n][1] += 1
    return sorted([(s / 1024**2, n, k) for n, (s, k) in grouped.items()], reverse=True)


class Monitor:
    def __init__(self):
        self.gpu = Engines()
        self.at = time.monotonic()
        self.net = psutil.net_io_counters()
        psutil.cpu_percent()
        psutil.cpu_percent(percpu=True)

    def sample(self):
        now = time.monotonic()
        net = psutil.net_io_counters()
        delta = max(0.001, now - self.at)
        down = max(0, net.bytes_recv - self.net.bytes_recv) * 8 / 1e6 / delta
        up = max(0, net.bytes_sent - self.net.bytes_sent) * 8 / 1e6 / delta
        self.at, self.net = now, net
        self.cores = psutil.cpu_percent(percpu=True)
        mem = psutil.virtual_memory()
        disk = shutil.disk_usage(SYSTEM.anchor)
        return [
            psutil.cpu_percent(),
            mem.percent,
            self.gpu.percent(),
            disk.free / GB,
            down,
            up,
            mem.available / GB,
        ]


def desktop_windows():
    """Enumerate titled, unowned windows in the user's desktop session."""
    import os
    from ctypes import wintypes as wt
    from pathlib import Path

    user = c.windll.user32
    found = []
    callback = c.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    @callback
    def collect(handle, ignored):
        hwnd = wt.HWND(handle)
        if not user.IsWindowVisible(hwnd) or user.GetWindow(hwnd, 4):
            return True
        pid = wt.DWORD()
        user.GetWindowThreadProcessId(hwnd, c.byref(pid))
        if pid.value in (0, os.getpid()):
            return True
        title = c.create_unicode_buffer(512)
        if not user.GetWindowTextW(hwnd, title, len(title)):
            return True
        try:
            proc = psutil.Process(pid.value)
            path = Path(proc.exe())
            if path.is_relative_to(SYSTEM.parent) or not path.is_absolute():
                return True
            found.append((handle, pid.value, proc.create_time(), path.name, title.value))
        except (OSError, psutil.Error):
            pass
        return True

    user.EnumWindows(collect, 0)
    return found


def request_close(item):
    if item not in desktop_windows():
        raise ValueError("The window changed. Refresh and review it again.")
    if not c.windll.user32.PostMessageW(c.c_void_p(item[0]), 0x0010, 0, 0):
        raise OSError("Windows declined the close request.")


def workloads():
    def sample():
        result = {}
        for p in psutil.process_iter(["name", "cpu_times", "memory_info", "create_time"]):
            info = p.info
            cpu = info["cpu_times"]
            if cpu and info["memory_info"] and info["name"] and p.pid > 4:
                result[p.pid, info["create_time"]] = (
                    info["name"],
                    cpu.user + cpu.system,
                    info["memory_info"].private,
                )
        return result

    start = sample()
    t = time.monotonic()
    time.sleep(1)
    end = sample()
    elapsed = (time.monotonic() - t) * (psutil.cpu_count() or 1)
    totals = defaultdict(lambda: [0.0, 0.0, 0])
    for k, (name, cpu, mem) in end.items():
        total = totals[name]
        if k in start:
            total[0] += 100 * max(0, cpu - start[k][1]) / elapsed
        total[1] += mem / 1024**2
        total[2] += 1
    return dict(totals), desktop_windows()
