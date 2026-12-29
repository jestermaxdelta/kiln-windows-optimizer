"""Disposable GitHub runner tests. No live entry point in a shipping build."""

import os
import sys

if not (
    os.getenv("GITHUB_ACTIONS") == "true"
    and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
    and os.getenv("GITHUB_REPOSITORY") == "jestermaxdelta/kiln-windows-optimizer"
    and os.getenv("GITHUB_REF") == "refs/heads/real-windows-test"
    and os.getenv("GITHUB_EVENT_NAME") == "push"
    and os.getenv("RUNNER_OS") == "Windows"
    and os.getenv("GITHUB_RUN_ID", "").isdigit()
    and getattr(sys, "frozen", False)
):
    raise SystemExit("Refused outside the hosted Windows test branch.")

import ctypes as ct
import json
import re
import subprocess
import time
import traceback
import uuid
import winreg
from functools import cache
from pathlib import Path

import bench
import boost
import elevation
import engine
import machine
import netlab
import power_tuning
import workflows

ROOT = Path(os.environ["GITHUB_WORKSPACE"])
LOG = ROOT / "results.jsonl"
SUITE = os.environ["KILN_SUITE"]
counts = {}


def report(state, key, reason=""):
    counts[state] = counts.get(state, 0) + 1
    clean = re.sub(r"(?i)[a-z]:[\\/][^\r\n]*", "<path>", str(reason))[:300]
    with LOG.open("a", encoding="utf8") as f:
        print(json.dumps([state, key, clean]), file=f)


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def error(exc):
    parts = traceback.extract_tb(exc.__traceback__)
    return f"{type(exc).__name__} {exc} " + " ".join(
        f"{Path(x.filename).name}:{x.lineno}" for x in parts[-4:]
    )


class Skip(Exception):
    pass


def command(*args):
    proc = subprocess.run(
        args,
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=120,
        encoding="oem",
        errors="replace",
    )
    if proc.returncode:
        raise OSError(f"{args[0]} exit {proc.returncode}: {proc.stderr or proc.stdout}")
    return proc.stdout.strip()


def ps(code):
    return command(
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; " + code,
    )


def reg(machine_key, path, name):
    # Read through the native API. Preserve type and distinguish absence from errors.
    hive = 0x80000002 if machine_key else 0x80000001
    size, kind = ct.c_uint32(65536), ct.c_uint32()
    raw = ct.create_string_buffer(size.value)
    rc = ct.windll.advapi32.RegGetValueW(
        ct.c_void_p(ct.c_int32(hive).value),
        path,
        name,
        0x1FFFF | 0x10000000,
        ct.byref(kind),
        raw,
        ct.byref(size),
    )
    if rc in (2, 3):
        return None
    if rc:
        raise ct.WinError(rc)
    value = raw.raw[: size.value]
    if kind.value in (1, 2):
        data = value.decode("utf-16le").removesuffix("\0")
    elif kind.value == 3:
        data = value.hex()
    elif kind.value == 4:
        data = int.from_bytes(value, "little")
    else:
        raise ValueError(f"unsupported registry type {kind.value}")
    return [kind.value, data]


def dword(path, name):
    value = reg(True, path, name)
    if value is None:
        return None
    check(value[0] == 4, "DWORD required")
    return value[1]


SPI = {
    "MinAnimate": (72, 2, 1),
    "DragFullWindows": (38, 1, 0),
    "MenuShowDelay": (106, 1, 0),
    "extra:input-keyboard-repeat-rate": (10, 1, 0),
    "extra:input-keyboard-repeat-delay": (22, 1, 0),
    "extra:input-mouse-acceleration-off": (3, 3, 2),
    "extra:input-sticky-keys-shortcut": (58, 2, 1),
    "extra:input-filter-keys-shortcut": (50, 6, 1),
    "extra:input-toggle-keys-shortcut": (52, 2, 1),
    "extra:input-inactive-window-scroll-off": (0x201C, 1, 0),
}


