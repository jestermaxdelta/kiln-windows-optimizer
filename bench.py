"""Honest measurement. Capture frames, sample the idle PC and compare repeated runs.

Frame data comes from PresentMon (MIT, Intel). A comparison only names a winner when the change is
larger than this PC's own run-to-run spread. Anything else is reported as no measurable difference.
"""

import csv
import ctypes as c
import hashlib
import json
import math
import os
import platform
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import winreg as reg
from ctypes import wintypes as wt
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from statistics import fmean, median

import psutil

import boost
import hwcheck
from engine import atomic

PRESENTMON_VERSION = "2.6.1"
PRESENTMON_URL = (
    "https://github.com/GameTechDev/PresentMon/releases/download/v2.6.1/PresentMon-2.6.1-x64.exe"
)
PRESENTMON_SHA256 = "809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a"
PRESENTMON_SIZE = 980320

RUNS_NEEDED = 3  # Per condition. Five give a clearer answer.
FLOOR = 0.01  # Changes under 1% are never called, however steady the runs look.
BACKGROUND_DRIFT = 5.0  # Share of the whole PC that other apps may vary by within one condition
FORMAT = "kiln.bench.v1"

BETTER, WORSE = "better", "worse"
NO_DIFFERENCE, NO_VERDICT, MIXED = "no measurable difference", "no verdict", "mixed"


# ---------------------------------------------------------------- PresentMon CSV


@dataclass(frozen=True)
class Frames:
    """One capture of one swap chain. None means the file could not tell."""

    app: str
    seconds: float
    frames: int  # Rendered by the game. Generated frames are never included.
    fps: float
    low: float | None  # 1% low: the average speed of the slowest 1% of frames
    p99: float  # 99th percentile frame time in ms, nearest rank
    dropped: int | None  # Rendered but never shown
    generated: int | None  # Marked as made by the driver or an SDK
    skipped: int  # Rows without a usable frame time
    invalid: int  # Damaged rows
    other: int  # Rows from the game's other swap chains
    basis: str  # Column the frame times came from. Only compare runs with the same basis.
    modes: tuple[str, ...] = ()  # Presentation modes seen, most frequent first
    repeated: int = 0  # The same picture sent again. Never counted as a rendered frame.
    shown: float | None = None  # Rendered frames per second that reached the screen
    steady: float = 1.0  # Share of frames in the most frequent presentation mode
    pid: int = 0
    mark: str = ""  # Digest of the frame times in their own order. A copy of a recording has the same one.


# Names from PresentMon 1.x, 2.0 to 2.4 and 2.5 onwards. The first match wins.
_TIME = ("frametime", "msbetweenappstart", "cpuframetime", "msbetweenpresents")
_SHOWN = ("displayedtime", "msuntildisplayed")
_REAL = {"application", "notset", "unspecified", ""}


def _number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _rows(file, cancel=None):
    """Rows of a CSV file. A field no recorder would write makes the whole file unusable."""
    try:
        for n, row in enumerate(csv.reader(file)):
            if n % 1000 == 0 and cancel and cancel.is_set():
                raise CaptureError("cancelled", "Reading cancelled.")
            yield row
    except csv.Error as exc:
        raise ValueError(f"This file is damaged: {exc}.") from exc


