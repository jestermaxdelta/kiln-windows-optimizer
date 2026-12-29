"""Results: before and after measurements, and History with undo."""

import csv
import json
import re
import shutil
import threading
import uuid
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QLineEdit, QStackedWidget, QWidget

import bench
import boost
import comparison
import engine
import experiments
import monitor
from ui import ask, model, words
from ui.flow import plural
from ui.rows import Row, Rows
from ui.session import nice
from ui.theme import announce
from ui.widgets import Button, Notice, Tabs, box, inset, label

VERDICTS = {
    "better": ("Faster after the change", "accent", "circle-check"),
    "worse": ("Slower after the change", "danger", "circle-alert"),
    "mixed": ("Some numbers went up, others went down", "heat", "gauge"),
    "no measurable difference": ("No measurable difference", "sub", "circle-check"),
    "no verdict": ("No verdict yet", "sub", "info"),
}
PLAIN = {
    "fps": "Average FPS", "low": "Slowest moments (1% low)", "p99": "Slow frames (99th percentile)", "idle": "CPU at rest",
    "dpc": "Driver work", "interrupt": "Hardware interrupts", "commit": "Memory in use",
}  # fmt: skip


def sides(text):
    """The comparison calls the two conditions A and B. On screen they have names."""
    text = re.sub(r"\bRun A(\d+)", r"Run \1 without your change", re.sub(r"\bRun B(\d+)", r"Run \1 with your change", text))
    text = re.sub(r"^A has (\d+) of (\d+) runs", r"Without your change: \1 of \2 runs", re.sub(r"^B has (\d+) of (\d+) runs", r"With your change: \1 of \2 runs", text))
    text = re.sub(r"\bthe A runs", "the runs without your change", re.sub(r"\bthe B runs", "the runs with your change", text))
    text = re.sub(r"^All A runs", "All runs without your change", re.sub(r"^All B runs", "All runs with your change", text))
    text = re.sub(r"\bone more A run", "one more run without it", re.sub(r"\bone more B run", "one more run with it", text))
    return re.sub(r"\bin A\b", "without your change", re.sub(r"\bin B\b", "with it", text))


class Results(QWidget):
    def __init__(self, desk):
        super().__init__()
        self.desk = desk
        middle = box(self, True)
        middle.addStretch(1)
        body = QWidget()
        body.setMaximumWidth(980)
        middle.addWidget(body, 1000)
        middle.addStretch(1)
        col = box(body, margin=(24, 14, 24, 0), gap=8)
        self.tabs = Tabs([("fps", "Game FPS"), ("idle", "Idle PC"), ("work", "Everyday work"), ("history", "History")], name="Results")
        self.tabs.changed.connect(self.show_part)
        col.addWidget(self.tabs)
        self.stack = QStackedWidget()
        col.addWidget(self.stack, 1)
        self.parts = {"fps": Measure(self, True), "idle": Measure(self, False), "work": Everyday(self), "history": History(self)}
        for part in self.parts.values():
            self.stack.addWidget(part)
        self.show_part("fps")

    def show_part(self, key):
        self.stack.setCurrentWidget(self.parts[key])
        self.parts[key].opened()

    def open_part(self, key):
        self.tabs.choose("fps" if key == "compare" else key)

    def shut(self):
        for part in self.parts.values():
            part.shut()


def boosting(desk):
    """Which game session is running, or None. "waiting" while one starts or puts things back."""
    if not desk.session:
        return None
    return desk.boosts if desk.session.report().state == "running" else "waiting"


def conditions(desk):
    """Everything Kiln itself could change during a recording."""
    return experiments.anchor(desk.history.rows), desk.writing or desk.removing, desk.boosts, desk.session, boosting(desk)


def hold(part):
    """Reserve the one measurement slot. Returns why not, or an empty text."""
    desk = part.desk
    if desk.recorder:
        return "Another recording is still running. Wait for it or cancel it first."
    if desk.writing or desk.removing:
        return "Kiln is still changing something. Try again when it is done."
    if boosting(desk) == "waiting":
        return "Game Boost is just starting or stopping. Try again in a moment."
    desk.recorder = part
    return ""


def release(part):
    if part.desk.recorder is part:
        part.desk.recorder = None