def live(key):
    action, count, field = SPI[key]
    data = (ct.c_uint32 * count)()
    size = 4 * count if field == 1 else 0
    if size:
        data[0] = size
    check(ct.windll.user32.SystemParametersInfoW(action, size, data, 0), "SPI query failed")
    return tuple(data)


def read(s):
    mode, w = s.mode, s.where
    if mode in ("registry", "gpu", "startup"):
        return reg(False, *w)
    if mode == "hklm":
        return dword(*w)
    if mode == "service":
        path = "SYSTEM\\CurrentControlSet\\Services\\" + w
        start = dword(path, "Start")
        scm = re.search(r"START_TYPE\s*:\s*(\d+)", command("sc.exe", "qc", w))
        check(scm and int(scm[1]) == start, "SCM and registry disagree")
        return [start, dword(path, "DelayedAutoStart")]
    if mode == "plan":
        return re.search(r"[\da-fA-F-]{36}", command("powercfg.exe", "/getactivescheme"))[0].lower()
    if mode in ("index", "power"):
        option = s.control if mode == "index" else power_tuning._CONTROLS[w[1]]
        out = command("powercfg.exe", "/qh", w[0], option.group, option.guid)
        values = re.findall(r"Current (AC|DC) Power Setting Index:\s*0x(\w+)", out)
        check(len(values) == 2, "unrecognized powercfg output: " + out[-150:])
        return int(dict(values)["AC" if mode == "index" else w[2]], 16)
    if mode == "overlay":
        path = r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes"
        obj = reg(True, path, "ActiveOverlayAcPowerScheme")
        if not obj:
            raise Skip("no independent AC overlay GUID in PowerSchemes")
        return str(uuid.UUID(obj[1]))
    if mode == "pref":
        text = w.read_text("utf-8-sig")
        if w.suffix == ".json":
            return json.loads(text)["enableHardwareAcceleration"]
        return re.search(r"(?m)^\s*ui\.hardware_acceleration=(true|false)", text)[1] == "true"
    if mode == "ntfs":
        return int(
            re.search(r"=\s*([0-3])", command("fsutil.exe", "behavior", "query", "disablelastaccess"))[1]
        )
    if mode == "bcd":
        out = command("bcdedit.exe", "/enum", "{current}")
        value = re.search(r"(?im)^disabledynamictick\s+(yes|no)", out)
        return value[1].lower() == "yes" if value else None
    if mode == "feature":
        out = command(
            "dism.exe", "/English", "/online", "/Get-FeatureInfo", "/FeatureName:" + s.id.split(":")[1]
        )
        return re.search(r"(?m)^State\s*:\s*(.+)", out)[1].strip().replace(" ", "")
    if mode == "mma":
        v = ps("(Get-MMAgent)." + s.id.split(":")[1])
        check(v in ("True", "False"), "unknown MMAgent state")
        return v == "True"
    if mode == "hibernate":
        base = r"SYSTEM\CurrentControlSet\Control\Power"
        if not dword(base, "HibernateEnabled"):
            return None
        data = ct.create_string_buffer(256)
        check(ct.windll.powrprof.GetPwrCapabilities(data), "GetPwrCapabilities failed")
        return [data.raw[22], dword(base, "HiberFileSizePercent")]
    if mode in ("stack", "tcp"):
        if w == "rss":
            return ps("(Get-NetOffloadGlobalSetting).ReceiveSideScaling.ToString()")
        return ps("(Get-NetTCPSetting -SettingName Internet).AutoTuningLevelLocal.ToString()")
    if mode == "nic":
        guid, keyword, _ = w
        return int(
            ps(
                "$n=Get-NetAdapter | Where-Object {([guid]$_.InterfaceGuid).ToString() -eq '"
                + guid
                + "'}; ($n | Get-NetAdapterAdvancedProperty -AllProperties | Where-Object RegistryKeyword -eq '"
                + keyword
                + "').RegistryValue[0]"
            )
        )
    if mode == "dns":
        path = "SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters\\Interfaces\\{" + w + "}"
        value = reg(True, path, "NameServer")
        return re.findall(r"[0-9.]+", value[1]) if value else []
    raise Skip(f"No independent {mode} reader on this image")