def parse_csv(path, app=None, pid=None, cancel=None):
    """Read a PresentMon CSV, version 1 or 2. Without a target the busiest app except DWM is used."""
    path = Path(path)
    if path.stat().st_size > 256 * 1024**2:
        raise ValueError("This capture is larger than 256 MiB. Record a shorter run.")
    groups, invalid = {}, 0
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as file:
        reader = _rows(file, cancel)
        names = {n.strip().lower(): i for i, n in enumerate(next(reader, []))}
        basis = next((n for n in _TIME if n in names), None)
        if basis is None or not {"application", "processid", "swapchainaddress"} <= names.keys():
            raise ValueError("This is not a PresentMon capture.")
        shown = next((n for n in _SHOWN if n in names), None)
        kind, drop, mode = names.get("frametype"), names.get("dropped"), names.get("presentmode")
        for row in reader:
            if len(row) != len(names) or not row[names["processid"]].isdecimal():
                invalid += 1
                continue
            name, owner = row[names["application"]], int(row[names["processid"]])
            if pid is not None and owner != pid or app and name.lower() != app.lower():
                continue
            if pid is None and not app and name.lower() == "dwm.exe":
                continue
            group = groups.setdefault(
                (owner, row[names["swapchainaddress"]]),
                dict(app=name, times=[], dropped=0, generated=0, repeated=0, skipped=0, modes={}),
            )
            made = row[kind].strip().lower() if kind is not None else ""
            if made not in _REAL:
                group["repeated" if made == "repeated" else "generated"] += 1
                continue
            value = _number(row[names[basis]])
            if value is None and row[names[basis]].strip().upper() != "NA" or value and value < 0:
                invalid += 1
                continue
            if not value:  # Usually the first row, which has nothing before it
                group["skipped"] += 1
                continue
            group["times"].append(value)
            if drop is not None:
                group["dropped"] += row[drop].strip() == "1"
            elif shown:
                group["dropped"] += _number(row[names[shown]]) is None
            if mode is not None:
                group["modes"][row[mode]] = group["modes"].get(row[mode], 0) + 1
    if not any(g["times"] for g in groups.values()):
        raise ValueError("The capture holds no frames from this game.")
    key = max(groups, key=lambda k: len(groups[k]["times"]))
    best = groups[key]
    mark = hashlib.sha256(json.dumps(best["times"]).encode()).hexdigest()
    times = sorted(best["times"])
    total = math.fsum(times)
    worst = times[-math.ceil(len(times) / 100) :]
    dropped = best["dropped"] if drop is not None or shown else None
    return Frames(
        app=best["app"],
        seconds=total / 1000,
        frames=len(times),
        fps=1000 * len(times) / total,
        low=1000 / fmean(worst) if len(times) >= 100 else None,
        p99=times[math.ceil(0.99 * len(times)) - 1],
        dropped=dropped,
        generated=best["generated"] if kind is not None else None,
        skipped=best["skipped"],
        invalid=invalid,
        other=sum(len(g["times"]) for k, g in groups.items() if k != key),
        basis=basis,
        modes=tuple(sorted(best["modes"], key=best["modes"].get, reverse=True)),
        repeated=best["repeated"],
        shown=None if dropped is None else 1000 * (len(times) - dropped) / total,
        steady=max(best["modes"].values(), default=1) / max(1, sum(best["modes"].values())),
        pid=key[0],
        mark=mark,
    )


# ---------------------------------------------------------------- capture


