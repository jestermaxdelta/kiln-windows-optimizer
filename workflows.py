"""Synchronous, UI-independent review, apply, verification and recovery API."""

import uuid
from dataclasses import dataclass, field, replace

import psutil

import catalog
import desktop
import elevation
import engine
import machine
import power_tuning
import tuning


@dataclass(frozen=True)
class Choice:
    setting: engine.Setting
    before: object
    after: object
    checked: bool = False


@dataclass
class Plan:
    choices: list = field(default_factory=list)
    blocked: dict = field(default_factory=dict)
    left_out: dict = field(default_factory=lambda: tuning.LEFT_OUT.copy())
    advice: dict = field(default_factory=dict)
    seen: dict = field(default_factory=dict)  # Settings behind `blocked`, as far as they were built
    locked: dict = field(default_factory=dict)  # Intel and HP services that must stay on


@dataclass(frozen=True)
class Result:
    id: str
    state: str
    message: str
    uid: str | None
    batch: str | None


def review(setting, *, maximum=False, before=...):
    if before is ...:
        before = setting.read()
    after = setting.wanted(before)
    if before == after:
        raise ValueError("Already set.")
    checked = setting.tier == "core" or maximum and setting.tier == "max"
    if setting.mode == "plan":
        # Plan switching and editing the active plan cannot share a batch.
        checked = checked and setting.target == tuning.BALANCED and before == tuning.SAVER
    if setting.mode == "driver" and setting.vendor == "nv":
        if before[0] == after[0]:
            raise ValueError("Already effective or inherited.")
    if setting.id in desktop.FIELDS:
        live = desktop.snapshot(setting.id)[2]
        value = desktop.field(setting.id, after)
        if live == value or setting.id == "MenuShowDelay" and live < value:
            raise ValueError("Already effective or faster.")
    if setting.id == "AutoGameModeEnabled" and before != [4, 0]:
        raise ValueError("Windows default. No evidence that Game Mode is off.")
    return Choice(setting, before, after, bool(checked))


def remote_item(record):
    s = engine.Setting(
        record["id"],
        "System",
        record["title"],
        record["why"],
        record["mode"],
        "settings",
        record["mode"],
        record["id"],
        record["target"],
        tier=record["tier"],
        scope="machine",
        activation=record["activation"],
        cost=record["cost"],
        evidence=tuple(record["evidence"]),
        impact=record["impact"],
    )
    s.observed = record["observed"]
    s.describe = lambda v: machine.Machine.describe(s, v)
    s.location = lambda: s.id
    return s