def snapshot(s):
    value = read(s)
    extra = None
    if s.id in SPI:
        extra = live(s.id)
    elif s.mode == "pref":
        extra = s.where.read_bytes()
    elif s.mode == "ntfs":
        extra = dword(r"SYSTEM\CurrentControlSet\Control\FileSystem", "NtfsDisableLastAccessUpdate")
    elif s.mode == "dns":
        path = "SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters\\Interfaces\\{" + s.where + "}"
        extra = (
            reg(True, path, "NameServer"),
            ps(
                "$n=Get-NetAdapter | Where-Object {([guid]$_.InterfaceGuid).ToString() -eq '"
                + s.where
                + "'}; (Get-DnsClientServerAddress -AddressFamily IPv4 -InterfaceIndex $n.ifIndex).ServerAddresses"
            ),
        )
    elif s.mode == "hibernate":
        extra = [
            dword(r"SYSTEM\CurrentControlSet\Control\Power", k)
            for k in ("HibernateEnabled", "HiberFileSizePercent", "HiberFileType")
        ]
    return value, extra


def applied(c, original):
    s = c.setting
    now = read(s)
    if s.mode == "feature" and now == "DisablePending":
        raise Skip("feature requires a reboot to finish disabling")
    check(now == c.after, f"{label(s)} independent readback {now!r}, expected {c.after!r}")
    if s.id in SPI:
        expected = list(original[1])
        field = SPI[s.id][2]
        expected[field] = (
            expected[field] & ~4 if field == 1 and s.id != "MinAnimate" else int(c.after[1])
        )
        check(tuple(expected) == live(s.id), "SPI mismatch or unrelated desktop fields changed")
    if s.mode == "dns" and now:
        check(snapshot(s)[1][1].splitlines() == now, "DNS resolver list not effective")


def label(s):
    if s.mode in ("gpu", "startup", "toast"):
        return s.id.split(":")[0] + ":" + ("fixture" if s.mode == "startup" else s.id.split(":")[1])
    return s.id


def attempt(name, operation):
    try:
        detail = operation()
    except Skip as exc:
        report("SKIPPED", name, exc)
    except Exception as exc:
        report("FAIL", name, error(exc))
    else:
        report("PASS", name, detail or "")


def history():
    return engine.Journal(ROOT / ("case-" + uuid.uuid4().hex + ".json"))


def success(results, count, states):
    check(len(results) == count, f"expected {count} receipts, got {len(results)}")
    for r in results:
        check(r.state in states, f"{r.id} {r.state}: {r.message}")


def exercise(choices, *, batch=False):
    if not choices:
        raise Skip("no eligible changes on this image")
    journal = history()
    original = [snapshot(c.setting) for c in choices]
    for c, (value, _) in zip(choices, original):
        check(value == c.before, f"{label(c.setting)} baseline differs: {value!r} vs {c.before!r}")
        check(value != c.after, "no-op control")
    try:
        manual = choices[0].setting.tier == "manual"
        check(not manual or len(choices) == 1 and not batch, "manual item in batch")
        results = (
            workflows.apply_manual(journal, choices[0])
            if manual
            else workflows.apply_batch(journal, choices)
        )
        success(results, len(choices), ("effective", "stored", "restart pending"))
        for c, previous in zip(choices, original):
            applied(c, previous)
    finally:
        journal = engine.Journal(journal.path)
        rows = [r for r in journal.rows if r["state"] != "restored"]
        problems = []
        if rows:
            try:
                undone = (
                    workflows.undo_batch(journal, rows[0]["batch"])
                    if batch
                    else workflows.undo_item(journal, rows[0]["uid"])
                )
                success(undone, len(rows), ("restored",))
            except Exception as exc:
                problems.append("Undo " + error(exc))
        for c, previous in zip(choices, original):
            try:
                after = snapshot(c.setting)
                if c.setting.mode == "feature" and after[0] == "EnablePending":
                    if not problems:
                        raise Skip("feature restore needs reboot; exact original unverified")
                if after != previous:
                    problems.append(
                        f"{label(c.setting)} leftover {after[0]!r} vs {previous[0]!r} or collateral state changed"
                    )
            except Skip:
                raise
            except Exception as exc:
                problems.append(error(exc))
        check(not problems, " | ".join(reversed(problems)))
    if any(r.get("restore_pending") for r in journal.rows):
        raise Skip("Windows requires a restart to finish restoring the feature")
    if any(
        r.state == "restart pending" and c.setting.mode == "feature" for r, c in zip(results, choices)
    ):
        raise Skip("Windows required a restart to finish disabling the feature")
    return f"{len(choices)} controls, {sum(x[0] is None for x in original)} initially absent"