class CaptureError(RuntimeError):
    """`code` is missing, changed, permission, closed, empty, cancelled, cleanup or failed."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def digest(path, cancel=None):
    name = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(1024**2):
            if cancel and cancel.is_set():
                raise CaptureError("cancelled", "Reading cancelled.")
            name.update(block)
    return name.hexdigest()


def find_presentmon(folders=None):
    """The pinned PresentMon that ships with Kiln. Its hash is checked before every use."""
    if folders is None:
        folders = [Path(__file__).parent / "build" / "presentmon"]
        if getattr(sys, "frozen", False):
            folders = [Path(sys.executable).parent / "PresentMon"]
    for folder in folders:
        exe = Path(folder) / "PresentMon.exe"
        if exe.is_file():
            if digest(exe) != PRESENTMON_SHA256:
                raise CaptureError(
                    "changed", "PresentMon does not match the version Kiln ships. Extract Kiln again."
                )
            return exe
    raise CaptureError(
        "missing",
        "PresentMon is not included in this copy of Kiln. You can import a PresentMon CSV instead.",
    )


def _member(*parts):
    """True when the current token holds BUILTIN group membership that is switched on."""
    advapi, kernel = c.WinDLL("advapi32"), c.WinDLL("kernel32")
    sid, result = c.c_void_p(), wt.BOOL()
    advapi.ConvertStringSidToSidW.argtypes = [wt.LPCWSTR, c.c_void_p]
    advapi.CheckTokenMembership.argtypes = [wt.HANDLE, c.c_void_p, c.c_void_p]
    kernel.LocalFree.argtypes = [c.c_void_p]
    if not advapi.ConvertStringSidToSidW("S-1-5-32-" + "-".join(map(str, parts)), c.byref(sid)):
        return False
    try:
        return bool(advapi.CheckTokenMembership(None, sid, c.byref(result)) and result.value)
    finally:
        kernel.LocalFree(sid)


def can_capture():
    """Windows only lets administrators and Performance Log Users record frames."""
    return _member(544) or _member(559)


def permission_help():
    """What to tell the user when can_capture() is False. The command needs one admin approval."""
    account = f"{os.environ.get('USERDOMAIN', '.')}\\{os.environ.get('USERNAME', '')}"
    return (
        "Windows needs one permission before Kiln can record frames. Add your account to the "
        "Performance Log Users group, then sign out and back in. You only do this once.",
        f"Add-LocalGroupMember -SID S-1-5-32-559 -Member '{account.replace(chr(39), chr(39) * 2)}'",
    )


def _text(raw):
    """PresentMon writes messages as UTF-16 when redirected, sometimes mixed with plain text."""
    return " ".join(raw.replace(b"\0", b"").decode("utf-8", "replace").split())


def capture(pid, seconds, output, *, exe=None, cancel=None, extra=()):
    """Record one process to `output`. Blocks, so call it from a worker thread."""
    if not 5 <= seconds <= 600:
        raise ValueError("Record between 5 and 600 seconds.")
    exe = Path(exe) if exe else find_presentmon()
    session = "Kiln-" + uuid.uuid4().hex[:12]
    command = [
        str(exe), "--process_id", str(int(pid)), "--output_file", str(output), "--session_name", session,
        "--timed", str(int(seconds)), "--terminate_after_timed", "--terminate_on_proc_exit",
        "--no_console_stats", "--track_frame_type", *extra,
    ]  # fmt: skip
    with tempfile.TemporaryFile() as log:
        try:
            child = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError as exc:
            raise CaptureError("failed", f"PresentMon could not start. {exc.strerror}") from exc
        limit, stopped = time.monotonic() + seconds + 20, True
        try:
            while child.poll() is None:
                if cancel is not None and cancel.wait(0.1) or time.monotonic() > limit:
                    break
                if cancel is None:
                    time.sleep(0.1)
            else:
                stopped = False
        finally:
            _end_session(exe, session, child)
        log.seek(0)
        message = _text(log.read(65536))
    if stopped:
        if cancel is not None and cancel.is_set():
            raise CaptureError("cancelled", "Recording cancelled.")
        raise CaptureError("failed", "PresentMon did not finish in time.")
    if "access denied" in message.lower() or child.returncode == 6:
        raise CaptureError("permission", permission_help()[0])
    if child.returncode:
        raise CaptureError("failed", f"PresentMon stopped with code {child.returncode}. {message[:200]}")
    if not Path(output).is_file():
        raise CaptureError("empty", "No frames were recorded. Keep the game in front while recording.")
    return Path(output)


def _trace(session, stop=False):
    """Ask Windows about one named trace, or stop it. True when it still runs, None when unknown."""
    control = c.WinDLL("advapi32").ControlTraceW
    control.argtypes = [c.c_uint64, wt.LPCWSTR, c.c_void_p, wt.ULONG]
    control.restype = wt.ULONG
    size = 120 + 4096  # EVENT_TRACE_PROPERTIES and room for two names
    data = c.create_string_buffer(size)
    struct.pack_into("<I", data, 0, size)
    struct.pack_into("<I", data, 44, 0x20000)  # WNODE_FLAG_TRACED_GUID
    struct.pack_into("<II", data, 112, 120, 120 + 2048)
    status = control(0, session, data, 1 if stop else 0)
    if status == 4201:  # ERROR_WMI_INSTANCE_NOT_FOUND
        return False
    return (None if stop else True) if status == 0 else None


def _end_session(exe, session, child):
    """Make sure the Windows trace is gone. Ending PresentMon alone could leave it running."""
    refused = False
    if child.poll() is None:
        try:
            done = subprocess.run(
                [str(exe), "--terminate_existing_session", "--session_name", session],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=10,
            )
            refused = bool(done.returncode)
            child.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            refused = True
        if child.poll() is None:
            child.kill()
            child.wait(5)
    running = _trace(session)
    if running:
        _trace(session, stop=True)
        running = _trace(session)
    if running or running is None and refused:
        raise CaptureError(
            "cleanup",
            f"The recording stopped, but Windows may still be running its trace ({session}). "
            "It costs a little CPU time. Restarting Windows ends it.",
        )


# ---------------------------------------------------------------- background snapshot


@dataclass(frozen=True)
class Background:
    """The PC at rest. CPU values are medians of one-second samples, as a share of the whole PC."""

    seconds: float
    samples: int
    idle: float
    dpc: float
    interrupt: float
    busiest: float  # Highest CPU use in any one sample
    commit: int  # Bytes
    limit: int
    available: int
    processes: int


def _shares(old, new):
    total = sum(getattr(new, n) - getattr(old, n) for n in ("user", "system", "idle"))
    if total <= 0:
        return None
    return [
        100 * max(0.0, getattr(new, n) - getattr(old, n)) / total for n in ("idle", "dpc", "interrupt")
    ]


def snapshot(seconds=10, *, step=1.0, cancel=None):
    """Sample idle CPU, driver interrupt time and memory. Needs no administrator rights."""
    cancel, rows = cancel or threading.Event(), []
    started, old = time.monotonic(), psutil.cpu_times()
    while time.monotonic() - started < seconds:
        if cancel.wait(step):
            raise CaptureError("cancelled", "Measurement cancelled.")
        new = psutil.cpu_times()
        if row := _shares(old, new):
            rows.append(row)
        old = new
    if not rows:
        raise CaptureError("empty", "Windows returned no CPU samples.")
    memory = hwcheck.commit()
    idle, dpc, interrupt = zip(*rows)
    return Background(
        seconds=time.monotonic() - started,
        samples=len(rows),
        idle=median(idle),
        dpc=median(dpc),
        interrupt=median(interrupt),
        busiest=100 - min(idle),
        commit=memory["commit"],
        limit=memory["limit"],
        available=memory["available"],
        processes=memory["processes"],
    )


# ---------------------------------------------------------------- runs


@dataclass(frozen=True)
class Run:
    """One measured run. `fixed` must match across every run. `state` must match within A and within B."""

    condition: str  # A or B
    metrics: dict
    fixed: dict = field(default_factory=dict)
    state: str = ""  # What defines the condition, such as experiments.anchor(journal)
    flags: tuple[str, ...] = ()  # Reasons this run cannot be trusted
    others: float | None = None  # CPU used by everything except the game, share of the whole PC
    when: float = 0.0  # Unix time at the end of the run
    ident: str = ""  # Unique for every recording, so one run can never count twice
    eased: bool = False  # Less background work was the point of this run, as in a game session


def _drivers():
    key = hwcheck.CONTROL + r"\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    found = []
    for name in hwcheck.subkeys(reg.HKEY_LOCAL_MACHINE, key):
        if name.isdigit():
            found.append(
                str(hwcheck.value(reg.HKEY_LOCAL_MACHINE, f"{key}\\{name}", "DriverVersion", ""))
            )
    return ", ".join(sorted(filter(None, found)))


def context(scene, game=""):
    """Conditions that must not change between runs. Unreadable parts are None."""

    def attempt(read):
        try:
            return read()
        except (OSError, ValueError, RuntimeError, hwcheck.Unavailable):
            return None

    build = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    return dict(
        scene=scene.strip()[:80],
        game=game.lower(),
        display=attempt(
            lambda: ", ".join(f"{d['width']}x{d['height']}@{d['hertz']}" for d in hwcheck.displays())
        ),
        driver=attempt(_drivers),
        mains=attempt(boost.on_mains),
        windows=attempt(
            lambda: f"{platform.version()}.{hwcheck.value(reg.HKEY_LOCAL_MACHINE, build, 'UBR')}"
        ),
    )


def frame_flags(frames, seconds):
    """Reasons a frame capture is not good enough to compare."""
    flags = []
    if frames.frames < 300 or frames.seconds < 0.8 * seconds:
        flags.append(
            f"Only {frames.seconds:.0f} of {seconds:.0f} seconds were recorded. "
            "Keep the game in front for the whole run."
        )
    if frames.invalid > 0.01 * (frames.frames + frames.invalid):
        flags.append(f"{frames.invalid} damaged rows in the capture.")
    if frames.other > 0.1 * frames.frames:
        flags.append("The game used more than one swap chain.")
    rows = frames.frames + frames.repeated + frames.skipped
    if frames.repeated + frames.skipped > 0.1 * rows:
        flags.append(f"{frames.repeated + frames.skipped} of {rows} rows held no new frame.")
    # Many dropped frames are normal far above the refresh rate. Next to none on screen is not.
    if frames.shown is not None and frames.shown < min(10, frames.fps / 2):
        flags.append(
            f"Only {frames.frames - frames.dropped} of {frames.frames} frames reached the screen. "
            "The game may have been minimized."
        )
    if frames.steady < 0.9:
        flags.append("The game switched between window and full screen during the run.")
    return flags


def frame_metrics(frames):
    return dict(fps=frames.fps, low=frames.low, p99=frames.p99, shown=frames.shown)


def frame_facts(frames, seconds):
    """What a recording says about its own conditions. These must match between runs as well."""
    return dict(
        basis=frames.basis,
        generated=None if frames.generated is None else frames.generated > 0,
        mode=frames.modes[0] if frames.modes else None,
        seconds=str(round(seconds)),
        process=str(frames.pid),
        recording=frames.mark,
    )


def _program(path):
    """The game's file, so an update or a second copy of the game is not taken for the same one."""
    try:
        info = os.stat(path)
        return f"{path.lower()}|{info.st_size}|{int(info.st_mtime)}"
    except OSError:  # Windows keeps some Store games private.
        return path.lower()


