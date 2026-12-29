"""One packaged helper per reviewed machine batch. No pickle or script transport."""

import _winapi as win
import ctypes as c
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import winreg as reg
from contextlib import contextmanager
from contextvars import ContextVar
from ctypes import wintypes as wt
from multiprocessing.connection import PipeConnection
from pathlib import Path

import psutil

import engine

LIMIT = 512 * 1024
MAX_ITEMS = 256
_running = False
kernel = c.WinDLL("kernel32", use_last_error=True)
shell = c.WinDLL("shell32", use_last_error=True)


POLICIES = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
ASKS, SILENT, REFUSES, UNKNOWN = "asks", "silent", "refuses", "unknown"


def _token():
    """(already an administrator, kind of token). Kinds: 1 not split by UAC, 2 full, 3 limited."""
    advapi = c.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wt.HANDLE
    advapi.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, c.POINTER(wt.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wt.HANDLE, c.c_int, c.c_void_p, wt.DWORD, c.POINTER(wt.DWORD)]
    handle, size, found = wt.HANDLE(), wt.DWORD(), []
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, c.byref(handle)):  # TOKEN_QUERY
        raise c.WinError(c.get_last_error())
    try:
        for item in (20, 18):  # TokenElevation, TokenElevationType
            value = wt.DWORD()
            if not advapi.GetTokenInformation(handle, item, c.byref(value), 4, c.byref(size)):
                raise c.WinError(c.get_last_error())
            found.append(value.value)
    finally:
        win.CloseHandle(handle.value)
    return bool(found[0]), found[1]


def _policy(name):
    """One User Account Control value, or None when it is not there. Read only: Kiln never writes these."""
    try:
        with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, POLICIES, 0, reg.KEY_READ | reg.KEY_WOW64_64KEY) as key:
            value, kind = reg.QueryValueEx(key, name)
    except FileNotFoundError:
        return None
    if kind != reg.REG_DWORD:
        raise ValueError("Unexpected policy type.")
    return value


def consent():
    """What Windows does when Kiln asks for its administrator helper. In doubt, UNKNOWN.

    ASKS shows a prompt, SILENT starts the helper with no prompt, REFUSES turns it down with no prompt.
    """
    try:
        admin, kind = _token()
        if admin:
            return SILENT  # Kiln itself was opened as administrator, and the helper inherits that.
        # A changed EnableLUA waits for a restart. The other two are newer or stricter modes with their own rules.
        if _policy("EnableLUA") != 1 or _policy("ValidateAdminCodeSignatures") or (_policy("TypeOfAdminApprovalMode") or 0) > 1:
            return UNKNOWN
        if kind == 3:
            answers, value = {0: SILENT, **dict.fromkeys(range(1, 6), ASKS)}, _policy("ConsentPromptBehaviorAdmin")
        elif kind == 1:
            answers, value = {0: REFUSES, 1: ASKS, 3: ASKS}, _policy("ConsentPromptBehaviorUser")
        else:
            return UNKNOWN
        return answers.get(value, UNKNOWN)
    except (OSError, ValueError, AttributeError):
        return UNKNOWN


class ApprovalChanged(PermissionError):
    """Windows would now start the helper in another way than the person was told."""

    def __init__(self):
        super().__init__(CHANGED)


CHANGED = "Windows now handles approval differently than Kiln said. The administrator part was not started."
_reviewed = ContextVar("reviewed", default="")


@contextmanager
def reviewed(state):
    """The answer of consent() that the person saw before they pressed the button. It goes along with the work."""
    token = _reviewed.set(state)
    try:
        yield
    finally:
        _reviewed.reset(token)


def check_reviewed(*, early=False):
    """Stop unless Windows still answers the way the person was told. `early` lets work without a review pass:
    the check right before the helper starts is the one that counts, and it always wants a review."""
    state = _reviewed.get()
    if state != consent() if state else not early:
        raise ApprovalChanged


def authorized():
    return _running and getattr(sys, "frozen", False) and shell.IsUserAnAdmin()