def interrupted(choices):
    picks = [c for c in choices if c.setting.mode == "hklm" and c.setting.tier != "manual"][:2]
    if len(picks) < 2:
        raise Skip("requires two approved machine controls")
    before = [snapshot(c.setting) for c in picks]
    journal = history()
    launch = elevation.launch
    handles = []

    def track(nonce):
        handle = launch(nonce)
        handles.append(ct.c_void_p(handle))
        return handle

    def interrupt(done, total, result):
        # Receipt 1 is durable, but the named pipe is still waiting for its ACK.
        check(done == 1 and total == 2 and len(handles) == 1, "unexpected progress")
        success([result], 1, ("stored", "effective", "restart pending"))
        applied(picks[0], before[0])
        kernel = ct.windll.kernel32
        check(kernel.TerminateProcess(handles[0], 73), "test helper did not terminate")
        check(kernel.WaitForSingleObject(handles[0], 10000) == 0, "test helper still running")

    elevation.launch = track
    try:
        try:
            workflows.apply_batch(journal, picks, progress=interrupt)
        except (OSError, EOFError):
            pass
        else:
            raise AssertionError("interrupted helper returned normally")
    finally:
        elevation.launch = launch
    journal = engine.Journal(journal.path)
    check(len(journal.rows) == 2, "missing durable intents")
    (pending,) = [r for r in journal.rows if r["state"] == "pending"]
    check(pending["id"] == picks[1].setting.id, "wrong control pending")
    check(snapshot(picks[1].setting) == before[1], "second control changed without ACK")
    applied(picks[0], before[0])
    workflows.reconcile(journal, pending["uid"])
    check(pending["state"] == "restored", "unissued intent still open")
    success(workflows.undo_batch(journal, pending["batch"]), 1, ("restored",))
    check(before == [snapshot(c.setting) for c in picks], "interrupted batch left changes")


def external(c):
    s = c.setting
    j = history()
    before = snapshot(s)
    (result,) = workflows.apply_batch(j, [c])
    success([result], 1, ("stored", "restart pending"))
    applied(c, before)
    other = next(v for v in (17, 18, 19) if [4, v] not in (c.before, c.after))
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, s.where[0], 0, winreg.KEY_SET_VALUE) as handle:
        try:
            winreg.SetValueEx(handle, s.where[1], 0, 4, other)
            (refused,) = workflows.undo_item(j, result.uid)
            check(
                refused.state == "externally changed" and read(s) == [4, other],
                "external value overwritten",
            )
        finally:
            winreg.SetValueEx(handle, s.where[1], 0, 4, c.after[1])
            success(workflows.undo_item(j, result.uid), 1, ("restored",))
    check(snapshot(s) == before, "external test left changes")


def denied():
    # A throwaway file denies replacement even with the VM's administrator token.
    path = ROOT / "readonly.json"
    path.write_bytes(b'{"enableHardwareAcceleration": true}')
    s = engine.Setting("DiscordFalse", "Apps", "Fixture", "", "", "", "pref", path, False)
    c = workflows.review(s)
    previous = snapshot(s)
    path.chmod(0o444)
    try:
        (r,) = workflows.apply_batch(history(), [c])
        check(
            r.state == "failed"
            and (
                "WinError 5" in r.message
                or "Permission denied" in r.message
                or "Access is denied" in r.message
            ),
            "missing access denial " + r.message,
        )
        check(snapshot(s) == previous, "denied edit changed the file")
    finally:
        path.chmod(0o666)
        path.unlink()