def background_run(condition, shot, scene="Idle desktop", state="", fixed=None):
    """Turn a snapshot into a run, so idle load can be compared the same way as frames."""
    metrics = {n: getattr(shot, n) for n in ("idle", "dpc", "interrupt", "commit", "processes")}
    fixed = dict(fixed or context(scene), seconds=str(round(shot.seconds)))
    return Run(condition, metrics, fixed, state, when=time.time(), ident=uuid.uuid4().hex)


class _Front(threading.Thread):
    """Notes which program is in front while a recording runs."""

    def __init__(self, step=0.5):
        super().__init__(daemon=True)
        self.step, self.seen, self.done = step, [], threading.Event()

    def run(self):
        while not self.done.wait(self.step):
            self.seen.append(boost.foreground_pid())

    def share(self, pids):
        self.done.set()
        self.join(5)
        return sum(p in pids for p in self.seen) / len(self.seen) if self.seen else 1.0


def _same_game(game, processes):
    """Raise unless this is still the same process running the same program."""
    found = processes.get(game.pid)
    path = boost.image(game.pid, game.created) if found and found.created == game.created else None
    if not path or path.lower() != game.path.lower():
        raise CaptureError("closed", "The game closed or restarted, so this run does not count.")


def measure(game, condition, scene, seconds=30, *, state="", record=capture, cancel=None, eased=False):
    """Record one run of a boost.Game. Returns (Run, Frames)."""
    if condition not in ("A", "B"):
        raise ValueError("Use condition A or B.")
    before, first, cpu = context(scene, game.name), boost.table(), psutil.cpu_times()
    _same_game(game, first)
    front = _Front()
    with tempfile.TemporaryDirectory(prefix="kiln-frames-") as folder:
        started = time.monotonic()
        front.start()
        try:
            path = record(game.pid, seconds, Path(folder) / "frames.csv", cancel=cancel)
        finally:
            front.done.set()
        elapsed = time.monotonic() - started
        last, idle = boost.table(), _shares(cpu, psutil.cpu_times())
        _same_game(game, last)  # A PID can pass to another program. Its frames must not count.
        try:
            frames = parse_csv(path, pid=game.pid)
        except ValueError as exc:
            raise CaptureError("empty", str(exc)) from exc
    own, family = 0, boost.tree(game.pid, last)
    for pid in family:
        old = first.get(pid)
        own += last[pid].cpu - (old.cpu if old and old.created == last[pid].created else 0)
    others = None
    if idle:
        others = min(100.0, max(0.0, 100 - idle[0] - 100 * own / (elapsed * boost.CPUS * 1e7)))
    flags = frame_flags(frames, seconds)
    if front.share(family) < 0.9:
        flags.append("The game was not in front for the whole run.")
    if context(scene, game.name) != before:
        flags.append("The display, driver or power source changed during the run.")
    before.update(frame_facts(frames, seconds), process=f"{game.pid}-{game.created}", program=_program(game.path))
    run = Run(
        condition, frame_metrics(frames), before, state, tuple(flags), others, time.time(),
        uuid.uuid4().hex, eased,
    )  # fmt: skip
    return run, frames