def scan_plan(pc=None, *, maximum=False, privileged=False):
    plan = Plan()
    pc = {**machine.capabilities(), **(pc or {})}
    blocked = plan.blocked
    tuning.network_capabilities(pc, blocked)
    if "capture" not in pc:
        try:
            pc["capture"] = engine.registry(engine.CV + r"\GameDVR", "AppCaptureEnabled") == [
                4,
                1,
            ] and engine.registry(r"System\GameConfigStore", "GameDVR_Enabled") == [4, 1]
        except OSError as exc:
            blocked["capture"] = str(exc)

    if pc["small"]:
        plan.advice["background"] = (
            "Check memory use by app. Restrict unused Store apps individually to keep mail and notifications working."
        )
    if (pc.get("storage") or {}).get("spinning") is True:
        plan.advice["storage"] = (
            "Check disk activity during sign-in. An SSD can shorten launches if the hard disk is busy."
        )
    if pc.get("slow_link") and pc.get("managed") is False:
        plan.advice["delivery"] = (
            "Check update traffic before limiting it. A slow adapter alone does not prove congestion."
        )

    def add(s):
        try:
            if not s.applies(pc):
                raise ValueError("Hardware or workload requirement not confirmed.")
            before = getattr(s, "observed", ...)
            if before is ...:
                before = s.read()
            if s.mode == "overlay" and power_tuning._active() != tuning.BALANCED:
                raise ValueError("Requires Balanced on AC power.")
            if s.mode == "pref" and before is None:
                raise ValueError("No recognized preference in this version.")
            if s.mode == "startup":
                if s.describe(before) == "Disabled":
                    raise ValueError("Already disabled.")
                if tuning.launcher(s):
                    s.impact = 89
                    s.cost = "Optional launcher. Updates and logins wait until you open it."
                    plan.advice["startup"] = (
                        "Choose launchers you do not need at sign-in. Check Startup impact in Task Manager."
                    )
            if s.id == tuning.RESTART_APPS:
                if before != [4, 1]:
                    raise ValueError("No explicit request to restart apps.")
                if pc["small"]:
                    s.tier, s.impact = "core", 65
                else:
                    plan.advice["restart"] = (
                        "Review automatic app reopening if restoring your workspace delays sign-in."
                    )
            if (
                s.mode == "plan"
                and s.target == tuning.BALANCED
                and before == tuning.SAVER
                and pc["ac"]
                and pc.get("managed") is False
            ):
                s.tier, s.impact = "core", 95
                s.why = "Leave Power saver while plugged in. Rescan the Balanced plan afterwards."
                s.cost = "Switches battery settings too. Keep Power saver if you need its limits."
            if s.mode == "index" and s.key == "boost" and before > s.target:
                s.tier = "experimental"
            if s.id == "HistoricalCaptureEnabled" and before != [4, 1]:
                raise ValueError("No explicit background capture request.")
            if s.id in ("MinAnimate", "EnableTransparency", "TaskbarAnimations") and before is None:
                raise ValueError("Default unknown.")
            plan.choices.append(review(s, maximum=maximum, before=before))
        except Exception as exc:
            plan.seen[s.id] = s
            blocked[s.id] = str(exc) + (" " + s.cost if s.tier == "manual" else "")

    try:
        schemes = engine.plans()
    except Exception as exc:
        schemes = {}
        blocked["plans"] = str(exc)
    for s in catalog.catalog(schemes):
        add(tuning.classify(s, pc))
    for s in tuning.user_extras(pc):
        add(s)
    add(tuning.Overlay())
    try:
        for s in power_tuning.discover():
            add(tuning.classify(s, pc))
        active = power_tuning._active()
        for key in tuning.INDEX:
            index = tuning.Index(active, key)
            index.cooling_confirmed = pc.get("cooling_confirmed", False)
            add(tuning.classify(index, pc))
    except Exception as exc:
        blocked["power"] = str(exc)
    try:
        for s in tuning.drivers(pc, blocked):
            add(s)
    except Exception as exc:
        blocked["nv"] = str(exc)
    for s in machine.discover(pc, blocked):
        add(s)
    plan.locked = pc.pop("locked_services", {})
    if privileged:
        try:
            (response,) = elevation.exchange({"verb": "scan", "items": []})
            for key in ("feature", "mma:MemoryCompression", "mma:PageCombining", "bcd"):
                blocked.pop(key, None)
            blocked.update(response["blocked"])
            for record in response["settings"]:
                if record["mode"] in ("feature", "mma", "bcd"):
                    add(remote_item(record))
        except Exception as exc:
            blocked["administrator"] = str(exc)
    if any(c.checked and c.setting.mode == "plan" for c in plan.choices):
        plan.advice["power"] = "Rescan after switching plans. The old plan's controls are deselected."
        plan.choices = _one_plan(plan.choices)
    plan.choices.sort(key=lambda choice: (-choice.setting.impact, choice.setting.title.casefold()))
    return plan


def _one_plan(choices):
    """Switching the power plan rules out editing the old one in the same batch."""
    if not any(c.checked and c.setting.mode == "plan" for c in choices):
        return choices
    return [
        replace(c, checked=False) if c.setting.mode in ("index", "overlay", "power") else c
        for c in choices
    ]


def select(plan, *, maximum=False):
    """The same choices with the ticks scan_plan(maximum=...) gives them, without a second scan."""

    def tick(choice):
        try:
            return review(choice.setting, maximum=maximum, before=choice.before)
        except (OSError, ValueError, RuntimeError):
            return replace(choice, checked=False)

    return _one_plan([tick(c) for c in plan.choices])


