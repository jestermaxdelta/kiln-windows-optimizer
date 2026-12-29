"""A thin layer between the engine and the pages. Reads settings, groups choices and names states.

It never writes. Every change goes through workflows.apply_batch, apply_manual or the undo calls.
"""

import time
from dataclasses import dataclass, field
from types import SimpleNamespace

import catalog
import engine
import machine
import netlab
import tuning
import workflows
from ui import words

AREAS = {
    "games": ("Graphics & games", "gpu"),
    "power": ("Power & CPU", "zap"),
    "network": ("Network", "network"),
    "windows": ("Windows", "panels-top-left"),
    "services": ("Services & system", "settings-2"),
    "apps": ("Apps", "blocks"),
    "notify": ("Notifications", "moon"),
    "privacy": ("Privacy", "shield-check"),
    "input": ("Mouse & keyboard", "mouse-pointer-2"),
}
GROUPS = {
    "Graphics": "games",
    "Processor & RAM": "power",
    "Power": "power",
    "Windows": "windows",
    "Privacy": "privacy",
    "Focus": "notify",
    "Input": "input",
    "Apps": "apps",
    "Network": "network",
}
SYSTEM = {  # Machine settings have one engine group. Put each where people look for it.
    "hags": "games", "mpo": "games", "pstate": "games", "ulps": "games", "mmcss": "games",
    "power": "power", "presence": "power", "timer": "power", "fastboot": "power",
    "prefer4": "network", "throttle": "network", "DODownloadMode": "network",
    "DOPercentageMaxBackgroundBandwidth": "network",
    "telemetry": "privacy", "report": "privacy", "background": "apps",
}  # fmt: skip
SPEED_MODES = ("plan", "power", "index", "overlay", "driver", "service", "nic", "hklm", "mma", "feature", "bcd")
XBOX = ("XblAuthManager", "XblGameSave", "XboxNetApiSvc", "XboxGipSvc")
# Findings and settings that describe the same thing. Home shows one row for both.
SAME = {
    "game-mode": ("AutoGameModeEnabled",),
    "windowed-games": ("dx:windowed",),
    "hags": ("hklm:hags",),
    "power-saver": ("plan:" + tuning.BALANCED, "overlay:ac"),
    "repair-tcp-window": ("stack:tcp",),
    "repair-paging-executive": ("hklm:repair-paging",),
}
MANUAL = (
    ("vendor", "Intel and HP services"),
    ("xbox", "Xbox services"),
    ("memory", "Memory compression"),
    ("services", "Other Windows services"),
    ("system", "Other system settings"),
    ("features", "Optional Windows features"),
)


@dataclass
class Entry:
    """One control. Several choices for the same control, such as 5%, 15% or 100%, share an entry."""

    key: str
    area: str
    title: str
    what: str
    cost: str
    tier: str
    setting: object
    state: str = "available"  # available, set or blocked
    now: str = ""
    reason: str = ""
    choices: list = field(default_factory=list)
    kind: str = ""  # Section inside Manual
    options: int = 1  # Values this control can have, also the one it has now

    @property
    def evidence(self):
        return words.evidence(self.setting)

    @property
    def choose(self):
        """True when a person has to pick a value. A tick would hide which one, and could make the PC slower."""
        return self.setting.mode == "plan" or self.options > 1 or len(self.choices) > 1

    @property
    def source(self):
        return self.setting.evidence[1]

    @property
    def admin(self):
        return self.setting.scope == "machine" or self.setting.mode in ("dns", "stack")

    @property
    def retried(self):
        """NVIDIA settings are tried normally first. Only when the driver refuses, the administrator helper tries."""
        return self.setting.mode == "driver" and getattr(self.setting, "vendor", "") == "nv"

    @property
    def tip(self):
        """Exact location and values, for people who want to check."""
        s = self.setting
        lines = [s.location()]
        for c in self.choices[:1]:
            lines.append(f"Stored now: {raw(s, c.before)}. After: {raw(s, c.after)}.")
        return "\n".join(lines)


def raw(setting, value):
    try:
        return str(setting.describe(value))
    except (ValueError, TypeError, LookupError, AttributeError, OverflowError, RecursionError):
        return "unknown"


def tier(setting):
    if setting.tier == "experimental" and words.evidence(setting) in (words.EVIDENCE["preference"], words.UNMEASURED):
        return "preference"
    return setting.tier


def area(setting):
    if setting.group != "System":
        return GROUPS.get(setting.group, "windows")
    if setting.mode in ("nic", "tcp"):
        return "network"
    if setting.mode in ("mma", "bcd", "hibernate"):
        return "power" if setting.mode != "mma" else "services"
    return SYSTEM.get(setting.id.partition(":")[2].partition("-")[0], "services")