def switches(runs):
    """How often the order changes between A and B."""
    order = [r.condition for r in sorted(runs, key=lambda r: r.when)]
    return sum(a != b for a, b in zip(order, order[1:]))


def next_condition(runs):
    """What to record next: A twice, B three times, then A again. None when a verdict is possible.

    Going back to A shows whether the PC drifted. If heat caused the change, the last A run looks
    like B, the ranges overlap and nobody wins. Strict ABABAB would need five restarts for some tweaks.
    """
    a, b = (sum(r.condition == key for r in runs) for key in "AB")
    if a < 2 and not b:
        return "A"
    if b < RUNS_NEEDED:
        return "B"
    if a < RUNS_NEEDED:
        return "A"
    if switches(runs) >= 2:
        return None
    return min(runs, key=lambda r: r.when).condition


# ---------------------------------------------------------------- comparison


@dataclass(frozen=True)
class Metric:
    key: str
    title: str
    unit: str
    higher: bool  # True when a larger number is better
    least: float = 0.0  # Smallest change worth naming, in the metric's own unit

    def possible(self, value):
        """False for numbers that no real measurement gives, such as a negative FPS."""
        if type(value) not in (int, float) or not math.isfinite(value):
            return False
        return 0 <= value <= 100 if self.unit == "%" else value > 0