def negative(c):
    # Break just this copy. A fake positive receipt must not fool the real verifier.
    import copy
    from dataclasses import replace

    broken = copy.copy(c.setting)
    broken.write_checked = lambda *args: None
    broken.verify = lambda value: "stored"
    try:
        exercise([replace(c, setting=broken)])
    except AssertionError as exc:
        if "independent readback" not in str(exc):
            raise
        report("EXPECTED_FAIL", "deliberate no-op with forged success", exc)
        return
    raise AssertionError("broken writer escaped the verifier")


def incidents(plan):
    ordinary = next(
        c for c in plan.choices if c.setting.id in ("shell:StartupDelayInMSec", "shell:WaitForIdleState")
    )
    attempt("external change", lambda: external(ordinary))
    attempt("denied replacement", denied)
    attempt("negative control", lambda: negative(ordinary))
    attempt("interrupted helper", lambda: interrupted(plan.choices))


def process_state(pid):
    k = ct.windll.kernel32
    k.OpenProcess.restype = ct.c_void_p
    h = ct.c_void_p(k.OpenProcess(0x1000, False, pid))
    check(h, "test process unavailable")
    try:
        info = (ct.c_uint32 * 3)(1, 0, 0)
        if not k.GetProcessInformation(h, 4, info, ct.sizeof(info)):
            return k.GetPriorityClass(h), None, None
        return k.GetPriorityClass(h), info[1], info[2]
    finally:
        k.CloseHandle(h)


def boost_test(target, worker, audio):
    before = process_state(worker.pid)
    game_before = process_state(target.pid)
    check(before[0] not in (0, 64), "worker must start above IDLE")
    if before[1] is None:
        report("SKIPPED", "EcoQoS", "GetProcessInformation did not expose throttling")
        expected = (64, None, None)
    else:
        expected = (64, before[1] | 1, before[2] | 1)
    options = {} if audio else {"audio": set}
    session = boost.Session(
        target, [worker.path], poll=0.4, sample=0.5, path=ROOT / "boost.json", **options
    )
    session.start()
    try:
        for _ in range(100):
            if session.report().state != "starting":
                break
            time.sleep(0.1)
        check(session.report().state == "running", str(session.report().failed))
        check(
            process_state(worker.pid) == expected,
            "worker priority or EcoQoS unchanged",
        )
        check(process_state(target.pid) == game_before, "game priority changed")
    finally:
        final = session.stop()
        check(final.state == "finished" and not final.failed, str(final.failed))
        check(
            process_state(worker.pid) == before and process_state(target.pid) == game_before,
            "session leaked state",
        )
        check(not (ROOT / "boost.json").exists(), "unresolved session journal")


def frames(target, extra=()):
    if not (ROOT / "present.ready").exists():
        raise Skip("D3D11 WARP device or swap chain unavailable")
    exe = bench.find_presentmon()
    try:
        csv = bench.capture(
            target.pid, 8, ROOT / ("minimal.csv" if extra else "frames.csv"), exe=exe, extra=extra
        )
    except bench.CaptureError as exc:
        if exc.code in ("permission", "empty"):
            raise Skip(str(exc))
        raise
    try:
        data = bench.parse_csv(csv, pid=target.pid)
    except ValueError as exc:
        if "no frames" in str(exc):
            raise Skip("no presentation events for hidden WARP window")
        raise
    check(data.frames > 0 and data.app.lower() == target.name.lower(), "unexpected frame owner")
    return f"{data.frames} frames from the test process"