def kind(setting):
    name = setting.id.partition(":")[2]
    if setting.mode == "service":
        return "vendor" if name in machine.VENDOR or name.startswith("oem-") else "xbox" if name in XBOX else "services"
    return {"mma": "memory", "feature": "features"}.get(setting.mode, "system")


SAID = {
    "Manual": "Starts when needed", "Automatic": "Starts with Windows", "Delayed automatic": "Starts with Windows, a little later",
    "Disabled": "Off", "HighlyRestricted": "Very limited", "Restricted": "Limited",
}  # fmt: skip


def value(setting, stored, target=...):
    """A stored value in words. Simple switches say whether the tweak is on, not a registry number."""
    mode = setting.mode
    if mode == "driver" and setting.vendor == "nv" and stored[0] is None:
        return "Driver default"
    if mode in ("service", "power", "driver", "startup", "pref", "dns", "hibernate", "tcp", "feature", "overlay"):
        text = raw(setting, stored).removesuffix(" (inherited)")
        if mode in ("service", "tcp"):
            return SAID.get(text, text)
        return "Windows decides" if text == "Default (unset)" else text
    if mode == "index" and setting.limit == 100:
        return f"{stored}%"
    if mode == "stack":
        return SAID.get(str(stored), str(stored))
    if mode == "gpu":
        return raw(setting, stored)
    return "Already done" if stored == (setting.target if target is ... else target) else "Not done"


def option(setting):
    """The name of one choice inside a control that has several."""
    if setting.mode == "power":
        return setting.title.split(" · ")[1]
    if setting.mode == "plan":
        return setting.title
    if setting.mode == "pref":
        return "On" if setting.target else "Off"
    return value(setting, setting.target)


def switch(setting):
    """True when the setting is simply done or not done, so old and new values would say nothing."""
    return value(setting, setting.target) == "Already done"


def entry(setting, choices=(), state="available", now="", reason=""):
    title, what, cost = words.explain(setting)
    if setting.mode == "power":
        title += {"AC": ", plugged in", "DC": ", on battery"}.get(setting.where[2], "")
    if setting.mode == "plan":
        title, what, cost = (
            "Power plan",
            "The set of rules Windows uses for speed, sleep and power.",
            "Switching plans also switches every setting stored in them. No FPS gain measured.",
        )
    if setting.mode == "pref":
        title = setting.title.removesuffix(" on").removesuffix(" off")
        title, what = title.replace("acceleration", "uses the graphics card"), "Off can cure stutter in the app. On takes load off the CPU."
        cost = words.Note("Quit the app before you change this. It is stored in the app's own file.")
    return Entry(
        engine.control_key(setting), area(setting), title, what, cost, tier(setting), setting,
        state, now, reason, list(choices), kind(setting) if setting.tier == "manual" else "", 2 if setting.mode in ("power", "pref") else 1,
    )  # fmt: skip


TIERS = ("core", "max", "experimental", "manual")
WHOLE = ("power", "index", "plan", "driver")  # One control with several values, some of them already reached


def inventory(plan, schemes=None):
    """Every control Kiln knows for this PC, with its current value. Runs on the engine worker."""
    schemes = schemes if schemes is not None else engine.plans()
    entries = {}
    for choice in plan.choices:
        s = choice.setting
        if s.mode == "startup":
            continue
        found = entries.get(engine.control_key(s))
        if found:
            found.choices.append(choice)
            if TIERS.index(s.tier) < TIERS.index(found.setting.tier):
                found.setting, found.tier = s, tier(s)
        else:
            now = schemes.get(choice.before, "Unknown") if s.mode == "plan" else value(s, choice.before)
            entries[engine.control_key(s)] = entry(s, [choice], now=now)
    pc = machine.capabilities()
    known = {s.id: s for s in [*catalog.catalog(schemes), *tuning.user_extras(pc), tuning.Overlay()]}
    for s in known.values():
        tuning.classify(s, pc)
    known.update({s.id: s for s in machine.registry_items(pc)})
    known.update(plan.seen)
    values = {}
    for s in {**plan.seen, **{c.setting.id: c.setting for c in plan.choices}}.values():
        if s.mode in WHOLE:
            values.setdefault(engine.control_key(s), []).append(s)
    for key, group in values.items():
        if e := entries.get(key):
            # The best value decides how the control is described, also when the PC already has it.
            best = min(group, key=lambda s: TIERS.index(s.tier))
            e.options = max(e.options, len(group))
            if TIERS.index(best.tier) < TIERS.index(e.setting.tier):
                e.setting, e.tier = best, tier(best)
    for key, reason in plan.blocked.items():
        s = known.get(key) or (engine.resolve(key, []) if key.startswith(("power:", "index:")) else None)
        if not s or s.mode == "startup" or engine.control_key(s) in entries:
            continue
        reason = words.blocked(reason)
        state, now = "blocked" if reason else "set", ""
        try:
            stored = s.read()
            now = schemes.get(stored, "Unknown") if s.mode == "plan" else value(s, stored)
        except (OSError, ValueError, RuntimeError, LookupError, TypeError, AttributeError):
            state = "blocked"
        if state == "set" and now == "Not done":  # Better than the target, such as a shorter delay.
            now = "Already done"
        entries[engine.control_key(s)] = entry(s, state=state, now=now, reason=reason)
    order = {"core": 0, "max": 1, "experimental": 2, "preference": 3, "manual": 4}
    return sorted(entries.values(), key=lambda e: (order[e.tier], -e.setting.impact, e.title.casefold()))


