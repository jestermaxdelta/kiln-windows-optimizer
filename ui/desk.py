"""Everything the pages share: the scan, the plan, History and the one worker that may change settings."""

import os
import subprocess
import threading

from PySide6.QtCore import QObject, Signal

import boost
import engine
import hwcheck
import workflows
from ui import model
from ui.widgets import Jobs


class Desk(QObject):
    progress = Signal(int, int)  # Checks finished, checks in total
    scanned = Signal()
    planned = Signal()
    matched = Signal()  # Findings and settings are paired
    changed = Signal()  # History or a stored setting changed
    working = Signal(bool)  # A change is being written

    def __init__(self, history, parent=None):
        super().__init__(parent)
        self.jobs = Jobs(self)
        self.history = history
        self.report = self.plan = None
        self.entries = []
        self.ticks = {False: frozenset(), True: frozenset()}  # Setting ids the engine ticks: normally, for maximum
        self.known = set()  # Every setting id the engine has an opinion about
        self.scan_error = self.plan_error = ""
        self.privileged = False
        self.writing = self.removing = False
        self.session = None
        self.rematch = self.outdated = False
        self.fixes = {}  # Finding id: (entry, choice) for findings Kiln can fix itself
        self.cancel = threading.Event()
        self.goto = lambda page, part="": None  # The window fills this in.

    # Reading --------------------------------------------------------------------------

    def scan(self):
        """Run the checks and build the plan at the same time. Both only read."""
        post = self.jobs.post

        def told(count, total, name):
            post(self.progress.emit, count, total)

        started = self.jobs.run(
            "scan", lambda: hwcheck.scan(progress=told, cancel=self.cancel), self.checked, self.unchecked
        )
        self.replan()
        return started

    def checked(self, report):
        self.report, self.scan_error = report, ""
        if self.outdated:  # Something was changed while the checks ran.
            return self.refresh()
        self.scanned.emit()
        self.match()

    def unchecked(self, error):
        self.scan_error = str(error)
        self.scanned.emit()

    def refresh(self):
        """After a change, read the checks it may have fixed again, so Home does not list them any more."""
        report = self.report
        if report:
            work = lambda: hwcheck.again(report, self.cancel)  # noqa: E731
            self.outdated = not self.jobs.run("scan", work, self.checked, self.unchecked)
        else:
            self.outdated = self.jobs.busy("scan")

    def replan(self, privileged=False, done=None):
        def work():
            plan = workflows.scan_plan(privileged=privileged)
            ticks = {m: frozenset(c.setting.id for c in workflows.select(plan, maximum=m) if c.checked) for m in (False, True)}
            return plan, model.inventory(plan), ticks

        def finish(value):
            self.plan, self.entries, self.ticks = value
            self.known = {c.setting.id for c in self.plan.choices} | set(self.plan.blocked)
            self.plan_error = ""
            self.privileged = privileged and "administrator" not in self.plan.blocked
            self.planned.emit()
            self.match()
            if done:
                done(self.plan.blocked.get("administrator", ""))

        def failed(error):
            self.plan_error = str(error)
            self.planned.emit()
            if done:
                done(str(error))

        return self.jobs.run("plan", work, finish, failed, engine=True)

    def chosen(self, maximum=False):
        """[(entry, choice)] that the plan ticks by itself. The engine decides, except for fixes it does not know."""
        return [(e, c) for e, c, found in self.offers() if self.on(c, found, maximum)]

    def on(self, choice, found, maximum):
        return choice.setting.id in self.ticks[maximum] or found and choice.setting.id not in self.known

    def match(self):
        """Pair each finding with the change that fixes it, so nothing is listed twice."""
        if not self.report or not self.plan:
            return
        report = self.report

        def work():
            found = {}
            for f in report.findings:
                known = next((k for name, k in model.SAME.items() if f.id.startswith(name)), ())
                keys = (f.action.target,) if f.action.kind == "setting" else known
                hit = next(filter(None, map(self.entry, keys)), None)
                if not hit and f.action.kind == "setting" and hwcheck.valid_action(f.action):
                    try:
                        setting = engine.resolve(keys[0], [])
                        choice = workflows.review(setting) if setting else None
                    except (OSError, ValueError, RuntimeError, LookupError, TypeError):
                        continue
                    hit = choice and (model.entry(setting, [choice], now=model.value(setting, choice.before)), choice)
                if hit and hit[1].setting.tier != "manual":
                    found[f.id] = hit
            return found

        def done(found):
            self.fixes = found
            if self.rematch:  # A newer scan or plan arrived while this ran.
                return self.match()
            self.matched.emit()

        self.rematch = not self.jobs.run("match", work, done, lambda e: done({}), engine=True)

    @property
    def ready(self):
        """Both halves of the first check have answered, one way or the other."""
        busy = self.jobs.busy
        return not (busy("scan") or busy("plan") or busy("match")) and bool(self.report or self.scan_error)

    def offers(self):
        """[(entry, choice, found)] for the plan: fixes for findings first, then everything else."""
        levels = {f.id: f.severity for f in self.report.findings} if self.report else {}
        out, seen = [], set()
        for key, (e, c) in self.fixes.items():
            if levels.get(key, "info") != "info" and (e.tier != "preference" or c.setting.id not in self.known) and e.key not in seen:
                seen.add(e.key)
                out.append((e, c, True))
        return out + [(e, c, False) for e, c in model.single(self.entries, self.ticks) if e.key not in seen]

    def entry(self, key):
        """The entry whose setting id starts with `key`, if this PC can use it now."""
        for e in self.entries:
            for c in e.choices:
                if c.setting.id == key or key == "dx:windowed" and c.setting.id.startswith(key):
                    return e, c
        return None

    def prepare(self, key, done, failed):
        """Look up and read one setting by id. Some drivers take a second, so never on this thread."""

        def work():
            setting = engine.resolve(key, []) if isinstance(key, str) else key
            if setting is None:
                raise ValueError("This setting is not available on this PC any more.")
            choice = workflows.review(setting)
            now = engine.plans().get(choice.before, "") if setting.mode == "plan" else model.value(setting, choice.before)
            return model.entry(setting, [choice], now=now), choice

        return self.jobs.run("prepare", work, done, failed, engine=True)

    # Changing -------------------------------------------------------------------------

    def write(self, work, progress, done):
        """Run one engine change. `done(results, error)` always gets what was finished before a failure."""
        if self.writing:
            return False
        self.writing = True
        self.working.emit(True)
        results, post = [], self.jobs.post

        def told(count, total, result):
            results.append(result)
            if progress:
                post(progress, count, total, result)

        def finish(_):
            self.after()
            done(list(results), "")

        def failed(error):
            # The engine may have finished part of the batch. History on disk knows which part.
            try:
                self.history = engine.Journal(self.history.path)
            except (ValueError, OSError):
                pass
            self.after()
            done(list(results), str(error) or type(error).__name__)

        if not self.jobs.run("write", lambda: work(told), finish, failed, engine=True):
            self.after()
            return False
        return True

    def after(self):
        self.writing = False
        self.working.emit(False)
        self.changed.emit()
        self.refresh()
        self.replan()

    def apply(self, choices, progress, done):
        history, choices = self.history, list(choices)
        return self.write(lambda told: workflows.apply_batch(history, choices, progress=told), progress, done)

    def apply_manual(self, choice, done):
        history = self.history
        return self.write(lambda told: workflows.apply_manual(history, choice, progress=told), None, done)

    def recheck(self, uid, done):
        """Read one unconfirmed change again. This never writes a Windows setting."""
        history = self.history
        return self.write(lambda told: told(1, 1, workflows.reconcile(history, uid)), None, done)

    def undo(self, done, uid=None, batch=None):
        history = self.history
        if uid:
            return self.write(lambda told: workflows.undo_item(history, uid, progress=told), None, done)
        return self.write(lambda told: workflows.undo_batch(history, batch, progress=told), None, done)

    # Windows --------------------------------------------------------------------------

    @staticmethod
    def open(target):
        """Open a Settings page, a Windows tool or a web page the user asked for."""
        if target.endswith(".exe"):
            subprocess.Popen([str(engine.SYSTEM / target)])
        elif target.endswith((".cpl", ".msc")):
            os.startfile(str(engine.SYSTEM / target))
        elif target.startswith(("ms-settings:", "windowsdefender:", "https://")):
            os.startfile(target)
        else:
            os.startfile("ms-settings:" + target)

    @staticmethod
    def reveal(path):
        """Show one file in its folder."""
        subprocess.Popen([str(engine.SYSTEM.parent / "explorer.exe"), "/select,", str(path)])

    def recover(self):
        """Undo what an interrupted game session left behind. Returns a sentence for the user, or ''.

        Runs once at launch, before a session can start.
        """
        try:
            result = boost.recover()
        except (OSError, RuntimeError, ValueError) as exc:
            return f"Kiln could not finish the last game session: {exc}"
        if result.failed:
            return result.message or "Kiln could not put everything back after the last game session. " + result.failed[0]
        if result.restored:
            apps = "1 app" if result.restored == 1 else f"{result.restored} apps"
            return f"The last game session ended early. Kiln has put {apps} back to normal speed."
        return ""

    def close(self):
        self.cancel.set()
        self.jobs.close()