FRAME_METRICS = (
    Metric("fps", "Average FPS", "FPS", True),
    Metric("low", "1% low", "FPS", True),
    Metric("p99", "99th percentile frame time", "ms", False),
)
BACKGROUND_METRICS = (
    Metric("idle", "Idle CPU", "%", True, 0.5),
    Metric("dpc", "Driver (DPC) time", "%", False, 0.1),
    Metric("interrupt", "Interrupt time", "%", False, 0.1),
    Metric("commit", "Committed memory", "bytes", False, 100 * 1024**2),
)


@dataclass(frozen=True)
class Result:
    metric: Metric
    verdict: str
    a: float | None = None  # Medians
    b: float | None = None
    range_a: tuple[float, float] | None = None
    range_b: tuple[float, float] | None = None
    change: float | None = None  # B minus A, in the metric's unit
    percent: float | None = None
    threshold: float | None = None  # The change had to be larger than this


@dataclass(frozen=True)
class Comparison:
    verdict: str  # better, worse, mixed, no measurable difference or no verdict
    results: tuple[Result, ...]
    reasons: tuple[str, ...] = ()  # Why there is no verdict
    notes: tuple[str, ...] = ()


def judge(metric, a, b):
    """Compare repeated values. B must clear the larger run-to-run range, and the ranges must not touch."""
    if min(len(a), len(b)) < RUNS_NEEDED or not all(map(metric.possible, (*a, *b))):
        return Result(metric, NO_VERDICT)
    middle_a, middle_b = median(a), median(b)
    threshold = max(max(a) - min(a), max(b) - min(b), FLOOR * abs(middle_a), metric.least)
    change = middle_b - middle_a
    apart = min(b) > max(a) or max(b) < min(a)
    verdict = NO_DIFFERENCE
    if apart and abs(change) > threshold:
        verdict = BETTER if (change > 0) == metric.higher else WORSE
    return Result(
        metric, verdict, middle_a, middle_b, (min(a), max(a)), (min(b), max(b)), change,
        100 * change / middle_a if middle_a else None, threshold,
    )  # fmt: skip