def _report(history, request, rows, emit):
    responses = elevation.exchange(request)
    count = 0
    for response in responses:
        if count >= len(rows) or response["uid"] != rows[count]["uid"]:
            raise ConnectionError("Unexpected administrator receipt. Check History.")
        row = rows[count]
        count += 1
        state, message = response["state"], response["message"]
        if state == "absent" and request["verb"] == "reconcile" and row["state"] == "pending":
            history.update(row, state="restored", verification="failed", error=message)
            state = "failed"
        elif state == "externally changed" and request["verb"] == "reconcile":
            history.update(row, verification=state)
        elif state == "failed":
            if request["verb"] in ("manual", "apply"):
                history.update(
                    row,
                    state="pending" if response.get("pending") else "restored",
                    verification="failed",
                    error=message,
                )
        elif state in ("effective", "stored", "restart pending", "restored"):
            history.update(
                row,
                state="restored" if state == "restored" else "applied",
                verification=state,
                restore_pending=response.get("restore_pending"),
            )
        else:
            raise ConnectionError("Invalid administrator receipt.")
        emit(Result(row["id"], state, message, row["uid"], row["batch"]))
    if count != len(rows):
        raise ConnectionError("Administrator disconnected. Reconcile pending edits in History.")


def elevates(row):
    """Undoing this needs an administrator. DNS and TCP changes from version one have no scope, but do too."""
    return row.get("scope") == "machine" or row["id"].startswith(("dns:", "stack:"))


def _emit(results, total, progress):
    def emit(result):
        results.append(result)
        if progress:
            progress(len(results), total, result)

    return emit


def _error(key, exc, uid, batch):
    message = str(exc)
    state = (
        "externally changed"
        if "changed" in message.lower() or "outside this edit" in message.lower()
        else "failed"
    )
    return Result(key, state, message, uid, batch)


@engine.serialized
def _apply(history, choices, progress, manual):
    if len(choices) > elevation.MAX_ITEMS or manual and len(choices) != 1:
        raise ValueError("Invalid batch size.")
    controls = set()
    for c in choices:
        s = c.setting
        if (s.tier == "manual") != manual:
            raise ValueError("Manual changes require their own warning and confirmation.")
        control = engine.control_key(s)
        if control in controls:
            raise ValueError("Select only one target per control.")
        controls.add(control)
    if any(c.setting.mode == "plan" for c in choices) and any(
        c.setting.mode in ("index", "overlay", "power") for c in choices
    ):
        raise ValueError("Select a plan first, then rescan its controls.")
    if any(c.setting.scope == "machine" or c.setting.mode in ("dns", "stack", "driver") for c in choices):
        elevation.check_reviewed(early=True)  # Before the first change, so the whole plan goes back to review.
    results, remote, batch = [], [], uuid.uuid4().hex
    emit = _emit(results, len(choices), progress)
    for c in choices:
        s, uid = c.setting, uuid.uuid4().hex
        try:
            if (
                s.tier in ("core", "max")
                and s.mode in ("power", "plan")
                and not machine.capabilities()["ac"]
            ):
                raise ValueError("Power source changed. Review again while plugged in.")
            history.available(s)
            if s.wanted(c.before) != c.after or c.before == c.after:
                raise ValueError("Choice changed. Review again.")
            if s.mode in ("dns", "stack"):
                s.scope, s.activation = "machine", "reconnect"
            if s.scope == "machine":
                remote.append((c, uid))
                continue
            try:
                row = history.apply(
                    s, c.before, None if manual else batch, None if manual else len(choices), uid=uid
                )
            except PermissionError:
                if s.mode != "driver" or s.vendor != "nv" or s.read() != c.before:
                    raise
                failed = next((r for r in history.rows if r["uid"] == uid), None)
                if not failed:
                    raise
                history.update(failed, state="restored", verification="failed", batch=None)
                remote.append((c, uuid.uuid4().hex))
                continue
            result = Result(s.id, row["verification"], "", uid, row["batch"])
        except engine.StorageError:
            raise
        except Exception as exc:
            result = _error(
                s.id, exc, uid if any(r["uid"] == uid for r in history.rows) else None, batch
            )
        emit(result)
    if remote:
        rows, entries = [], []
        for c, uid in remote:
            s = c.setting
            row = dict(
                uid=uid,
                id=s.id,
                before=c.before,
                after=c.after,
                state="pending",
                title=s.title,
                control=engine.control_key(s),
                tier=s.tier,
                scope="machine",
                activation=s.activation,
                batch=batch,
                batch_size=len(choices),
                version=2,
                when=int(engine.time.time()),
                boot=int(psutil.boot_time()),
            )
            entries.append(dict(id=s.id, uid=uid, review=elevation.fingerprint(s, c.before)))
            history.insert(row)
            rows.append(row)
        try:
            _report(history, dict(verb="manual" if manual else "apply", items=entries), rows, emit)
        except (PermissionError, OSError) as exc:
            if isinstance(exc, engine.StorageError) or not (
                isinstance(exc, PermissionError) or getattr(exc, "winerror", 0) == 1223
            ):
                raise
            for row in rows:
                if row["state"] == "pending":
                    history.update(row, state="restored", verification="failed", error=str(exc))
                    emit(_error(row["id"], exc, row["uid"], batch))
    return results


