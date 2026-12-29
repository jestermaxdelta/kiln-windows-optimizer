"""Home: what is slowing this PC down, one button, and what you got."""

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QStackedWidget, QWidget

import boost
import hwcheck
from ui import model, words
from ui.flow import Flow, plural
from ui.rows import Row, Rows
from ui.session import nice
from ui.theme import announce
from ui.widgets import Button, Mark, Notice, box, label

EXE = re.compile(r"(?:(?<=^)|(?<=[;:] ))[^;:]+?\.exe", re.I)
GO = {  # Findings that another page handles better than a Windows setting.
    "startup-load": ("Review startup apps", "Apps", "startup"),
    "background-load": ("Open Game Boost", "Boost", ""),
    "disk-space": ("Free up space", "Apps", "storage"),
}
NAMES = {
    "displays": "screens", "memory": "memory modules", "commit": "memory use", "graphics": "graphics card",
    "preferences": "Windows game settings", "power": "power settings", "storage": "drives", "security": "Windows security",
    "leftovers": "leftovers from other tweak tools", "tcp": "network tuning", "firmware": "firmware", "startup": "startup apps",
    "tasks": "sign-in tasks", "boot": "start-up time", "activity": "background activity",
    "driver": "graphics driver",
}  # fmt: skip


def named(text):
    """Program files by the name people know: chrome.exe becomes Google Chrome."""
    return EXE.sub(lambda m: nice(m[0]), text)


