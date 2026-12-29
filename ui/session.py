"""Game Boost: slow the apps you pick while you play, then put everything back."""

from collections import Counter, defaultdict
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QStackedWidget, QWidget

import boost
import monitor
from ui.flow import centred, footer, plural
from ui.rows import Row, Rows
from ui.theme import announce
from ui.widgets import Button, Notice, Poll, box, inset, label

WHY = {  # Plainer words for some of the engine's reasons
    boost.VOICE: "Voice chat, so nobody hears you cut out",
    boost.ANTICHEAT: "Anti-cheat. Kiln never touches it",
    boost.WINDOWS: "Part of Windows",
}


NAMES = {
    "chrome": "Google Chrome", "msedge": "Microsoft Edge", "firefox": "Firefox", "brave": "Brave", "opera": "Opera",
    "steamwebhelper": "Steam windows", "steam": "Steam", "epicgameslauncher": "Epic Games Launcher", "epicwebhelper": "Epic Games windows",
    "eadesktop": "EA app", "battle.net": "Battle.net", "galaxyclient": "GOG Galaxy", "riotclientux": "Riot Client", "upc": "Ubisoft Connect",
    "explorer": "File Explorer", "discord": "Discord", "spotify": "Spotify", "ms-teams": "Microsoft Teams", "code": "Visual Studio Code",
    "logioptionsplus": "Logi Options+", "githubdesktop": "GitHub Desktop",
}  # fmt: skip


def nice(exe):
    """A name people know, or the file name without its ending."""
    stem = exe[:-4] if exe.lower().endswith(".exe") else exe
    return NAMES.get(stem.lower(), stem)


def places(items):
    """{key: folder} for programs that share a name with another one in the list, so people can tell them apart."""
    items, names = list(items), Counter()
    names.update(name.lower() for _, name, path in items if path)
    return {key: path.rpartition("\\")[0] for key, name, path in items if path and names[name.lower()] > 1}


def plain(note):
    """Spotify.exe: Playing or recording sound -> Spotify was left alone. Playing or recording sound."""
    app, colon, why = note.partition(": ")
    return f"{nice(app)} was left alone. {why.rstrip('.')}." if colon and app.lower().endswith(".exe") else note