class Measure(QWidget):
    """Runs without and with a change. A winner is only named when it beats this PC's own spread."""

    def __init__(self, page, frames):
        super().__init__()
        self.page, self.desk, self.frames = page, page.desk, frames
        self.runs, self.damaged, self.cancel, self.left, self.allowed = [], "", None, 0, None
        self.reading = False  # A file is being read instead of a recording
        self.path = engine.HOME / ("fps-runs.json" if frames else "idle-runs.json")
        self.metrics = bench.FRAME_METRICS if frames else bench.BACKGROUND_METRICS
        col = box(self, gap=8)
        col.addWidget(inset(label("Play the same scene six times: twice as your PC is now, three times with your change, then once more without it. Kiln only calls it a gain when the difference is bigger than the normal ups and downs of your PC."
            if frames else
            "See if a change made your PC calmer when you do nothing. Close your apps, then record twice as your PC is now, three times with your change and once more without it. Ten seconds each.",
            14, tone="sub")))  # fmt: skip
        self.notice = Notice("warning")
        col.addWidget(self.notice)
        self.game = QComboBox()
        self.scene = QLineEdit()
        self.seconds = QComboBox()
        if frames:
            bar = box(horizontal=True, margin=(14, 0, 14, 0), gap=8)
            self.game.setAccessibleName("Game")
            self.game.setPlaceholderText("Start your game first")
            self.game.setMinimumWidth(200)
            self.scene.setAccessibleName("Scene")
            self.scene.setPlaceholderText("Scene, for example: training map, same route")
            self.scene.setMaxLength(80)
            self.seconds.setAccessibleName("Length of each run")
            for n in (30, 60, 120):
                self.seconds.addItem(f"{n} seconds", n)
            self.game.currentIndexChanged.connect(lambda *_: self.fill())
            bar.addWidget(self.game)
            bar.addWidget(self.scene, 1)
            bar.addWidget(self.seconds)
            bar.addWidget(Button("Refresh", self.find, "link"))
            col.addLayout(bar)
        self.list = Rows("Measurement")
        self.list.acted.connect(self.act)
        col.addWidget(self.list, 1)
        self.count = QTimer(self)
        self.count.setInterval(1000)
        self.count.timeout.connect(self.tick)
        self.pending = ""
        self.load()

    def load(self):
        if not self.path.exists():
            return
        try:
            self.runs = bench.load_runs(self.path)
        except (OSError, ValueError) as exc:
            self.damaged = str(exc)
            self.notice.say(f"The saved runs could not be read: {exc} Kiln keeps the file and starts fresh.")

    def opened(self):
        if self.frames:
            self.find()
            if self.allowed is None:
                self.desk.jobs.run("capture", self.look, self.can, lambda e: self.can(("", str(e))))
        self.fill()

    @staticmethod
    def look():
        bench.find_presentmon()
        return ("" if bench.can_capture() else "permission"), ""

    def can(self, value):
        why, error = value
        self.allowed = "missing" if error else why or "yes"
        self.error = error
        self.fill()

    def find(self):
        def done(found):
            before = self.game.currentData()
            self.game.blockSignals(True)
            self.game.clear()
            for g in found:
                self.game.addItem(nice(g.name), g)
            if found:  # A box with a placeholder starts with nothing chosen.
                self.game.setCurrentIndex(found.index(before) if before in found else 0)
            self.game.blockSignals(False)
            self.fill()

        self.desk.jobs.run("bench games", boost.running_games, done, lambda e: self.notice.say(str(e)))

    @property
    def recording(self):
        return self.cancel is not None

    def fill(self):
        rows = []
        n = {c: sum(r.condition == c for r in self.runs) for c in "AB"}
        need = bench.RUNS_NEEDED
        if self.frames and self.allowed == "permission":
            rows.append(Row("permission", "Windows needs one permission first", bench.permission_help()[0],
                            actions=(("copy", "Copy the command"),), lead="shield-check", tone="heat"))  # fmt: skip
        if self.frames and self.allowed == "missing":
            rows.append(Row("missing", "This copy of Kiln cannot record frames", self.error, lead="circle-alert", tone="heat"))
        ready = not self.recording and (not self.frames or self.allowed == "yes" and self.game.currentData() is not None)
        step = bench.next_condition(self.runs)
        for c, title in (("A", "Without your change"), ("B", "With your change")):
            have = n[c]
            if self.recording and self.pending == c:
                text = f"Switch to your game. Recording starts in {self.left} seconds." if self.left > 0 and self.frames else "Recording. Leave the PC alone until it is done." if not self.frames else "Recording. Keep playing until Kiln is done."
                if self.reading:
                    text = "Reading the file."
                actions = (("cancel", "Cancel"),)
            else:
                text = f"{have} of {need} runs recorded." if have < need else f"{have} runs recorded."
                if step == c:
                    text += " " + self.help(c, n)
                kind = "primary" if step == c else ""
                actions = ((c, f"Record run {have + 1}", kind if ready else "off"),)
                if self.frames and not self.recording:
                    actions = ((f"import {c}", "From a file"), *actions)
            rows.append(Row("run" + c, title, text, actions=actions, lead="circle-check" if have >= need else "timer", tone="accent" if have >= need else "faint"))
        if self.runs:
            rows += self.verdict()
        rows.append(Row("head:tips", "For a fair test", header=True))
        rows.append(Row("again", "Why go back at the end", "A PC gets warmer while you test, and Windows does work of its own. If the last run without your change is just as fast, the change did not do it.", lead="info", tone="faint"))
        rows.append(Row("tip", "Keep everything else the same", "Same scene, same settings, same apps open. Keep the game open between runs, and only restart it when your change needs that. Do one warm-up round first, so shaders and clocks have settled. If a change needs a restart, wait two minutes afterwards before you record."
                        if self.frames else "Same apps open, nothing downloading. Wait two minutes after a restart, because Windows is still busy then.", lead="info", tone="faint"))  # fmt: skip
        self.list.show_rows(rows)

    def help(self, c, n):
        if c == "A" and not n["B"]:
            return "This is how your PC runs now."
        if c == "A":
            return "Undo your change now, then record this without it."
        return "Make your change now, then record these." if not n["B"] else "Keep your change on."

    def number(self, metric, value):
        if value is None:
            return "?"
        if metric.unit == "bytes":
            return f"{value / 2**30:.2f} GB"
        if metric.key == "idle":  # The engine stores idle time. People think in use.
            return f"{100 - value:.1f}%"
        return f"{value:.1f}{'%' if metric.unit == '%' else ' ' + metric.unit}"

    def verdict(self):
        data = bench.compare(self.runs, self.metrics)
        title, tone, icon = VERDICTS[data.verdict]
        if not self.frames and data.verdict in ("better", "worse"):
            title = "Calmer after the change" if data.verdict == "better" else "Busier after the change"
        detail = "" if data.reasons else (
            "The change is smaller than the normal ups and downs of your PC. That is a common and useful answer: keep the tweak only if you want it for another reason."
            if data.verdict == "no measurable difference" else "Bigger than the normal ups and downs between your runs."
            if data.verdict != "mixed" else "Look at the numbers and decide what matters in your game.")  # fmt: skip
        if data.reasons:
            detail = "\n".join(sides(r) for r in data.reasons[:5])
        quiet = bench.lighter(self.runs) if self.frames else None
        mine = (("eased", "That was my change"),) if quiet and any("could explain" in r for r in data.reasons) else ()
        rows = [Row("head:verdict", "Answer", header=True, actions=(("clear", "Start over"),)), Row("verdict", title, detail, lead=icon, tone=tone, actions=mine)]
        for r in data.results:
            values = {c: [run.metrics.get(r.metric.key) for run in self.runs if run.condition == c] for c in "AB"}
            if r.a is None:
                text = "  ".join(f"{'Without' if c == 'A' else 'With'}: " + ", ".join(self.number(r.metric, v) for v in values[c]) + "." for c in "AB" if values[c])
                meta = ()
            else:
                span = lambda pair: " to ".join(self.number(r.metric, v) for v in (pair if r.metric.key != "idle" else pair[::-1]))  # noqa: E731
                text = f"{self.number(r.metric, r.a)} without your change, {self.number(r.metric, r.b)} with it"
                gain = f"{r.percent:+.1f}%" if r.percent is not None and r.metric.unit in ("FPS", "ms", "bytes") else ""
                state = {"better": ("Better", "accent"), "worse": ("Worse", "danger")}.get(r.verdict, ("No measurable difference", "sub"))
                said = () if r.verdict == "no verdict" else ((f"{state[0]} {gain}".strip(), state[1]),) if r.verdict in ("better", "worse") else (state,)
                meta = (*said, f"Without: {span(r.range_a)}", f"With: {span(r.range_b)}")
            rows.append(Row("m:" + r.metric.key, PLAIN[r.metric.key], text, meta))
        states = {c: {r.state for r in self.runs if r.condition == c} for c in "AB"}
        if data.results and len(states["A"] | states["B"]) == 1 and states["A"] == states["B"] != {""}:
            rows.append(Row("same:settings", "Kiln's own settings were the same in all of these runs. A difference comes from something else you changed, or from the game itself.", lead="info", tone="faint"))
        for i, note in enumerate(data.notes):
            rows.append(Row(f"note:{i}", sides(note), lead="info", tone="faint"))
        return rows

    # Recording ------------------------------------------------------------------------

    def act(self, key, action):
        if action in ("A", "B"):
            self.record(action)
        elif action == "cancel":
            self.halt()
        elif action == "clear":
            if ask.confirm(self, "Start over?", f"This deletes the {plural(len(self.runs), 'run')} recorded here.", "Delete the runs", danger=True):
                self.runs = []
                self.fill()
                self.notice.say(self.save())
        elif action == "eased":
            quiet = bench.lighter(self.runs)
            self.runs = [replace(r, eased=r.condition == quiet) for r in self.runs]
            self.fill()
            self.notice.say(self.save())
        elif action == "copy":
            from PySide6.QtWidgets import QApplication

            QApplication.clipboard().setText(bench.permission_help()[1])
            self.notice.say("Copied. Open Terminal as administrator, paste it, press Enter, then sign out and back in.")
        elif action.startswith("import"):
            self.load_file(action[-1])

    def record(self, condition):
        if self.recording:
            return
        if self.frames and not self.scene.text().strip():
            self.notice.say("Name the scene first, so every run is about the same thing.")
            return self.scene.setFocus()
        if self.frames and self.game.currentData() is None:
            return self.notice.say("Start your game first.")
        if experiments.unconfirmed(self.desk.history.rows):
            return self.notice.say("One of your changes is unconfirmed, so Kiln does not know what this run would measure. Check it in History first.",
                                   "Open History", lambda: self.page.open_part("history"))  # fmt: skip
        if why := hold(self):
            return self.notice.say(why)
        restarts, outs = model.waiting(self.desk.history)
        self.notice.say("Some of your changes still wait for a restart, so this run does not include them yet." if restarts or outs else "")
        self.cancel, self.pending, self.left = threading.Event(), condition, 8 if self.frames else 3
        self.count.start()
        self.fill()

    def tick(self):
        self.left -= 1
        if self.left <= 0:
            self.count.stop()
            self.run_now()
        self.fill()

    def run_now(self):
        """The countdown is over. The slot is held until the recording has ended, whichever way."""
        desk, c, cancel = self.desk, self.pending, self.cancel
        waiting = {r["uid"] for r in model.workflows.pending_restarts(desk.history)}
        state, before = experiments.in_force(desk.history.rows, waiting), conditions(desk)
        if before[1] or before[-1] == "waiting":
            return self.end("That run did not start, because Kiln was changing something.")
        boosted = bool(desk.session)
        if self.frames:
            game, scene, seconds = self.game.currentData(), self.scene.text(), self.seconds.currentData()
            if game is None:
                return self.end("That run did not start, because the game closed.")
            work = lambda: bench.measure(game, c, scene, seconds, state=state, cancel=cancel, eased=boosted)[0]  # noqa: E731
        else:
            work = lambda: bench.background_run(c, bench.snapshot(10, cancel=cancel), state=state)  # noqa: E731

        def done(run):
            after = conditions(desk)
            if cancel.is_set():
                return self.end()
            if after[:2] != before[:2]:
                return self.end("That run was not saved. A setting changed while it was recorded.")
            if after != before:
                return self.end("That run was not saved. Game Boost started or stopped while it was recorded.")
            self.add(run)

        self.launch(work, done)

    def launch(self, work, done):
        def failed(error):
            self.end("" if getattr(error, "code", "") == "cancelled" else f"That run was not saved. {error}")

        if not self.desk.jobs.run("record", work, done, failed):
            self.end("The recording did not start. Try again in a moment.")

    def end(self, text=""):
        """Every way out of a recording leads here, so the page can never stay stuck in one."""
        self.count.stop()
        self.cancel, self.reading = None, False
        release(self)
        self.fill()
        self.notice.say(text)

    def halt(self):
        if self.cancel:
            self.cancel.set()
            if self.count.isActive():
                self.end()

    def add(self, run):
        self.runs.append(run)
        self.end(" ".join(filter(None, (self.save(), *run.flags))))
        announce(self, "Run recorded")

    def save(self):
        """Returns what went wrong, or an empty text."""
        try:
            if self.damaged and self.path.exists():
                shutil.copyfile(self.path, self.path.with_name(f"{self.path.stem}-damaged-{uuid.uuid4().hex[:8]}.json"))
            self.damaged = ""
            bench.save_runs(self.path, self.runs)
        except OSError as exc:
            return f"This is kept until you close Kiln, but could not be saved: {exc}"
        return ""

    def load_file(self, condition):
        path = ask.open_file(self, "Open a PresentMon recording", "PresentMon (*.csv)")
        if not path or self.recording:
            return
        if why := hold(self):
            return self.notice.say(why)
        cancel = self.cancel = threading.Event()
        self.pending, self.reading, self.left = condition, True, 0
        scene, known = self.scene.text().strip()[:80], {r.ident for r in self.runs}
        marks = {r.fixed.get("recording") for r in self.runs}

        def work():
            ident = bench.digest(path, cancel=cancel)
            if ident in known:
                return None
            frames = bench.parse_csv(path, cancel=cancel)
            if frames.mark in marks:  # The same frames in another file
                return None
            fixed = dict(scene=scene, game=frames.app.lower(), **bench.frame_facts(frames, frames.seconds))
            return bench.Run(condition, bench.frame_metrics(frames), fixed, "", tuple(bench.frame_flags(frames, frames.seconds)), None, Path(path).stat().st_mtime, ident)

        def done(run):
            if cancel.is_set():
                self.end()
            elif run is None:
                self.end()
                ask.tell(self, "This recording is already here", "Each run has to be recorded by itself. The same file twice would prove nothing.")
            else:
                self.add(run)

        def failed(error):
            self.end()
            if getattr(error, "code", "") != "cancelled":
                ask.tell(self, "This file cannot be used", str(error))

        self.fill()
        if not self.desk.jobs.run("record", work, done, failed):
            self.end("The file was not read. Try again in a moment.")

    def shut(self):
        self.halt()