def game():
    processes = boost.table()
    targets = []
    for name in ("KilnTestGame", "KilnTestWorker"):
        pid = int(os.environ[name])
        proc = processes[pid]
        exe = ROOT / name / (name + ".exe")
        check(os.path.samefile(boost.image(pid, proc.created), exe), "unexpected test process")
        targets.append(boost.Game(pid, proc.created, proc.name, str(exe)))
    target, worker = targets
    check(
        sum(p.name.lower() == worker.name.lower() for p in processes.values()) == 1, "ambiguous worker"
    )
    if boost.audio_pids() is None:
        report("SKIPPED", "native audio detection", "no usable audio session on runner")
        attempt("Boost with test-owned silent worker", lambda: boost_test(target, worker, False))
    else:
        attempt("Boost with native audio", lambda: boost_test(target, worker, True))
    try:
        result = frames(target)
    except Skip as exc:
        report("SKIPPED", "PresentMon", exc)
        if (ROOT / "present.ready").exists():
            attempt(
                "PresentMon without display tracking",
                lambda: frames(target, ("--no_track_display", "--no_track_gpu")),
            )
    else:
        report("PASS", "PresentMon", result)


def lane(mode, key):
    if mode == "service":
        name = key.split(":", 1)[1]
        return (
            "service" + str(sorted(machine.SERVICE).index(name) % 3)
            if name in machine.SERVICE
            else "service0"
        )
    if mode == "dns":
        name = key.rsplit(":", 1)[-1]
        if name != "Automatic":
            return next("dns" + str(i) for i, pair in enumerate(netlab.PAIRS.values()) if name in pair)
    if mode == "nic":
        keyword = key.rsplit(":", 1)[-1]
        if keyword in machine.NIC:
            return "nic" + str(sorted(machine.NIC).index(keyword) % 3)
    if mode in ("stack", "nic", "dns", "tcp") or key in ("hklm:prefer4", "hklm:throttle"):
        return "network"
    if mode in ("feature", "mma", "hibernate", "ntfs", "bcd"):
        return "system"
    if mode == "hklm":
        return "machine"
    return "user"


def additional(plan, s):
    try:
        plan.choices.append(workflows.review(s))
    except (OSError, ValueError, RuntimeError) as exc:
        plan.blocked[s.id] = str(exc)


def network(plan):
    providers = ["Automatic"] if SUITE == "network" else list(netlab.PAIRS.values())[int(SUITE[-1])]
    stack = netlab.STACK if SUITE == "network" else {}
    try:
        adapter = netlab.adapter()
        check(adapter["physical"] and not adapter["managed"], "virtual or managed default adapter")
    except Exception as exc:
        for key in [*("dns:" + name for name in providers), *("stack:" + key for key in stack)]:
            report("SKIPPED", key, exc)
        return
    for key in stack:
        additional(plan, netlab.StackSetting(key))
    for name in providers:
        additional(plan, netlab.Resolver(adapter["guid"], name, adapter))


def missing(plan):
    fixture = "11111111-2222-3333-4444-555555555555"
    expected = {}
    for line in (Path(sys._MEIPASS) / "controls.jsonl").read_text("utf8").splitlines():
        key, mode, where, kind, target, tiers = json.loads(line)
        if mode in ("startup", "gpu", "dns", "stack") or key == "plan:" + fixture:
            continue
        if mode in ("index", "power"):
            key = key.replace(fixture, read_active())
        reason = {
            "driver": "no supported GPU driver exposed",
            "power": "capability or plan excludes target",
            "plan": "plan not installed",
            "pref": "app preference file absent",
        }.get(mode, "not offered by this Windows build or hardware")
        if key.startswith("toast:"):
            reason = "sender not registered"
        expected[key] = (mode, reason)
    for name in machine.SERVICE:
        expected["service:" + name] = ("service", "not installed or per-user template")
    for key in plan.blocked:
        if key.startswith("service:oem-"):
            expected[key] = ("service", "locked or unavailable OEM service")
    for name in machine.FEATURE:
        expected["feature:" + name] = ("feature", "not installed, disabled or non-leaf")
    for key in (
        "mma:MemoryCompression",
        "mma:PageCombining",
        "ntfs:lastaccess",
        "hibernate:off",
        "tcp:restricted",
    ):
        expected[key] = (key.partition(":")[0], "not offered by this image")
    for key in plan.blocked:
        if key.startswith(("nic:", "bcd:", "startup:", "stack:", "dns:", "power:", "hklm:", "index:")):
            expected[key] = (key.partition(":")[0], "unavailable")
    discovered = {c.setting.id for c in plan.choices}
    for key, (mode, fallback) in sorted(expected.items()):
        if lane(mode, key) == SUITE and key not in discovered:
            why = plan.blocked.get(key, plan.blocked.get(mode, fallback))
            report("SKIPPED", "startup entry" if mode == "startup" else key, why)
    if SUITE == "system" and not any(k.startswith("bcd:") for k in discovered | set(plan.blocked)):
        report("SKIPPED", "bcd", plan.blocked.get("bcd", "not supported on this device"))
    if SUITE.startswith("nic"):
        for name in machine.NIC:
            if lane("nic", "nic:" + name) == SUITE and not any(
                k.startswith("nic:") and k.endswith(":" + name) for k in discovered | set(plan.blocked)
            ):
                report("SKIPPED", "nic:" + name, plan.blocked.get("nic", "not exposed by adapter"))