def single(entries, ticks):
    """One choice per control for the plan. Controls that need a decision stay in Tweaks."""
    chosen = []
    for e in entries:
        if e.state != "available" or e.tier in ("manual", "preference") or e.setting.mode not in (*SPEED_MODES, "registry", "ntfs"):
            continue
        best = [c for m in (False, True) for c in e.choices if c.setting.id in ticks[m]]
        pick = best[0] if best else e.choices[0] if not e.choose else None
        if pick:
            chosen.append((e, pick))
    return chosen


PLAN_BOUND = ("index", "overlay", "power")  # Stored inside the active power plan


def exclusive(on, offers, last=None):
    """Switching the power plan and editing the old one cannot share a batch. The last tick wins."""
    modes = {e.key: c.setting.mode for e, c, *_ in offers}
    if on.get("plan") and "plan" in modes:
        bound = [k for k, mode in modes.items() if mode in PLAN_BOUND and on.get(k)]
        if bound and last and modes.get(last) in PLAN_BOUND:
            on["plan"] = False
        else:
            on.update(dict.fromkeys(bound, False))
    return on


LATER = {
    "reboot": "Needs a restart",
    "sign out": "Needs a sign-out",
    "relaunch": "Reopen the app or game",
    "reconnect": "Drops the network for a moment",
}


def activation(setting):
    """When a change starts to work. Network settings only learn this from the engine once they are applied."""
    return "reconnect" if setting.mode in ("dns", "stack") else setting.activation


def marks(entry, choice=None, tier=False):
    """The small line under a setting: tier, what changes, how sure we are and what it asks of you."""
    out = []
    if tier:
        out.append((words.TIERS[entry.tier], {"core": "accent", "max": "heat", "manual": "heat"}.get(entry.tier, "sub")))
    s = choice.setting if choice else entry.setting
    if choice and not switch(s):
        out.append((f"{entry.now} → {option(s)}", "accent"))
    elif len(entry.choices) == 1 and entry.now and not entry.choose and not switch(entry.choices[0].setting):
        out.append((f"Now: {entry.now}. Changes to: {option(entry.choices[0].setting)}", "sub"))
    elif entry.now:
        out.append(("Now: " + entry.now if entry.now != "Already done" else "Already done", "accent" if entry.now == "Already done" else "sub"))
    out.append(entry.evidence)
    if entry.admin:
        out.append("Needs administrator rights")
    if activation(s) in LATER:
        out.append("New connections use it" if s.mode in ("tcp", "stack") else LATER[activation(s)])
    return tuple(out)


# States -------------------------------------------------------------------------------


def settled(result, history):
    """What History can prove about one result: "applied", "restored" or "pending", or "" without a row.

    An error message only says that something went wrong. Whether Windows took the value is in the row.
    """
    row = next((r for r in history.rows if result.uid and r["uid"] == result.uid), None)
    return row["state"] if row else ""


def open_rows(history, ids, batch=None):
    """Rows of a change that ended without an answer, newest first."""
    return [r for r in history.rows if r["id"] in ids and r["state"] == "pending" and batch in (None, r.get("batch"))]


UNSURE = ("Unconfirmed", "danger", "unsure")


def outcome(state, activation):
    """(short label, tone, section) for a change the engine just reported or stored in History."""
    if state == "restart pending":
        if activation == "sign out":
            return "Sign out to finish", "heat", "waiting"
        return "Restart to finish", "heat", "waiting"
    if state == "effective":
        return "Applied", "accent", "applied"
    if state == "stored":
        later = {"relaunch": "Saved. Reopen the app or game", "reconnect": "Saved. New connections use it"}
        return later.get(activation, "Saved and read back"), "accent", "applied"
    if state == "restored":
        return "Undone", "sub", "undone"
    if state == "externally changed":
        return "Changed by something else", "danger", "blocked"
    return "Not applied", "danger", "blocked"