def clock(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def extras():
    """Which optional parts this PC supports: (power mode, CPU cores)."""
    try:
        mode = boost.PowerMode()
        power = bool(mode.supported and mode.plugged())
    except (OSError, ValueError, AttributeError):
        power = False
    try:
        cores = bool(boost.game_cpu_sets(boost.cpu_layout()))
    except (OSError, ValueError, RuntimeError):
        cores = False
    return power, cores


def games():
    """Detected games first, then other open windows, for games Kiln does not recognise."""
    found = boost.running_games()
    front = boost.foreground_game()
    if front in found:
        found.insert(0, found.pop(found.index(front)))
    seen = {g.pid for g in found}
    others = []
    table = None
    for _, pid, _, name, title in monitor.desktop_windows():
        if pid in seen:
            continue
        seen.add(pid)
        table = table or boost.table()
        proc = table.get(pid)
        path = boost.image(pid, proc.created) if proc else None
        if path and not boost.classify(name, path).locked:
            others.append((boost.Game(pid, proc.created, proc.name, path), title))
    return found, others


class Boost(QWidget):
    def __init__(self, desk):
        super().__init__()
        self.desk = desk
        self.apps, self.on, self.game, self.report = [], {}, None, None
        self.power_ok = self.cores_ok = False
        layout = box(self)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self.build_setup()
        self.build_live()
        self.look = Poll(self, 5000, self.find)
        self.beat = Poll(self, 1000, self.tick)
        self.stopping = False
        self.problem = ""  # Why the last Stop did not work. Shown until the next one.
        desk.recovered.connect(lambda _: self.total())
        desk.jobs.run("extras", extras, self.offer, lambda e: None)
        self.find()

    # Before ---------------------------------------------------------------------------

    def build_setup(self):
        page = QWidget()
        outer = box(page)
        body = QWidget()
        col = box(body, margin=(24, 16, 24, 0), gap=8)
        col.addWidget(inset(label("Game Boost", 24, 600, display=True)))
        col.addWidget(inset(label(
            "Slows the apps you pick while you play and puts them back when the game closes. Nothing is closed, and it needs no administrator rights.",
            14, tone="sub")))  # fmt: skip
        self.trouble = Notice("warning")
        self.weak = Notice("warning")
        self.limits = []
        col.addWidget(self.trouble)
        col.addWidget(self.weak)
        pick = box(horizontal=True, margin=(14, 0, 14, 0), gap=10)
        pick.addWidget(label("Game", 14, 600, wrap=False))
        self.choice = QComboBox()
        self.choice.setAccessibleName("Game")
        self.choice.setMinimumWidth(320)
        self.choice.currentIndexChanged.connect(self.picked)
        pick.addWidget(self.choice)
        self.hint = label("", 13, tone="sub")
        pick.addWidget(self.hint, 1)
        col.addSpacing(4)
        col.addLayout(pick)
        self.list = Rows("Background apps")
        self.list.ticked.connect(self.tick_app)
        col.addWidget(self.list, 1)
        centred(outer, body)
        bar, row = footer()
        more = box(gap=1)
        self.count = label("", 14, 600)
        more.addWidget(self.count)
        self.power = QCheckBox("Best performance power mode while you play")
        self.power.setToolTip("Kiln puts your own power mode back when the game closes.")
        self.power.toggled.connect(self.warn)
        self.cores = QCheckBox("Experimental: one thread per core, skip the first")
        self.cores.setToolTip(
            "The game gets one thread of every CPU core except the first. It cannot use the second thread of a core.\n"
            "Can help or hurt, depending on the game. Skipped when the game refuses it or an anti-cheat runs."
        )
        for check in (self.power, self.cores):
            check.hide()
            more.addWidget(check)
        row.addLayout(more, 1)
        self.go = Button("Start boost", self.start, "primary")
        row.addWidget(self.go, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addWidget(bar)
        self.stack.addWidget(page)

    def offer(self, found):
        self.power_ok, self.cores_ok = found
        self.power.setVisible(self.power_ok)
        self.cores.setVisible(self.cores_ok)

    def find(self):
        """Look for games every few seconds, but only while this page is open and nothing runs."""
        if self.desk.session:
            return
        self.desk.jobs.run("games", lambda: (*games(), boost.limits()), self.found, lambda e: self.trouble.say(f"Kiln could not list your games: {e}"))
        if not self.apps:
            self.list_apps()

    def found(self, value):
        known, others, self.limits = value
        self.warn()
        before = self.choice.currentData()
        items = [(nice(g.name), g) for g in known] + [(f"{title[:44]}  ({nice(g.name)})", g) for g, title in others]
        if [d for _, d in items] == [self.choice.itemData(i) for i in range(self.choice.count())]:
            return
        self.choice.blockSignals(True)
        self.choice.clear()
        for text, game in items:
            self.choice.addItem(text, game)
        at = next((i for i, (_, g) in enumerate(items) if g == before), 0)
        self.choice.setCurrentIndex(at if known or before else -1)
        self.choice.blockSignals(False)
        self.hint.setText(
            "" if known else "No game found. Start it first, or pick its window here." if items else "Start your game and it shows up here."
        )
        self.choice.setPlaceholderText("Pick a window")
        self.picked()

    def warn(self, *_):
        """Say when Windows will only do a part of what a boost asks for."""
        text = self.limits[0] if self.limits else boost.MODE_NOTE if self.power_ok and self.power.isChecked() else ""
        if text != self.weak.text.text():
            self.weak.say(text)

    def picked(self, *_):
        game = self.choice.currentData()
        if game != self.game:
            self.game = game
            self.list_apps()
        self.total()

    def list_apps(self):
        game = self.game
        self.desk.jobs.run("apps", lambda: boost.available(game), lambda apps: self.show_apps(apps, game), lambda e: self.trouble.say(f"Kiln could not list your apps: {e}"))

    def show_apps(self, apps, game):
        if self.desk.session:
            return
        if game != self.game:  # Another game was picked meanwhile. What is locked depends on the game.
            return self.list_apps()
        self.apps = apps
        rows, free = [], [a for a in apps if not a.locked]
        if free:
            rows.append(Row("head:free", "Slow these down while you play", "Ticked apps are safe to slow for almost everyone.", header=True))
        folders = places((a.key, a.name, a.path) for a in apps)
        for a in free:
            on = self.on.get(a.key, a.selected)
            size = "1 process" if len(a.pids) == 1 else f"{len(a.pids)} processes"
            where = f"\nIn {folders[a.key]}. Another program with this name is running too." if a.key in folders else ""
            rows.append(Row(a.key, nice(a.name), f"{a.category if a.category != boost.OTHER else 'App'}, {size}{where}", check=on, data=a))
        groups = defaultdict(list)
        for a in apps:
            if a.locked:
                groups[a.locked].append(nice(a.name))
        if groups:
            rows.append(Row("head:locked", "Left alone, and why", header=True))
            for why, names in sorted(groups.items(), key=lambda g: (g[0] == boost.WINDOWS, g[0])):
                text = ", ".join(sorted(set(names), key=str.casefold))
                rows.append(Row("why:" + why, WHY.get(why, why), text, lead="lock-keyhole", locked=True))
        self.list.show_rows(rows)
        self.total()

    def tick_app(self, key, on):
        self.on[key] = on
        self.total()

    def chosen(self):
        return [a for a in self.apps if not a.locked and self.on.get(a.key, a.selected)]

    def total(self):
        chosen = self.chosen()
        if self.desk.recovering:
            text = "Finishing the last game session first"
        elif not self.game:
            text = "Pick a game to start"
        elif chosen:
            text = f"{plural(len(chosen), 'app')} will slow down for {nice(self.game.name)}"
        else:
            text = "Tick at least one app"
        self.count.setText(text)
        self.go.setEnabled(bool(self.game and chosen) and not self.desk.session and not self.desk.recovering)

    def start(self):
        chosen = self.chosen()
        if not self.game or not chosen or self.desk.session or self.desk.recovering:
            return
        post = self.desk.jobs.post
        self.trouble.say("")
        session = boost.Session(
            self.game, [a.key for a in chosen],
            power_mode=self.power_ok and self.power.isChecked(),
            cpu_sets=self.cores_ok and self.cores.isChecked(),
            on_change=lambda report: post(self.show_report, report),
        )  # fmt: skip
        self.report, self.stopping, self.problem = None, False, ""
        if self.desk.start_session(session, lambda: None, self.refused):
            self.show_report(session.report())
        else:
            self.trouble.say("The boost did not start, because Kiln is still busy with the last one. Try again in a moment.")
            self.total()

    def refused(self, error):
        self.setup()
        self.trouble.say(f"The boost did not start: {error}")

    def setup(self):
        """Back to the first screen. The same game can be boosted again right away."""
        self.stack.setCurrentIndex(0)
        self.report = self.game = None
        self.find()
        self.picked()

    # During and after -----------------------------------------------------------------

    def build_live(self):
        page = QWidget()
        outer = box(page)
        band = QFrame()
        band.setObjectName("band")
        wide = box(band, True)
        wide.addStretch(1)
        inner = QWidget()
        inner.setMaximumWidth(980)
        wide.addWidget(inner, 1000)
        wide.addStretch(1)
        row = box(inner, True, (38, 20, 38, 24), 24)
        words = box(gap=4)
        self.state = label("", 26, 600, "band", display=True)
        self.state_text = label("", 14, tone="bandsub")
        words.addWidget(self.state)
        words.addWidget(self.state_text)
        row.addLayout(words, 1)
        self.time = label("", 34, 600, "band", wrap=False, display=True)
        self.time.setAccessibleName("Time since the boost started")
        row.addWidget(self.time)
        self.stop_button = Button("Stop", self.stop, "hero")
        row.addWidget(self.stop_button)
        outer.addWidget(band)
        body = QWidget()
        col = box(body, margin=(24, 10, 24, 12), gap=8)
        self.live = Rows("What the session is doing")
        self.live.acted.connect(lambda *_: self.desk.goto("Results", "compare"))
        col.addWidget(self.live, 1)
        centred(outer, body)
        self.stack.addWidget(page)

    def tick(self):
        session = self.desk.session
        if session and session.report().state in ("starting", "running", "restoring"):
            self.show_report(session.report())

    def stop(self):
        if not self.desk.session:
            return self.setup()
        self.stopping, self.problem = True, ""
        self.stop_button.setEnabled(False)
        self.stop_button.say("Restoring…")
        if not self.desk.stop_session("stopped", self.stopped, self.stop_failed):
            self.stop_failed("Kiln is still busy with something else, so the boost goes on.")

    def stopped(self, report):
        if self.desk.session or report.state == "finished":  # Otherwise the boost never started.
            self.show_report(report)

    def stop_failed(self, error):
        self.stopping = False
        self.problem = f"{str(error).rstrip('.')}. Press Stop boost again."
        self.show_report(self.desk.session.report() if self.desk.session else self.report)

    def show_report(self, r):
        if self.report and self.report.state == "finished" and r.state != "finished":
            return  # A late update from the running session.
        if self.stopping and r.state in ("starting", "running"):
            r = replace(r, state="restoring")  # Stop was pressed. The session is still busy with its last look.
        fresh = not self.report or self.report.state != r.state
        self.report = r
        done, game = r.state == "finished", nice(r.game)
        cpu = lambda v: "?" if v is None else f"{v:.1f}%"  # noqa: E731
        if done:
            self.desk.session = None
            head = {"game closed": f"{game} closed. Everything is back to normal", "stopped": "Boost stopped. Everything is back to normal"}.get(
                r.reason, f"Boost ended: {r.reason}")  # fmt: skip
            if r.failed:
                head = "Boost ended, but not everything went back"
            measured = r.before is not None and r.during is not None
            text = (
                f"Your background apps used {cpu(r.before)} of the CPU before and {cpu(r.during)} during the game."
                if measured
                else "The session was too short to measure your background apps."
            )
        elif r.state == "restoring":
            head, text = "Putting everything back", ""
        else:
            head = f"Boosting {game}"
            text = (
                f"Background CPU use went from {cpu(r.before)} to {cpu(r.during)}. It ends by itself when the game closes."
                if r.during is not None
                else "Slowing your background apps. It ends by itself when the game closes."
            )
        self.state.setText(head)
        self.state_text.setText(text if done else self.problem or text)
        self.time.setText(clock(r.seconds))
        self.stop_button.setEnabled(r.state != "restoring")
        self.stop_button.say("Done" if done else "Stop boost")
        rows = []
        if r.usage:
            rows.append(Row("head:apps", "What it did" if done else "Slowed right now", "CPU use of each app, as a share of the whole PC.", header=True))
            folders = places((u.path, u.app, u.path) for u in r.usage)
            for u in sorted(r.usage, key=lambda u: -(u.before or 0)):
                now = "during the game" if done else "now"
                change = f"{cpu(u.before)} before, {cpu(u.during)} {now}" if u.before is not None else f"{cpu(u.during)} {now}. It started while you played"
                if u.path in folders:
                    change += f"\nIn {folders[u.path]}"
                rows.append(Row(u.path or u.app, nice(u.app), change, lead="circle-check" if done else "timer"))
        facts = []
        if done:
            if r.restored:
                facts.append(Row("restored", f"{r.restored} processes put back", "Their original priority was checked after the change.", lead="rotate-ccw"))
            if r.gone:
                facts.append(Row("gone", f"{r.gone} closed while you played", "Nothing left to put back.", lead="info", tone="faint"))
            if r.kept:
                facts.append(Row("kept", f"{r.kept} changed by the app itself", "Kiln left the newer value alone.", lead="info", tone="faint"))
        for n, text in enumerate(r.failed):
            facts.append(Row(f"bad:{n}", text, "Restart this app to reset it. Kiln also tries again the next time it starts.", lead="circle-alert", tone="danger"))
        for n, text in enumerate(dict.fromkeys(plain(t) for t in (*r.spared, *r.notes))):
            facts.append(Row(f"note:{n}", text, lead="info", tone="faint"))
        if facts:
            rows += [Row("head:notes", "Good to know", header=True), *facts]
        if done:
            rows.append(Row("fps", "Did your FPS change?", "Lower background use does not always mean more FPS. Measure it to know.", actions=(("measure", "Measure FPS"),), lead="gauge"))
        if fresh or not self.live.rows() or [(a.key, a.title, a.body) for a in rows] != [(a.key, a.title, a.body) for a in self.live.rows()]:
            self.live.show_rows(rows, top=fresh)
        self.stack.setCurrentIndex(1)
        if fresh:
            announce(self, head)

    def shut(self):
        self.look.stop()
        self.beat.stop()