def apply_batch(history, choices, progress=None):
    return _apply(history, list(choices), progress, False)


def apply_manual(history, choice, progress=None):
    return _apply(history, [choice], progress, True)


@engine.serialized
def _undo(history, rows, progress, individual):
    if not rows:
        raise ValueError("No matching outstanding change.")
    if not individual and any(r.get("tier") == "manual" for r in rows):
        raise ValueError("Restore manual changes individually.")
    if any(map(elevates, rows)):
        elevation.check_reviewed(early=True)
    results, remote = [], []
    emit = _emit(results, len(rows), progress)
    for row in rows:
        if row.get("scope") == "machine":
            remote.append(row)
            continue
        try:
            item = engine.resolve(row["id"], [])
            if not item:
                raise ValueError("Original setting unavailable.")
            history.undo(item, row)
            result = Result(item.id, "restored", "", row["uid"], row.get("batch"))
        except engine.StorageError:
            raise
        except Exception as exc:
            result = _error(row["id"], exc, row["uid"], row.get("batch"))
        emit(result)
    if remote:
        entries = [dict(id=r["id"], uid=r["uid"]) for r in remote]
        _report(history, dict(verb="restore" if individual else "undo", items=entries), remote, emit)
    return results


def undo_item(history, uid, progress=None):
    return _undo(
        history,
        [r for r in history.rows if r["uid"] == uid and r["state"] != "restored"],
        progress,
        True,
    )


def undo_batch(history, batch, progress=None):
    return _undo(
        history,
        [r for r in history.rows if batch and r.get("batch") == batch and r["state"] != "restored"],
        progress,
        False,
    )


@engine.serialized
def reconcile(history, uid):
    row = next((r for r in history.rows if r["uid"] == uid and r["state"] != "restored"), None)
    if not row:
        raise ValueError("No matching outstanding change.")
    if row.get("scope") == "machine":
        output = []
        request = dict(verb="reconcile", items=[dict(id=row["id"], uid=uid)])
        _report(history, request, [row], output.append)
        return output[0]
    item = engine.resolve(row["id"], [])
    if not item:
        raise ValueError("Original setting unavailable.")
    return Result(item.id, history.reconcile(item, row), "", uid, row.get("batch"))


def pending_restarts(history):
    boot = int(psutil.boot_time())
    logon = engine.logon_id()
    return [
        r
        for r in history.rows
        if (r["state"] == "restored" and (r.get("restore_pending") or 0) >= boot)
        or (
            r.get("verification") == "restart pending"
            and r["state"] == "applied"
            and r.get("when", 0) >= boot
            and (not logon or not r.get("logon") or r["logon"] == logon)
        )
    ]