@cache
def read_active():
    return re.search(r"[\da-fA-F-]{36}", command("powercfg.exe", "/getactivescheme"))[0].lower()


def controls(plan):
    if SUITE == "network" or SUITE.startswith("dns"):
        network(plan)
    if SUITE == "user":
        for mode in ("1", "2"):
            additional(plan, engine.gpu_item(sys.executable, mode))
        if not any(c.setting.mode == "startup" for c in plan.choices):
            report("SKIPPED", "startup", "no eligible Run entries")
    missing(plan)
    cases = [c for c in plan.choices if lane(c.setting.mode, c.setting.id) == SUITE]
    cases.sort(key=lambda c: c.setting.mode in ("nic", "dns", "feature"))
    report("INFO", "planned", len(cases))
    if SUITE == "user":
        check(len(cases) >= 20, "catalog scan lost most of its controls")
    for c in cases:
        if c.setting.mode == "feature":
            report("INFO", "checking", label(c.setting))
        attempt(label(c.setting), lambda: exercise([c]))
    if SUITE == "service0":
        attempt("seeded vendor service", seeded_service)
    if SUITE == "user":
        attempt("seeded startup approval", seeded_startup)
        seeded_preferences()


def seeded_service():
    """Exercise the last SCM check on a test-owned entry. No service binary is installed or started."""
    import oem

    name = "KilnFixture" + uuid.uuid4().hex
    dependent = name + "Consumer"
    binary = '"' + str(ROOT / "fixture-only.exe") + '"'
    command(
        "sc.exe",
        "create",
        name,
        "binPath=",
        binary,
        "start=",
        "delayed-auto",
        "DisplayName=",
        "HP Fixture",
    )
    try:
        plan = workflows.scan_plan()
        (item,) = [c for c in plan.choices if c.setting.mode == "service" and c.setting.where == name]
        check(
            item.setting.tier == "manual" and read(item.setting) == [2, 1],
            "missing delayed manual service",
        )
        exercise([item])
        command("sc.exe", "create", dependent, "binPath=", binary, "start=", "demand", "depend=", name)
        try:
            try:
                oem.check_dependents(name)
            except ValueError as exc:
                check("Other services" in str(exc), str(exc))
            else:
                raise AssertionError("SCM dependent was missed")
            check(item.setting.id in workflows.scan_plan().locked, "dependent did not lock service")
        finally:
            command("sc.exe", "delete", dependent)
        command("sc.exe", "config", name, "DisplayName=", "IntelVMDService")
        locked = workflows.scan_plan().locked
        check(
            item.setting.id in locked and "drives" in locked[item.setting.id].reason,
            "storage role not locked",
        )
        check(read(item.setting) == [2, 1], "startup or delayed flag changed")
        return "manual delayed start restored, SCM dependency and joined storage name locked"
    finally:
        command("sc.exe", "delete", name)