_NAMES = {
    "scene": "scene", "game": "game", "display": "resolution or refresh rate", "driver": "graphics driver",
    "mains": "power source", "windows": "Windows version", "basis": "capture format",
    "program": "game's program file", "generated": "frame generation", "mode": "window or full screen mode", "seconds": "length",
}  # fmt: skip
_NEEDED = ("scene", "display", "driver", "mains", "windows", "seconds")
_NEEDED_FRAMES = ("game", *_NEEDED, "basis", "mode")
_OWN = {"process", "recording"}  # What tells one recording from another. problems() checks these by themselves.


def _reopened(runs):
    """True when the game was closed between two runs in a row that should show the same thing.

    Going from A to B or back may need a restart of the game, so there it is fine.
    """
    order = sorted(runs, key=lambda r: r.when)
    return any(
        one.condition == two.condition and None not in (pair := (one.fixed.get("process"), two.fixed.get("process"))) and pair[0] != pair[1]
        for one, two in zip(order, order[1:])
    )


def _load(runs, key):
    values = [r.others for r in runs if r.condition == key]
    return None if not values or None in values else median(values)


def lighter(runs):
    """A or B when other apps used clearly less CPU there, otherwise None."""
    a, b = _load(runs, "A"), _load(runs, "B")
    return None if a is None or b is None or abs(a - b) <= BACKGROUND_DRIFT else "A" if a < b else "B"


def problems(runs, frames=True):
    """Everything that makes a set of runs unfit for a verdict. What is unknown counts as unfit."""
    found = []
    groups = {key: [r for r in runs if r.condition == key] for key in "AB"}
    for key, group in groups.items():
        if len(group) < RUNS_NEEDED:
            found.append(f"{key} has {len(group)} of {RUNS_NEEDED} runs.")
        found += [f"Run {key}{n}: {flag}" for n, r in enumerate(group, 1) for flag in r.flags]
        if len({r.state for r in group}) > 1:
            found.append(f"Settings changed between the {key} runs.")
        if len({r.eased for r in group}) > 1:
            found.append(f"A game session was on in only some of the {key} runs.")
        others = [r.others for r in group if r.others is not None]
        if others and max(others) - min(others) > BACKGROUND_DRIFT:
            found.append(
                f"Other apps used between {min(others):.0f}% and {max(others):.0f}% of the CPU "
                f"during the {key} runs."
            )
    names = [r.ident for r in runs]
    marks = [r.fixed["recording"] for r in runs if r.fixed.get("recording")]
    if len(set(names)) < len(names) or len({r.when for r in runs}) < len(runs) or not all(names) or len(set(marks)) < len(marks):
        found.append("The same recording is in here more than once, or it is unclear when it was made.")
    if _reopened(runs):
        found.append(
            "The game was closed and opened again between runs that belong together. Start over and keep it open. "
            "Only restart it when your change needs that."
        )
    if all(len(g) >= RUNS_NEEDED for g in groups.values()) and switches(runs) < 2:
        first = min(runs, key=lambda r: r.when).condition
        found.append(
            f"All {first} runs came first. Go back and record one more {first} run, so heat or an "
            "update cannot pass for a gain."
        )
    unknown = []
    for key in sorted({k for r in runs for k in r.fixed} - _OWN | set(_NEEDED_FRAMES if frames else _NEEDED)):
        values = {r.fixed.get(key) for r in runs}
        if len(values - {None, ""}) > 1:
            found.append(f"The {_NAMES.get(key, key)} was not the same in every run.")
        elif values & {None, ""} and (key in (_NEEDED_FRAMES if frames else _NEEDED) or len(values) > 1):
            unknown.append(_NAMES.get(key, key))
    if frames and any(r.others is None for r in runs):
        unknown.append("load from other apps")
    if unknown and runs:
        found.append(
            f"Kiln does not know this about every run: {', '.join(unknown)}. "
            "Compare the numbers yourself."
        )
    if quiet := lighter(runs):
        meant = {r.condition for r in runs if r.eased}
        if meant != {quiet}:
            found.append(
                f"Other apps used about {_load(runs, 'A'):.0f}% of the CPU in A and "
                f"{_load(runs, 'B'):.0f}% in B. That alone could explain a difference."
            )
    return found