def encode(data):
    raw = json.dumps(data, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()
    if len(raw) > LIMIT:
        raise ValueError("Administrator message is too large.")
    return raw


def fingerprint(item, before):
    return hashlib.sha256(
        encode(
            [
                item.id,
                item.tier == "manual",
                getattr(item, "driver", None),
                getattr(item, "reviewed", None),
                before,
                item.wanted(before),
            ]
        )
    ).hexdigest()


def validate(data):
    if type(data) is not dict or set(data) != {"verb", "items"}:
        raise ValueError("Invalid batch.")
    verb, items = data["verb"], data["items"]
    if (
        verb not in ("scan", "apply", "manual", "undo", "restore", "reconcile")
        or type(items) is not list
    ):
        raise ValueError("Invalid operation.")
    if len(items) > MAX_ITEMS or (verb == "scan") != (not items):
        raise ValueError("Invalid batch size.")
    if verb in ("manual", "restore") and len(items) != 1:
        raise ValueError("Review each manual action separately.")
    seen = set()
    for entry in items:
        fields = {"id", "uid"} if verb in ("undo", "restore", "reconcile") else {"id", "uid", "review"}
        if (
            type(entry) is not dict
            or set(entry) != fields
            or any(type(v) is not str for v in entry.values())
        ):
            raise ValueError("Invalid operation fields.")
        if not re.fullmatch(r"[a-zA-Z0-9:*_.-]{1,150}", entry["id"]) or not re.fullmatch(
            "[a-f0-9]{32}", entry["uid"]
        ):
            raise ValueError("Invalid identifier.")
        if "review" in entry and not re.fullmatch("[a-f0-9]{64}", entry["review"]):
            raise ValueError("Invalid review.")
        if entry["uid"] in seen or entry["id"] in seen:
            raise ValueError("Duplicate operation.")
        seen.update((entry["id"], entry["uid"]))
    return verb, items


def wire(item):
    return {
        key: getattr(item, key)
        for key in (
            "id",
            "title",
            "why",
            "mode",
            "tier",
            "activation",
            "cost",
            "evidence",
            "target",
            "observed",
            "impact",
        )
    }


def dispatch(data, inventory, history=None):
    """Inject inventory and storage for isolated tests. Resolve everything on this side."""
    verb, entries = validate(data)
    undo = verb in ("undo", "restore", "reconcile")
    choices, blocked = inventory(undo)
    if verb == "scan":
        yield {"settings": [wire(s) for s in choices.values()], "blocked": blocked}
        return
    for request in entries:
        key, uid = request["id"], request["uid"]
        try:
            item = choices.get(key)
            if key.startswith(("dns:", "stack:")):
                import netlab

                if undo:
                    if not any(r["uid"] == uid and r["id"] == key for r in history.rows):
                        raise ValueError("No protected network intent.")
                    item = netlab.resolve(key)
                    item.recovering = True
                else:
                    info = netlab.adapter()
                    if info["managed"] or not info["physical"]:
                        raise ValueError("Unavailable or managed network.")
                    if key.startswith("dns:"):
                        item = netlab.Resolver(info["guid"], key.split(":")[-1], info)
                    else:
                        item = netlab.resolve(key)
                if not item or item.id != key:
                    raise ValueError("Unexpected network control.")
                item.scope, item.activation = "machine", "reconnect"
            if not item or item.scope != "machine":
                raise ValueError(blocked.get(key, "Machine control unavailable."))
            row = next((r for r in history.rows if r["uid"] == uid), None)
            if undo:
                if not row and verb == "reconcile":
                    yield {
                        "uid": uid,
                        "state": "absent",
                        "message": "No protected intent. No write was authorized.",
                    }
                    continue
                if not row:
                    # A lost response before the durable intent cannot have mutated this control.
                    raise ValueError("No matching protected history entry.")
                if row["id"] != key or (row.get("tier") == "manual" and verb == "undo"):
                    raise ValueError("Invalid protected restore request.")
                if row["state"] != "restored":
                    if verb == "reconcile":
                        history.reconcile(item, row)
                        if row["verification"] == "failed":
                            raise ValueError(row["error"])
                    else:
                        history.undo(item, row)
            else:
                if row or (item.tier == "manual") != (verb == "manual"):
                    raise ValueError("Invalid batch or previously used identifier.")
                before = item.read()
                if not secrets.compare_digest(request["review"], fingerprint(item, before)):
                    raise ValueError("Machine setting changed during review.")
                row = history.apply(item, before, uid=uid)
            result = {"uid": uid, "state": row["verification"], "message": ""}
            if row.get("restore_pending"):
                result.update(
                    restore_pending=row["restore_pending"],
                    message="Restoration needs a Windows restart.",
                )
        except engine.StorageError:
            raise
        except Exception as exc:
            pending = any(r["uid"] == uid and r["state"] == "pending" for r in history.rows)
            result = {"uid": uid, "state": "failed", "message": str(exc)[:500], "pending": pending}
        yield result


def inventory(restoring, requested=None):
    import machine
    import tuning

    pc, blocked = machine.capabilities(), {}
    # A service edit should not wait for DISM, network or graphics discovery.
    # IDs only narrow discovery. All policy and device checks still run on this side.
    modes = None if requested is None else {key.partition(":")[0] for key in requested}
    if modes is None or modes & {"hklm", "tcp", "driver", "bcd", "nic"}:
        tuning.network_capabilities(pc, blocked)
    items = {
        s.id: s
        for s in machine.discover(pc, blocked, privileged=True, restoring=restoring, requested=requested)
    }
    if modes is None or "driver" in modes:
        items.update(tuning.admin_drivers(pc, blocked, restoring))
    return items, blocked


def receive(pipe, timeout=60):
    if not pipe.poll(timeout):
        raise TimeoutError("Administrator session timed out.")
    return json.loads(pipe.recv_bytes(LIMIT))


def address(nonce):
    if not re.fullmatch("[0-9a-f]{64}", nonce):
        raise ValueError("Invalid session.")
    return r"\\.\pipe\Kiln-" + nonce


def session(pid):
    value = wt.DWORD()
    if not kernel.ProcessIdToSessionId(pid, c.byref(value)):
        raise c.WinError(c.get_last_error())
    return value.value


def peer(pipe, expected, *, server):
    pid = wt.DWORD()
    get_pid = kernel.GetNamedPipeServerProcessId if server else kernel.GetNamedPipeClientProcessId
    if not get_pid(wt.HANDLE(pipe.fileno()), c.byref(pid)) or pid.value != expected:
        raise PermissionError("Unexpected pipe peer.")
    if session(expected) != session(os.getpid()) or not os.path.samefile(
        psutil.Process(expected).exe(), sys.executable
    ):
        raise PermissionError("Unexpected session or executable.")


class ExecuteInfo(c.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("mask", wt.ULONG),
        ("hwnd", wt.HWND),
        ("verb", wt.LPCWSTR),
        ("file", wt.LPCWSTR),
        ("args", wt.LPCWSTR),
        ("directory", wt.LPCWSTR),
        ("show", c.c_int),
        ("instance", wt.HINSTANCE),
        ("ids", c.c_void_p),
        ("cls", wt.LPCWSTR),
        ("key", wt.HKEY),
        ("hotkey", wt.DWORD),
        ("icon", wt.HANDLE),
        ("process", wt.HANDLE),
    ]


def launch(nonce):
    info = ExecuteInfo(
        c.sizeof(ExecuteInfo),
        0x40 | 0x400 | 0x100,
        None,
        "runas",
        sys.executable,
        f"--kiln-helper {os.getpid()} {nonce}",
        str(engine.SYSTEM),
        0,
    )
    if not shell.ShellExecuteExW(c.byref(info)) or not info.process:
        raise c.WinError(c.get_last_error())
    return info.process


def exchange(request):
    validate(request)
    if not getattr(sys, "frozen", False) or Path(sys.executable).name.lower() != "kiln.exe":
        raise PermissionError("Administrator actions require packaged Kiln.exe.")
    nonce = secrets.token_hex(32)
    # Deny replacement of the image while the UAC prompt is outstanding.
    image = win.CreateFile(sys.executable, win.GENERIC_READ, 1, 0, win.OPEN_EXISTING, 0, 0)
    try:
        flags = win.PIPE_ACCESS_DUPLEX | win.FILE_FLAG_FIRST_PIPE_INSTANCE | win.FILE_FLAG_OVERLAPPED
        mode = win.PIPE_TYPE_MESSAGE | win.PIPE_READMODE_MESSAGE | 8  # PIPE_REJECT_REMOTE_CLIENTS
        with PipeConnection(
            win.CreateNamedPipe(address(nonce), flags, mode, 1, LIMIT, LIMIT, 0, 0)
        ) as pipe:
            ov = win.ConnectNamedPipe(pipe.fileno(), overlapped=True)
            process = None
            try:
                check_reviewed()  # As late as possible: the work may have waited, and the setting can change any time.
                process = launch(nonce)
                if win.WaitForMultipleObjects([ov.event, process], False, 60000) != win.WAIT_OBJECT_0:
                    raise ConnectionError("The administrator process did not connect.")
                if ov.GetOverlappedResult(True)[1]:
                    raise ConnectionError("Administrator connection failed.")
                peer(pipe, kernel.GetProcessId(wt.HANDLE(process)), server=False)
                if receive(pipe) != nonce:
                    raise PermissionError("Wrong session.")
                pipe.send_bytes(encode(request))
                for _ in range(len(request["items"]) or 1):
                    result = receive(pipe, 600)
                    if "fatal" in result:
                        raise engine.StorageError(result["fatal"])
                    yield result
                    # Do not advance until the caller has saved its receipt.
                    pipe.send_bytes(b"true")
            finally:
                ov.cancel()
                ov.GetOverlappedResult(True)
                if process:
                    win.CloseHandle(process)
    finally:
        win.CloseHandle(image)


@contextmanager
def protected_history():
    base = c.create_unicode_buffer(32768)
    if shell.SHGetFolderPathW(None, 0x26, None, 0, base):  # CSIDL_PROGRAM_FILES
        raise OSError("Cannot locate Program Files.")
    root = Path(base.value) / "Kiln.MachineHistory"
    root.mkdir(exist_ok=True)
    if root.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise PermissionError("Untrusted History directory.")
    # Program Files must have its normal protected ACL. Reject writable vendor directories.
    engine.powershell(r"""
$dir=[IO.Path]::Combine([Environment]::GetFolderPath('ProgramFiles'),'Kiln.MachineHistory')
$acl=Get-Acl -LiteralPath $dir
$trusted=@('S-1-5-18','S-1-5-32-544')
if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $trusted) {throw 'Untrusted history owner'}
foreach ($ace in $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
 if ($ace.AccessControlType -eq 'Allow' -and ($ace.FileSystemRights.value__ -band 0xD0156) -and
    $ace.IdentityReference.Value -notin $trusted -and $ace.IdentityReference.Value -ne 'S-1-3-0' -and
    $ace.IdentityReference.Value -ne 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464') {throw 'Untrusted history permissions'}
}
""")
    lock = win.CreateFile(str(root / "writer.lock"), win.GENERIC_WRITE, 0, 0, 4, 0x200000, 0)
    try:
        path = root / "history.json"
        if path.exists() and (
            path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or path.stat().st_nlink != 1
        ):
            raise PermissionError("Unsafe machine History file.")
        yield engine.Journal(path)
    finally:
        win.CloseHandle(lock)


def helper(parent, nonce):
    try:
        return _serve(parent, nonce)
    except (OSError, EOFError, ValueError, TimeoutError, psutil.Error):
        return 2


def _serve(parent, nonce):
    global _running
    if not getattr(sys, "frozen", False) or not shell.IsUserAnAdmin():
        return 2
    if not re.fullmatch("[0-9]{1,10}", parent):
        return 2
    # SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION prevents server impersonation.
    handle = win.CreateFile(
        address(nonce),
        win.GENERIC_READ | win.GENERIC_WRITE,
        0,
        0,
        win.OPEN_EXISTING,
        win.FILE_FLAG_OVERLAPPED | 0x110000,
        0,
    )
    with PipeConnection(handle) as pipe:
        win.SetNamedPipeHandleState(handle, win.PIPE_READMODE_MESSAGE, None, None)
        peer(pipe, int(parent), server=True)
        pipe.send_bytes(encode(nonce))
        request = receive(pipe)
        verb, entries = validate(request)
        try:
            if verb == "scan":
                pipe.send_bytes(encode(next(dispatch(request, inventory))))
                receive(pipe)
            else:
                with protected_history() as history:
                    _running = True
                    requested = {entry["id"] for entry in entries}
                    for response in dispatch(request, lambda undo: inventory(undo, requested), history):
                        pipe.send_bytes(encode(response))
                        if receive(pipe) is not True:
                            return 2
        except (BrokenPipeError, EOFError, ConnectionError):
            return 2
        except Exception as exc:
            pipe.send_bytes(encode({"fatal": str(exc)[:500]}))
            return 1
        finally:
            _running = False
    return 0