class Home(QWidget):
    def __init__(self, desk):
        super().__init__()
        self.desk = desk
        self.open_rows = set()
        self.empty = False  # Nothing to offer, so the main button leads to a measurement
        layout = box(self)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("body")
        col = box(body)
        col.addWidget(self.hero())
        self.column = QWidget()
        self.column.setMaximumWidth(980)
        inner = box(self.column, margin=(24, 12, 24, 24), gap=8)
        self.recovered = Notice()
        self.leftover = Notice("warning")
        self.unsure = Notice("warning")
        self.waits = Notice()
        for notice in (self.recovered, self.leftover, self.unsure, self.waits):
            inner.addWidget(notice)
        self.list = Rows("What Kiln found", fit=True)
        self.list.acted.connect(self.act)
        inner.addWidget(self.list)
        inner.addStretch(1)
        row = box(horizontal=True)
        row.addStretch(1)
        row.addWidget(self.column, 1000)
        row.addStretch(1)
        col.addLayout(row, 1)
        self.scroll.setWidget(body)
        self.stack.addWidget(self.scroll)
        self.flow = None
        desk.progress.connect(self.progress)
        desk.scanned.connect(self.show_state)
        desk.planned.connect(self.show_state)
        desk.matched.connect(self.show_state)
        desk.changed.connect(self.show_state)
        self.show_state()

    def hero(self):
        band = QFrame()
        band.setObjectName("band")
        row = box(band, True)
        row.addStretch(1)
        inner = QWidget()
        inner.setMaximumWidth(980)
        row.addWidget(inner, 1000)
        row.addStretch(1)
        inside = box(inner, True, (38, 22, 38, 28), 24)
        words_ = box(gap=5)
        inside.addLayout(words_, 1)
        self.headline = label("Checking this PC…", 30, 600, "band", display=True)
        self.subline = label("", 14, tone="bandsub")
        words_.addWidget(self.headline)
        words_.addWidget(self.subline)
        words_.addSpacing(13)
        buttons = box(horizontal=True, gap=6)
        self.main = Button("Optimize this PC", self.optimize, "hero")
        self.again = Button("Check again", self.rescan, "herolink")
        buttons.addWidget(self.main)
        buttons.addWidget(self.again)
        buttons.addStretch(1)
        words_.addLayout(buttons)
        self.mark = Mark(118)
        self.mark.fill(0)
        inside.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
        return band

    # State ----------------------------------------------------------------------------

    def progress(self, count, total):
        self.mark.fill(count / max(1, total))
        self.subline.setText(f"{count} of {total} checks done. Kiln only reads, nothing changes.")

    def rescan(self):
        self.mark.fill(0)
        self.desk.scan()
        self.show_state()

    def ranked(self):
        """One list for findings and recommended settings: [(level, order, row)], nothing twice."""
        desk, out, used = self.desk, [], set()
        for n, f in enumerate(desk.report.findings if desk.report else ()):
            hit = desk.fixes.get(f.id)
            if hit:
                used.add(hit[0].key)
            out.append((f.severity, n, self.finding(f, hit)))
        for n, (e, c) in enumerate(desk.chosen()):
            if e.key not in used:
                level = "medium" if e.setting.impact >= 70 else "low"
                out.append((level, 100 + n, self.setting(e, c, level)))
        covered = {"background": ("ram-low", "ram-pressure"), "storage": ("system-hdd",), "startup": ("startup-load",)}
        ids = {f.id for f in desk.report.findings} if desk.report else set()
        for n, topic in enumerate(desk.plan.advice if desk.plan else ()):
            if topic in words.ADVICE and not ids & set(covered.get(topic, ())):
                title, text, page, _ = words.ADVICE[topic]
                out.append(("info", 200 + n, Row("tip:" + topic, title, text, (), (("tip", "Show me"),) if page else (), None, "info", "faint")))
        if "background-load" not in ids and (names := self.launchers()):
            out.append(("info", 250, Row("go:boost", "Game Boost can slow your launchers while you play", f"Open now: {', '.join(names[:4])}. They go back to normal when the game closes.",
                                         (), (("boost", "Open Game Boost"),), None, "info", "faint")))  # fmt: skip
        return sorted(out, key=lambda r: (hwcheck.LEVELS.index(r[0]), r[1]))

    def launchers(self):
        """Game launchers that run right now, by the names people know."""
        apps = ((self.desk.report.facts if self.desk.report else {}).get("activity") or {}).get("apps", {})
        return sorted({nice(a["name"]) for k, a in apps.items() if a["category"] == boost.LAUNCHER or k == "steam.exe"}, key=str.casefold)

    def others(self):
        """What helps this PC but is not a switch Kiln can flip: startup apps, hardware, Game Boost."""
        rows = [r for _, _, r in self.ranked()]
        fixed = {"find:" + key for key in self.desk.fixes}
        info = {"find:" + f.id for f in (self.desk.report.findings if self.desk.report else ()) if f.severity == "info"}
        return [r for r in rows if not r.key.startswith("set:") and r.key not in fixed | info]

    def checked(self):
        """One line about the hardware check for the plan: what it found besides switches Kiln can flip."""
        open_ = [f for f in (self.desk.report.findings if self.desk.report else ()) if f.severity != "info" and f.id not in self.desk.fixes]
        if not open_:
            return "Memory speed, screen refresh rate, power, drives and drivers. Nothing stands out."
        return f"{plural(len(open_), 'finding')} that a setting cannot fix: " + ", ".join(named(f.title) for f in open_[:3]) + "."

    def finding(self, f, hit):
        key, action = "find:" + f.id, f.action
        actions, detail = [], []
        go = next((g for name, g in GO.items() if f.id.startswith(name)), None)
        if hit:
            actions.append(("fix", "Fix", "primary"))
        elif go:
            actions.append(("go", go[0]))
        elif action.kind == "page":
            actions.append(("open", "Open settings"))
        how, why = key + ":how" in self.open_rows, key in self.open_rows
        if action.steps and not hit:
            actions.append(("how", "Hide steps" if how else "How to fix"))
            if how:
                detail.append("\n".join(f"{n}. {step}" for n, step in enumerate(action.steps, 1)))
        if why:
            detail.append(f.detail)
            if f.gain != hwcheck.NO_FIGURE:
                detail.append("What to expect: " + f.gain)
            elif f.severity != "info":
                detail.append("What to expect: nobody has a reliable number for this. Measure it in Results.")
            actions.append(("source", "Source"))
        actions.append(("why", "Hide" if why else "Why"))
        opened = how or why
        return Row(key, named(f.title), named(f.measured), (), tuple(actions), None, "info" if f.severity == "info" else f.severity,
                   "faint", "\n\n".join(detail), opened, data=f)  # fmt: skip

    def setting(self, e, c, level):
        key = "set:" + e.key
        opened = key in self.open_rows
        detail = "\n\n".join(filter(None, (words.caution(e.cost).strip(), e.evidence + ".")))
        actions = (("fix", "Fix", "primary"), ("why", "Hide" if opened else "Why"))
        if opened:
            actions = (actions[0], ("source", "Source"), actions[1])
        return Row(key, e.title, e.what, (), actions, None, level, "faint", detail, opened, data=(e, c))

    def show_state(self):
        desk = self.desk
        busy = not desk.ready
        self.again.setEnabled(not busy and not desk.writing)
        ranked = self.ranked() if not busy else []
        big = [r for level, _, r in ranked if level in ("high", "medium")]
        small = [r for level, _, r in ranked if level == "low"]
        info = [r for level, _, r in ranked if level == "info"]
        core, extra = desk.chosen(), desk.chosen(True)
        others = [] if busy else self.others()
        if busy:
            self.headline.setText("Checking this PC…")
            self.main.say("Optimize this PC")
            if not self.subline.text():
                self.subline.setText("Kiln only reads. Nothing changes until you say so.")
        else:
            self.mark.fill(1)
            if desk.scan_error and desk.plan_error:
                head = "Kiln could not check this PC"
            elif big:
                head = f"{plural(len(big), 'thing')} {'is' if len(big) == 1 else 'are'} holding this PC back"
            else:
                head = "This PC is in good shape"
            sub = self.machine()
            if not core and not big:
                sub = "The basics are already right on this PC. " + (f"{plural(len(extra), 'optional extra')}, each with a cost, if you want to go further." if extra else "No configuration problems found.")
            elif small and not big:
                sub = f"Nothing is slowing it down much. {plural(len(small), 'smaller thing')} below, if you want {'it' if len(small) == 1 else 'them'}."
            if head != self.headline.text():
                announce(self, head)
            self.headline.setText(head)
            self.subline.setText(sub)
            self.empty = bool(desk.plan) and not (core or extra or others)
            self.main.say("Test before and after" if self.empty else "Optimize this PC")
        self.main.setEnabled(bool(desk.plan) and not busy and not desk.writing)
        rows = []
        for key, title, body, items in (
            ("big", "What to fix first", "", big),
            ("small", "Smaller things", "", small),
            ("info", "Good to know", "", info),
        ):
            if items:
                rows += [Row("head:" + key, title, body, header=True), *items]
        unknown = desk.report.unknown if desk.report and not busy else ()
        problems = [f"{NAMES.get(p.name, p.name).capitalize()}: {p.reason}" for p in unknown]
        if desk.scan_error and not busy:
            problems.append(f"The check stopped: {desk.scan_error}")
        if desk.plan_error and not busy:
            problems.append(f"Settings could not be read: {desk.plan_error}")
        if problems:
            opened = "unknown" in self.open_rows
            names = ", ".join(NAMES.get(p.name, p.name) for p in unknown) or "see the details"
            rows += [
                Row("head:unknown", "Not checked", header=True),
                Row("unknown", f"Kiln could not read {plural(len(problems), 'thing')}", names.capitalize() + ". Left out, not guessed.",
                    (), (("why", "Hide" if opened else "Why"),), lead="info", tone="faint", detail="\n".join(problems), open=opened),
            ]  # fmt: skip
        if not busy or not rows:
            self.list.show_rows(rows)
        self.list.setVisible(bool(rows))
        self.notices()

    def machine(self):
        facts = self.desk.report.facts if self.desk.report else {}
        parts = []
        cards = facts.get("graphics") or {}
        adapters = cards.get("adapters") if isinstance(cards, dict) else cards
        for a in adapters or ():
            if isinstance(a, dict) and a.get("name") and not a.get("software"):
                parts.append(a["name"])
                break
        memory = facts.get("memory") or {}
        total = sum((m.get("size") or 0) for m in memory.get("modules", ())) if isinstance(memory, dict) else 0
        if total:
            parts.append(f"{total / hwcheck.GIB:.0f} GB RAM")
        text = ", ".join(parts)
        return f"Checked just now. {text}." if text else "Checked just now."

    def notices(self):
        desk = self.desk
        unsure = sum(r["state"] == "pending" for r in desk.history.rows)
        self.unsure.say(
            f"Kiln could not confirm {plural(unsure, 'change')}. Check {'it' if unsure == 1 else 'them'} before you change anything else." if unsure else "",
            "Check in History", lambda: desk.goto("Results", "history"),
        )  # fmt: skip
        if desk.history.error:
            self.unsure.say("Kiln could not read its History file, so changes and undo are off for now. " + desk.history.error)
        text = model.waiting_text(*model.waiting(desk.history))
        self.waits.say(text and text + " Do it when it suits you.", "See which", lambda: desk.goto("Results", "history"))

    def welcome_back(self, text):
        self.recovered.say(text, "OK", lambda: self.recovered.say(""))
        self.show_unconfirmed()

    def show_unconfirmed(self):
        """Apps that may still be slowed. It comes back at every start until someone presses Got it."""
        names = boost.notice()
        apps = [nice(n) for n in names if n != boost.POWER_NAME]
        text = ""
        if apps:
            more = len(apps) - 8
            shown = [*apps[:8], f"{more} more"] if more > 1 else apps
            listed = ", ".join(shown[:-1]) + " and " + shown[-1] if len(shown) > 1 else shown[0]
            text = (f"Game Boost was cut off earlier, and Kiln can't tell whether {listed} may still be slowed. It left {'them' if len(apps) > 1 else 'it'} alone. "
                    f"Close and reopen {'these apps' if len(apps) > 1 else 'this app'} to be sure, or restart your PC.")  # fmt: skip
        if len(apps) < len(names):
            text += (" Also check" if apps else "Game Boost was cut off earlier. Check") + " the power mode in Windows Settings under Power. It may still be on Best performance."

        def seen():
            self.leftover.say("")
            try:
                boost.dismiss()
            except OSError as exc:
                self.recovered.say(f"Kiln could not remove this message, so it shows up again next time: {exc}", "OK", lambda: self.recovered.say(""))

        self.leftover.say(text, "Got it" if text else "", seen)

    # Actions --------------------------------------------------------------------------

    def act(self, key, action):
        self.act_on(self.list.row(key), action)

    def act_on(self, row, action):
        """A button on one of Home's rows. The plan shows some of the same rows."""
        key, data = row.key, row.data
        if action in ("why", "how"):
            self.open_rows ^= {key if action == "why" else key + ":how"}
            return self.show_state()
        if action == "tip":
            return self.desk.goto(*words.ADVICE[key[4:]][2:])
        if action == "boost":
            return self.desk.goto("Boost", "")
        if action == "source":
            return self.desk.open(data[0].source if isinstance(data, tuple) else data.source)
        if action == "fix":
            pair = data if isinstance(data, tuple) else self.desk.fixes.get(data.id)
            if pair:
                self.screen().review("One change", [pair], intro="Kiln saves the old value first, so you can undo this in Results.")
        elif action == "go":
            name = next(g for k, g in GO.items() if data.id.startswith(k))
            self.desk.goto(name[1], name[2])
        elif action == "open":
            self.desk.open(data.action.target)

    def screen(self):
        """The plan screen, built on first use so the window opens sooner."""
        if self.flow is None:
            self.flow = Flow(self.desk, self.others, self.act_on, self.checked)
            self.flow.closed.connect(lambda: self.stack.setCurrentIndex(0))
            self.stack.addWidget(self.flow)
        self.stack.setCurrentWidget(self.flow)
        return self.flow

    def optimize(self):
        if self.empty:
            return self.desk.goto("Results", "compare")
        self.screen().plan()