def compare(runs, metrics=FRAME_METRICS):
    """Judge A against B. Unfit or mismatched runs give no verdict, whatever the numbers say."""
    runs = sorted(runs, key=lambda r: r.when)
    frames = any(m.key == "fps" for m in metrics)
    reasons = problems(runs, frames)
    values = {
        key: {m.key: [r.metrics.get(m.key) for r in runs if r.condition == key] for m in metrics}
        for key in "AB"
    }
    results = tuple(judge(m, values["A"][m.key], values["B"][m.key]) for m in metrics)
    notes = []
    if any(r.fixed.get("generated") for r in runs):
        notes.append("Generated frames were on. They are counted separately and not in these numbers.")
    elif frames and runs and all(r.fixed.get("generated") is None for r in runs):
        notes.append("These recordings cannot tell generated frames apart.")
    for key in "AB":
        shares = [
            1 - r.metrics["shown"] / r.metrics["fps"]
            for r in runs
            if r.condition == key and r.metrics.get("shown") is not None and r.metrics.get("fps")
        ]
        if shares and median(shares) > 0.05:
            notes.append(
                f"{median(shares):.0%} of the frames rendered in {key} never reached the screen."
            )
    if lighter(runs) and not reasons:
        notes.append("Less background work was part of the change, so it is part of this answer.")
    if reasons:
        # The numbers stay visible. Only the judgment is withheld.
        results = tuple(replace(r, verdict=NO_VERDICT, change=None, percent=None) for r in results)
        return Comparison(NO_VERDICT, results, tuple(reasons), tuple(notes))
    found = {r.verdict for r in results} - {NO_VERDICT}
    if not found:
        return Comparison(NO_VERDICT, results, ("The runs hold no comparable numbers.",), tuple(notes))
    if {BETTER, WORSE} <= found:
        verdict = MIXED
    else:
        verdict = next((v for v in (BETTER, WORSE) if v in found), NO_DIFFERENCE)
    return Comparison(verdict, results, (), tuple(notes))


# ---------------------------------------------------------------- storage


def save_runs(path, runs):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic(path, json.dumps(dict(format=FORMAT, runs=[asdict(r) for r in runs]), indent=1).encode())


def load_runs(path):
    """Read saved runs. Anything unexpected raises ValueError and leaves the file alone."""
    path = Path(path)
    if path.stat().st_size > 1024**2:
        raise ValueError("The saved runs exceed 1 MiB.")
    try:
        data = json.loads(path.read_text("utf-8"))
    except RecursionError as exc:
        raise ValueError("Unknown measurement format.") from exc
    if (
        not isinstance(data, dict)
        or data.get("format") != FORMAT
        or not isinstance(data.get("runs"), list)
    ):
        raise ValueError("Unknown measurement format.")

    known = {m.key: m for m in (*FRAME_METRICS, *BACKGROUND_METRICS)}
    known["processes"] = Metric("processes", "", "", True)
    share = Metric("others", "", "%", False)

    def metric(name, value):
        if name == "shown":  # A hidden game shows no frames at all.
            return value is None or value == 0 or known["fps"].possible(value)
        return value is None or name in known and known[name].possible(value)

    runs = []
    for row in data["runs"]:
        if (
            not isinstance(row, dict)
            or row.keys() != Run.__dataclass_fields__.keys()
            or row["condition"] not in ("A", "B")
            or not isinstance(row["metrics"], dict)
            or not all(metric(*pair) for pair in row["metrics"].items())
            or not isinstance(row["fixed"], dict)
            or not all(v is None or type(v) in (str, bool) for v in row["fixed"].values())
            or not isinstance(row["state"], str)
            or not isinstance(row["flags"], list)
            or not all(isinstance(f, str) for f in row["flags"])
            or not (row["others"] is None or share.possible(row["others"]))
            or type(row["when"]) not in (int, float)
            or not 0 < row["when"] <= time.time() + 86400
            or not (isinstance(row["ident"], str) and row["ident"])
            or type(row["eased"]) is not bool
        ):
            raise ValueError("Damaged measurement record.")
        runs.append(Run(**{**row, "flags": tuple(row["flags"])}))
    return runs