class Everyday(QWidget):
    """The 30-second comparison of overall load, for work that has no frame rate."""

    def __init__(self, page):
        super().__init__()
        self.page, self.desk = page, page.desk
        self.path = engine.HOME / "samples.json"
        self.recordings, self.capture, self.info, self.damaged, self.frame_text = {}, None, None, False, ""
        col = box(self, gap=8)
        col.addWidget(inset(label("Do the same job twice, for example an export or a build, and compare the load. Record A before your change and B after it. Half a minute each.", 14, tone="sub")))
        self.notice = Notice("warning")
        col.addWidget(self.notice)
        self.workload = QLineEdit()
        self.workload.setAccessibleName("Name of the job")
        self.workload.setPlaceholderText("Name the job, so A and B belong together")
        self.workload.setMaxLength(80)
        name = box(horizontal=True, margin=(14, 0, 14, 0))
        name.addWidget(self.workload)
        col.addLayout(name)
        self.list = Rows("Everyday work")
        self.list.acted.connect(self.act)
        col.addWidget(self.list, 1)
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self.tick)
        self.meter = None
        if self.path.exists():
            try:
                self.recordings = experiments.load_runs(self.path)
                self.workload.setText(self.recordings.get("A", {}).get("label", ""))
            except (OSError, ValueError, RecursionError):
                self.damaged = True
                self.notice.say("The saved readings could not be opened. Kiln copies the file before it saves new ones.", "Save a copy", self.copy_damaged)

    def opened(self):
        self.fill()

    def fill(self):
        rows, runs = [], self.recordings
        for key, title in (("A", "A, before"), ("B", "B, after")):
            run = runs.get(key)
            if self.capture and self.capture[0] == key:
                text, actions = f"Recording, {30 - len(self.capture[1])} seconds left. Do your job now.", (("cancel", "Cancel"),)
            else:
                text = f"{run['date']}. {run.get('label') or 'No name'}." if run else "Not recorded yet."
                actions = ((key, "Record again" if run else "Record", "off" if self.capture else "primary" if not run and (key == "A" or "A" in runs) else ""),)
            rows.append(Row("rec" + key, title, text, actions=actions, lead="circle-check" if run else "timer", tone="accent" if run else "faint"))
        if runs:
            actions = [("report", "Save report"), ("csv", "Save as CSV")]
            batch = runs.get("B", {}).get("batch")
            if batch and not experiments.unpaired(runs):
                actions.insert(0, ("batch", "Open these changes"))
            rows.append(Row("head:load", "Average load", experiments.status(runs), actions=tuple(actions), header=True))
            for title, a, b, delta in comparison.summary(runs):
                name, _, unit = title.partition(" (")
                unit = unit.rstrip(")")
                show = lambda r, u=unit: "?" if r.mean is None else f"{r.mean:.1f}{'%' if u == '%' else ' ' + u}"  # noqa: E731
                text = f"{show(a)} before" + (f", {show(b)} after" if runs.get("B") else "")
                change = delta.replace(" pp", " points")
                rows.append(Row("load:" + name, name, text, (f"Change {change}",) if runs.get("B") and delta != "—" else ()))
            if len(runs) == 2 and not experiments.unpaired(runs):
                now = runs["B"].get("outcome", experiments.OUTCOMES[0])
                rows.append(Row("head:feel", "How did it feel?", f"Your own answer: {now.lower()}. Saved with the readings.", header=True,
                                actions=tuple((f"rate {o}", o, "primary" if o == now else "") for o in experiments.OUTCOMES[1:])))  # fmt: skip
        rows.append(Row("head:frames", "Frame results from Illusion Tweaks", header=True))
        rows.append(Row("frames", "Open a frame summary", self.frame_text or "Shows a comparison you exported there. It stays separate from the load above.", actions=(("frames", "Open a file"),), lead="folder-open"))
        self.list.show_rows(rows)

    def act(self, key, action):
        if action in ("A", "B"):
            self.record(action)
        elif action == "cancel":
            self.capture = None
            self.clock.stop()
            release(self)
            self.fill()
        elif action == "batch":
            history = self.page.parts["history"]
            self.page.open_part("history")
            history.show_batch(self.recordings["B"]["batch"])
        elif action.startswith("rate "):
            self.recordings["B"]["outcome"] = action[5:]
            self.save()
            self.fill()
        else:
            {"report": self.report, "csv": self.csv, "frames": self.import_frames}[action]()

    def record(self, key):
        if self.capture:
            return
        if key in self.recordings and not ask.confirm(self, f"Record {key} again?", "This replaces the earlier recording.", "Record"):
            return
        if why := hold(self):
            return self.notice.say(why)
        self.notice.say("")
        self.frame_text, self.before = "", conditions(self.desk)[2:]
        self.info = experiments.begin(key, self.workload.text(), self.recordings, self.desk.history.rows)
        self.capture = (key, [])
        self.meter = self.meter or monitor.Monitor()
        self.clock.start()
        self.fill()

    def tick(self):
        if not self.capture:
            return
        key, rows = self.capture
        experiments.sample_time(self.info)
        rows.append(self.meter.sample())
        if len(rows) >= 30:
            self.clock.stop()
            run = experiments.finish(self.info, rows, self.desk.history.rows)
            if self.before != conditions(self.desk)[2:]:
                run.pop("batch", None)
                run["note"] = "Game Boost started or stopped during recording. Repeat the run."
            self.recordings[key], self.capture = run, None
            release(self)
            self.save()
            announce(self, f"Recording {key} finished")
        self.fill()

    def save(self):
        try:
            if self.damaged:
                shutil.copyfile(self.path, self.path.with_name(f"samples-damaged-{uuid.uuid4().hex}.json"))
                self.damaged = False
                self.notice.say("The damaged file was kept next to the new one.")
            engine.atomic(self.path, json.dumps(self.recordings).encode())
        except OSError as exc:
            self.notice.say(f"These readings are kept until you close Kiln, but could not be saved: {exc}")

    def copy_damaged(self):
        path = ask.save_file(self, "Save a copy", "samples-damaged.json", "JSON (*.json)")
        if path:
            try:
                shutil.copyfile(self.path, path)
            except OSError as exc:
                ask.tell(self, "The copy was not saved", str(exc))

    def import_frames(self):
        path = ask.open_file(self, "Open a frame summary", "JSON (*.json)")
        if path:
            try:
                self.frame_text = experiments.frame_summary(Path(path))
                self.fill()
            except (OSError, ValueError, OverflowError, RecursionError) as exc:
                ask.tell(self, "This file cannot be shown", str(exc))

    def report(self):
        path = ask.save_file(self, "Save report", "Kiln.html", "Web page (*.html)")
        if path:
            try:
                engine.atomic(Path(path), comparison.report(self.recordings).encode("utf8"))
            except OSError as exc:
                ask.tell(self, "The report was not saved", str(exc))

    def csv(self):
        path = ask.save_file(self, "Save readings", "Kiln.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as file:
                    out = csv.writer(file)
                    out.writerow(["Run", "Date", "Sample", *comparison.UNIT])
                    for key, data in self.recordings.items():
                        for i, values in enumerate(data["rows"], 1):
                            out.writerow([key, data["date"], i, *values])
            except OSError as exc:
                ask.tell(self, "The readings were not saved", str(exc))

    def shut(self):
        self.clock.stop()
        self.capture = None
        release(self)
        if self.meter:
            self.meter.gpu.close()


class History(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page, self.desk = page, page.desk
        self.batch, self.states = None, {}
        col = box(self, gap=8)
        col.addWidget(inset(label("Every setting Kiln changed, with the old value. Removed apps and deleted files are not here, because those cannot be undone.", 14, tone="sub")))
        self.notice = Notice()
        col.addWidget(self.notice)
        self.list = Rows("History")
        self.list.acted.connect(self.act)
        col.addWidget(self.list, 1)
        self.desk.changed.connect(self.fill)

    def opened(self):
        self.batch = None
        self.fill()

    def show_batch(self, batch):
        self.batch = batch
        self.fill()

    def fill(self):
        history = self.desk.history
        waiting = {r["uid"] for r in model.workflows.pending_restarts(history)}
        self.settings, self.plans = self.desk.names()
        rows = []
        restarts = model.waiting_text(*model.waiting(history))
        if restarts:
            rows.append(Row("restart", restarts, "Do it when it suits you. Kiln never restarts your PC.", lead="clock-3", tone="heat"))
        stored = history.rows
        if self.batch:
            stored = [r for r in stored if r.get("batch") == self.batch]
            rows.append(Row("filter", "Only the changes you compared", actions=(("everything", "Show all"),), lead="list-filter"))
        groups = []
        for r in stored:
            if groups and r.get("batch") and groups[-1][0].get("batch") == r["batch"]:
                groups[-1].append(r)
            else:
                groups.append([r])
        for group in groups:
            first = group[0]
            live = [r for r in group if r["state"] != "restored" and r.get("tier") != "manual"]
            actions = (("batch", "Undo all"),) if len(live) > 1 and first.get("batch") else ()
            rows.append(Row("batch:" + str(first.get("batch") or first["uid"]), model.when(first["when"]), plural(len(group), "change"), actions=actions, header=True, data=first.get("batch")))
            for r in group:
                rows.append(self.row(r, waiting))
        if not stored and not self.batch:
            rows.append(Row("none", "No changes yet", "When Kiln changes a setting, the old value shows up here so you can go back."))
        self.list.show_rows(rows)

    def row(self, r, waiting):
        text, tone, section = model.history_state(r, waiting)
        actions, failed = (), r["state"] == "restored" and r.get("verification") == "failed"
        if r["state"] == "pending" or section in ("blocked", "unsure") and not failed:
            actions = (("check", "Check again"), ("undo", "Undo"))
        elif r["state"] != "restored":
            actions = (("undo", "Undo"),)
        old, new = model.values(r, self.settings, self.plans)
        why = words.blocked(r["error"]) if r.get("error") else ""
        if failed:  # The old value was read back, so there is nothing to undo.
            body = f"Nothing was changed. {why}"
        elif r["state"] == "restored":
            body = f"Back to the old value: {old}. Kiln had set: {new}."
        else:
            body = f"Old value: {old}. Kiln's value: {new}."
            if section == "unsure" and r["state"] == "pending":
                body = f"Windows may have taken this change, or part of it. {why}".strip() + "\n" + body
            elif section == "unsure":
                body = f"{words.refused(r.get('error') or 'Interrupted change')}\n{body}"
            elif section == "blocked":
                body = f"Something else changed this setting after Kiln did. {body}"
        meta = [(text, tone)]
        if r.get("tier") == "manual":
            meta.append(("Manual", "sub"))
        lead = {"applied": "circle-check", "waiting": "clock-3", "blocked": "circle-alert", "unsure": "circle-alert", "undone": "rotate-ccw"}[section]
        return Row(r["uid"], model.row_title(r), body, tuple(meta), actions, lead=lead, tone=tone, locked=r["state"] == "restored", data=r)

    def act(self, key, action):
        if action == "everything":
            self.batch = None
            return self.fill()
        if action == "check":
            state = self.approval([self.list.row(key).data])
            if not self.desk.recheck(key, lambda results, error: self.rechecked(key, results, error), asked=state):
                self.notice.say("Kiln is still finishing another change. Try again in a moment.")
            elif state:
                self.notice.say(f"{words.started(state)} Kiln only reads.")
            return
        if action == "undo":
            row = self.list.row(key).data
            title = model.row_title(row)
            state = self.approval([row])
            extra = "\n\n" + words.approval(state, "Undo") if state else ""
            if ask.confirm(self, "Undo this change?", f"{title}\n\nKiln puts the old value back, unless something else has changed it since.{extra}", "Undo"):
                self.start(state, uid=key)
        elif action == "batch":
            batch = self.list.row(key).data
            rows = [r for r in self.desk.history.rows if r.get("batch") == batch and r["state"] != "restored"]
            names = "\n".join(model.row_title(r) for r in rows)
            if state := self.approval(rows):
                names += "\n\n" + words.approval(state, "Undo all", sum(map(model.workflows.elevates, rows)) > 1)
            if ask.confirm(self, f"Undo {plural(len(rows), 'change')}?", names, "Undo all"):
                self.start(state, batch=batch)

    def approval(self, rows):
        """What Windows will do about these rows, or "" when none of them needs an administrator."""
        return self.desk.consent() if any(map(model.workflows.elevates, rows)) else ""

    def start(self, state="", **target):
        """`state` is what the question said about Windows' approval. The engine checks that it is still true."""
        if self.desk.undo(self.told, **target, asked=state):
            self.notice.say("Undoing." + (" " + words.started(state) if state else ""))
        else:
            self.notice.say("Kiln is still finishing another change. Try again in a moment.")

    def told(self, results, error):
        good = sum(r.state == "restored" for r in results)
        bad = [r for r in results if r.state in ("failed", "externally changed")]
        parts = []
        if good:
            parts.append(f"{plural(good, 'change')} undone.")
        for r in bad[:3]:
            row = next((x for x in self.desk.history.rows if x["uid"] == r.uid), None)
            parts.append(f"{model.row_title(row) if row else 'This change'} was not undone. {words.refused(r.message or 'outside this edit')}")
        notes = [model.after_undo(row) for row in self.desk.history.rows if row["uid"] in {r.uid for r in results if r.state == "restored"}]
        parts += dict.fromkeys(filter(None, notes))
        if error:
            parts.append(f"Kiln stopped early. {words.refused(error)}")
        self.notice.say(" ".join(parts), "OK", lambda: self.notice.say(""))
        self.fill()

    def rechecked(self, uid, results, error):
        """Checking again only reads. The answer is what History knows now."""
        row = next((r for r in self.desk.history.rows if r["uid"] == uid), None)
        why = error or (results[0].message if results else "")
        name = model.row_title(row) if row else "This change"
        if self.desk.back(results, error):
            text = "Windows now handles approval differently than a moment ago, so Kiln did not check anything. Press Check again to go ahead."
        elif row and row["state"] == "restored":
            text = f"{name} is not on. The old value is in place, so there is nothing to undo."
        elif row and row.get("verification") == "externally changed":
            text = f"{name} has a different value now. Something else changed it, so Kiln leaves it alone."
        elif row and row["state"] == "applied" and not why:
            text = f"{name} is in place. You can undo it here."
        else:
            text = f"{name} is still unconfirmed. {words.blocked(why)} Try again after a restart, or press Undo to put the old value back."
        self.notice.say(text, "OK", lambda: self.notice.say(""))
        self.fill()

    def shut(self):
        pass