def seeded_startup():
    # A unique Run name on this disposable account, with no preexisting approval bytes.
    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    name = "KilnTest" + uuid.uuid4().hex
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as h:
        winreg.SetValueEx(h, name, 0, winreg.REG_SZ, '"' + sys.executable + '" --self-test')
        try:
            c = workflows.review(engine.startup_item(name, engine.startup()[name]))
            check(c.before is None, "unexpected test startup approval")
            return exercise([c])
        finally:
            winreg.DeleteValue(h, name)


def seeded_preferences():
    import catalog

    for s in catalog.catalog({}):
        if s.mode != "pref" or s.where.exists():
            continue
        s.where.parent.mkdir(parents=True, exist_ok=True)
        flag = not s.target
        data = (
            json.dumps({"enableHardwareAcceleration": flag, "other": "keep"}, indent=2)
            if s.where.suffix == ".json"
            else ("ui.hardware_acceleration=" + str(flag).lower() + "\r\nother=keep\r\n")
        )
        with s.where.open("xb") as f:
            f.write(data.encode())
        try:
            attempt("seeded " + s.id, lambda: exercise([workflows.review(s)]))
        finally:
            s.where.unlink()


def seeded():
    # Keep the stock result. Exercise Recommended on a real, explicitly disabled Game Mode too.
    import contextlib

    values = [
        (r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 0),
        (r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "HistoricalCaptureEnabled", 1),
        (r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 1),
        (r"System\GameConfigStore", "GameDVR_Enabled", 1),
    ]
    with contextlib.ExitStack() as stack:
        for path, name, value in values:
            old = reg(False, path, name)
            if old is not None and old[0] != winreg.REG_DWORD:
                raise Skip("unrecognized Game Mode fixture original")
            h = stack.enter_context(
                winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE)
            )
            winreg.SetValueEx(h, name, 0, winreg.REG_DWORD, value)
            if old is None:
                stack.callback(winreg.DeleteValue, h, name)
            else:
                stack.callback(winreg.SetValueEx, h, name, 0, *old)
        plan = workflows.scan_plan()
        group = [c for c in plan.choices if c.checked]
        check(
            {"AutoGameModeEnabled", "HistoricalCaptureEnabled"} <= {c.setting.id for c in group},
            "seeded controls missing",
        )
        for c in group:
            if c.setting.id in ("AutoGameModeEnabled", "HistoricalCaptureEnabled"):
                attempt("seeded " + c.setting.id, lambda: exercise([c]))
        return exercise(group, batch=True)


def batches(plan):
    for maximum in (False, True):
        name = "Maximum" if maximum else "Recommended"
        if maximum:
            plan = workflows.scan_plan(maximum=True)
        cases = [c for c in plan.choices if c.checked]
        report("INFO", name + " selection", [label(c.setting) for c in cases])
        attempt(name, lambda: exercise(cases, batch=True))
    attempt("seeded Recommended", seeded)


def run():
    if SUITE == "game":
        return game()
    plan = workflows.scan_plan(privileged=SUITE == "system")
    if SUITE == "system":
        check("administrator" not in plan.blocked, plan.blocked.get("administrator"))
        report("PASS", "packaged helper scan")
    if SUITE == "incidents":
        incidents(plan)
    elif SUITE == "batches":
        batches(plan)
    else:
        controls(plan)


def main():
    try:
        check(ct.windll.shell32.IsUserAnAdmin(), "administrator token unavailable")
        check(not LOG.exists(), "runner must start clean")
        report("INFO", "build", str(sys.getwindowsversion().build))
        state = elevation.consent()
        if SUITE == "system":
            report("INFO", "UAC for administrator token", state)
            check(state == elevation.SILENT, "unexpected consent for elevated token")
        with elevation.reviewed(state):
            run()
    except Exception as exc:
        report("FAIL", "harness", error(exc))
    report("SUMMARY", SUITE, dict(counts))
    return int(bool(counts.get("FAIL")) or not (counts.get("PASS") or counts.get("SKIPPED")))