def history_state(row, pending=()):
    """The same labels for a stored row. `pending` holds the ids still waiting for a restart."""
    if row["state"] == "pending":
        return outcome("externally changed", "") if row.get("verification") == "externally changed" else UNSURE
    if row["state"] == "restored":
        if row["uid"] in pending:
            return "Undone. Restart to finish", "heat", "waiting"
        return outcome("failed" if row.get("verification") == "failed" else "restored", "")
    state, activation = row.get("verification") or "stored", row.get("activation", "")
    if state == "restart pending" and row["uid"] not in pending:
        # That alone does not prove anything, so only claim what is known.
        if activation == "sign out" and row["when"] >= workflows.psutil.boot_time():
            return "Saved. You have signed in again since", "sub", "applied"
        return "Saved. The PC has restarted since", "sub", "applied"
    if state == "failed":  # Windows stopped halfway through putting the old value back.
        return "Undo not finished", "danger", "unsure"
    return outcome(state, activation)


def after_undo(row):
    """What an undone change still needs before Windows uses the old value, or ''."""
    boot = workflows.psutil.boot_time()
    if (row.get("restore_pending") or 0) >= boot:
        return "Restart the PC to finish."
    working = row["when"] < boot  # Only a change that got its restart has something left to take back.
    if row.get("activation") == "reboot" and working:
        return "Restart the PC so Windows uses the old value."
    if row.get("activation") == "sign out" and (working or row.get("logon") not in (None, engine.logon_id())):
        return "Sign out and back in so Windows uses the old value."
    return ""


def values(row, settings, plans):
    """(old value, Kiln's value) of a History row, in words where the setting is known."""

    def say(stored):
        if row["id"].startswith("plan:"):
            return plans.get(stored, "another plan")
        kind_ = row["id"].partition(":")[0]
        setting = settings.get(row["id"])
        if kind_ in ("service", "hibernate"):
            try:
                text = machine.Machine.describe(SimpleNamespace(mode=kind_), stored)
            except (LookupError, TypeError):
                text = str(stored)
        elif setting:
            text = raw(setting, stored)
        else:
            text = "Unset" if stored is None else str(stored[1]) if isinstance(stored, list) and len(stored) == 2 else str(stored)
        text = SAID.get(text, text).removesuffix(" (inherited)")
        text = "not set" if text in ("Default (unset)", "Unset", "") else "driver default" if text.startswith("No override") else text
        return text if len(text) <= 60 else text[:57] + "…"

    return say(row["before"]), say(row["after"])


def waiting(history):
    """Changes that still need a restart or a sign-out: (restarts, sign-outs)."""
    rows = workflows.pending_restarts(history)
    out = sum(r.get("activation") == "sign out" for r in rows)
    return len(rows) - out, out


def waiting_text(restarts, outs):
    parts = []
    if restarts:
        parts.append(f"{restarts} change{'s need' if restarts != 1 else ' needs'} a restart")
    if outs:
        parts.append(f"{outs} {'more ' if restarts else ''}need{'s' if outs == 1 else ''} you to sign out and back in")
    return " and ".join(parts) + "." if parts else ""


def row_title(row):
    """History rows keep the engine title. Show the same words as the rest of the app."""
    key = row["id"]
    if key in words.SETTINGS:
        return words.SETTINGS[key][0]
    for prefix, text in words.PREFIXES.items():
        if key.startswith(prefix):
            return text[0]
    if key.startswith("index:"):
        return words.INDEX.get(key.rpartition(":")[2], (row["title"],))[0]
    if key.startswith("nic:"):
        return words.NIC.get(key.split(":", 2)[2], (row["title"],))[0]
    if key.startswith("driver:"):
        return words.DRIVER.get(key.split(":")[2], (row["title"],))[0]
    if key.startswith("plan:"):
        return "Power plan: " + row["title"]
    if key.startswith("startup:"):
        return "Startup app: " + row["title"]
    if key.startswith(("service:", "feature:")):
        return "Turn off " + row["title"].removeprefix("Disable ")
    if key.startswith("power:"):
        name, _, target = row["title"].partition(" · ")
        name = words.POWER.get(name, (name,))[0]
        return f"{name}: {target}" if target else name
    return words.plain(row["title"])


def when(stamp):
    then, now = time.localtime(stamp), time.localtime()
    clock = time.strftime("%H:%M", then)
    if then[:3] == now[:3]:
        return "Today " + clock
    if then[:3] == time.localtime(time.time() - 86400)[:3]:
        return "Yesterday " + clock
    return f"{then.tm_mday} {time.strftime('%b %Y', then)}, {clock}"


def network_settings(info):
    """TCP and receive-side scaling for the adapter page, only where netlab allows a change."""
    limited = info["managed"] or not info["physical"]
    for key in netlab.STACK:
        s = netlab.StackSetting(key)
        current = info[key]
        allowed = not limited and current in netlab.STACK[key][2] and (key != "tcp" or info["policy"] == "NotConfigured")
        yield s, current, allowed
