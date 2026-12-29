"""Plan, progress and result. Every batch of changes goes through this one screen."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QStackedWidget, QWidget

from ui import ask, model, words
from ui.rows import Row, Rows
from ui.theme import announce
from ui.widgets import Button, Mark, Notice, Tabs, box, inset, label


def plural(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def footer(width=980, side=38):
    """The bar at the bottom of a page. Its contents line up with the column above."""
    bar = QFrame()
    bar.setObjectName("footer")
    outer = box(bar, True)
    inner = QWidget()
    inner.setMaximumWidth(width)
    outer.addStretch(1)
    outer.addWidget(inner, 1000)
    outer.addStretch(1)
    return bar, box(inner, True, (side, 11, side, 11), 9)


def centred(layout, widget, width=980):
    """Keep one readable column in the middle of a wide window."""
    row = box(horizontal=True)
    widget.setMaximumWidth(width)
    row.addStretch(1)
    row.addWidget(widget, 1000)
    row.addStretch(1)
    layout.addLayout(row, 1)


class Flow(QWidget):
    closed = Signal()

    def __init__(self, desk, others=lambda: [], act=None, checked=lambda: ""):
        """`others` gives rows for things Kiln cannot switch itself. `act(row, action)` handles their buttons.
        `checked` sums up the hardware check in one line."""
        super().__init__()
        self.desk, self.others, self.act_other, self.checked = desk, others, act, checked
        self.offers, self.on, self.names, self.results, self.batch = [], {}, {}, [], None
        self.maximum = self.staged = self.guided = False
        layout = box(self)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self.build_plan()
        self.build_work()
        self.build_result()
        desk.planned.connect(self.refreshed)

    # Plan -----------------------------------------------------------------------------

    def build_plan(self):
        page = QWidget()
        outer = box(page)
        body = QWidget()
        col = box(body, margin=(24, 14, 24, 0), gap=6)
        top = box(horizontal=True, margin=(14, 0, 14, 0), gap=10)
        self.title = label("", 24, 600, display=True)
        top.addWidget(self.title, 1)
        self.modes = Tabs([("core", "Recommended"), ("max", "Maximum performance")], name="What to tick")
        self.modes.changed.connect(lambda key: self.mode(key == "max"))
        top.addWidget(self.modes)
        col.addLayout(top)
        self.intro = inset(label("", 14, tone="sub"))
        col.addWidget(self.intro)
        self.note = Notice()
        col.addWidget(self.note)
        col.addSpacing(4)
        self.list = Rows("Changes in this plan")
        self.list.ticked.connect(self.tick)
        self.list.acted.connect(self.act)
        col.addWidget(self.list, 1)
        centred(outer, body)
        bar, row = footer()
        texts = box(gap=1)
        self.count = label("", 14, 600)
        self.needs = label("", 13, tone="sub")
        texts.addWidget(self.count)
        texts.addWidget(self.needs)
        row.addLayout(texts, 1)
        row.addWidget(Button("Cancel", self.leave))
        self.go = Button("Apply", self.apply, "primary")
        row.addWidget(self.go)
        outer.addWidget(bar)
        self.stack.addWidget(page)

    def plan(self):
        """The plan built for this PC. It always opens on Recommended, also when nothing is left there."""
        self.guided = True
        self.title.setText("Your plan")
        self.modes.show()
        self.offers = self.desk.offers()
        self.sizes = {m: len(self.wanted(m)) for m in (False, True)}
        self.modes.buttons["core"].say(f"Recommended ({self.sizes[False]})")
        self.modes.buttons["max"].say(f"Maximum performance ({self.sizes[True]})")
        self.modes.choose("core", quiet=True)
        self.mode(False)
        self.open_plan()

    def wanted(self, maximum):
        """The control keys one of the two choices ticks."""
        on = {e.key: self.desk.on(c, found, maximum) for e, c, found in self.offers}
        return {k for k, ticked in model.exclusive(on, self.offers).items() if ticked}

    def act(self, key, action):
        if action == "measure":
            self.leave()
            return self.desk.goto("Results", "compare")
        if action == "max":
            return self.modes.choose("max")
        if action == "boost":
            self.leave()
            return self.desk.goto("Boost")
        if action == "hardware":
            self.leave()
            return self.desk.goto("Home")
        row = self.list.row(key)
        if self.act_other and row:
            self.act_other(row, action)
            if action in ("why", "how"):
                self.fill(False)

    def review(self, title, pairs, notes=(), intro="", ticked=None):
        """Look over chosen settings before they are written. Manual settings never get this far."""
        self.guided = False
        self.title.setText(title)
        self.modes.hide()
        self.offers = [(e, c, False) for e, c in pairs if e.tier != "manual" and c.setting.tier != "manual"]
        self.on = model.exclusive({e.key: ticked is None or c.setting.id in ticked for e, c, _ in self.offers}, self.offers)
        self.intro.setText(intro or "Untick anything you do not want. Nothing changes until you press Apply.")
        self.note.say("\n".join(notes))
        self.fill()
        self.open_plan()

    def open_plan(self):
        self.staged = True
        self.stack.setCurrentIndex(0)
        self.list.setFocus(Qt.FocusReason.OtherFocusReason)

    def mode(self, maximum):
        self.maximum = maximum
        wanted = self.wanted(maximum)
        self.on = {e.key: e.key in wanted for e, _, _ in self.offers}
        loose = any(found and e.key not in self.wanted(True) for e, _, found in self.offers)
        basics = "Kiln's check found something below that is your call, so it is not ticked. " if loose else "The basics are already right on this PC. "
        if maximum:
            start = "Adds the extras to the recommended changes. " if self.sizes[False] else basics + "These are the extras. "
            text = start + "Each extra costs something, such as heat, power or a feature, so read the cost before you apply."
        elif self.sizes[False]:
            text = "Built for this PC. Untick anything you do not want. Nothing changes until you press Apply."
        else:
            text = basics + ("The extras are under Maximum performance." if self.sizes[True] else "There is nothing Kiln would switch.")
        self.intro.setText(text)
        self.note.say("")
        self.fill()

    def sections(self):
        if not self.guided:
            yield "", "", self.offers
            return
        found = [o for o in self.offers if o[2]]
        rest = [o for o in self.offers if not o[2]]
        yield "Found on this PC", "Kiln's check found these.", found
        for tier in ("core", "max", "experimental"):
            yield words.TIERS[tier], words.TIER_HELP[tier], [o for o in rest if o[0].tier == tier]

    def fill(self, top=True):
        rows = []
        for title, help_, offers in self.sections():
            if not offers:
                continue
            if title:
                rows.append(Row("head:" + title, title, help_, header=True))
            for e, c, _ in offers:
                body = e.what + words.caution(e.cost)
                rows.append(Row(e.key, e.title, body, model.marks(e, c), check=self.on.get(e.key, False), data=e))
        others = self.others() if self.guided else []
        if self.guided and not self.sizes[False] and not self.maximum:
            rows[:0] = self.basics()
            others = [r for r in others if r.key != "go:boost"]
        elif not rows:
            rows = [Row("none", "Nothing to change", "Every setting Kiln would offer here is already in place.")]
        if others:
            at = sum(r.key.startswith("none") for r in rows) if rows[0].key == "none" else sum(1 + len(o) for t, _, o in self.sections() if o and t in ("Found on this PC", words.TIERS["core"], words.TIERS["max"]))
            rows[at:at] = [Row("head:others", "Also worth doing", "These help this PC too, but only you can do them.", header=True), *others]
        self.list.show_rows(rows, top=top)
        self.total()

    def basics(self):
        """Nothing is recommended. Say so, and point to where the likely gains are instead of ticking extras."""
        loose = any(found for *_, found in self.offers)
        title = "Nothing is ticked for you" if loose else "The basics are already right"
        if self.sizes[True]:
            text = "Kiln found no change that is clearly worth making for you. The extras under Maximum performance each cost something, so look at them only if you want to squeeze out more."
            actions = (("measure", "Test before and after"), ("max", "See Maximum performance", "primary"))
        else:
            text = "Every setting Kiln would switch is already in place. If a game still feels slow, measure it before you change more."
            actions = (("measure", "Test before and after"),)
        return [
            Row("none", title, text, actions=actions, lead="circle-check"),
            Row("none:boost", "Game Boost", "Slows the background apps you pick while you play. This is where a gain is most likely, as long as apps run next to your game.",
                actions=(("boost", "Open Game Boost"),), lead="gauge"),
            Row("none:check", "Hardware check", self.checked(), actions=(("hardware", "Show the list"),), lead="cpu"),
        ]  # fmt: skip

    def tick(self, key, on):
        self.on[key] = on
        before = dict(self.on)
        model.exclusive(self.on, self.offers, last=key)
        if before != self.on:
            self.note.say("A new power plan brings its own power settings, so those cannot change in the same go. Apply the plan first, then come back.")
            self.fill(False)
        self.total()

    def chosen(self):
        return [(e, c) for e, c, _ in self.offers if self.on.get(e.key)]

    def total(self):
        chosen = self.chosen()
        admin = sum(e.admin for e, _ in chosen)
        boots = sum(model.activation(c.setting) == "reboot" for _, c in chosen)
        outs = sum(model.activation(c.setting) == "sign out" for _, c in chosen)
        self.count.setText(f"{plural(len(chosen), 'change')} selected" if chosen else "Nothing selected")
        parts = []
        retried = any(e.retried for e, _ in chosen)
        self.asked = self.desk.consent() if admin or retried else ""
        if admin:
            some = admin < len(chosen)
            if some and self.asked == "asks":
                parts.append(f"Windows will ask for approval for {admin} of them")
            else:
                parts.append(words.approval(self.asked, "Apply", admin > 1).rstrip("."))
        if retried:
            parts.append(words.retried(self.asked))
        if boots:
            parts.append(f"{boots} need{'s' if boots == 1 else ''} a restart")
        if outs:
            parts.append(f"{outs} need{'s' if outs == 1 else ''} a sign-out")
        self.needs.setText(". ".join(parts) + "." if parts else "Every change can be undone in Results.")
        self.go.say(f"Apply {plural(len(chosen), 'change')}" if chosen else "Apply")
        self.go.setEnabled(bool(chosen) and not self.desk.writing)

    def refreshed(self):
        """A new plan arrived. A plan on screen keeps the user's ticks and its values are checked again on apply."""
        if self.staged and self.stack.currentIndex() == 0:
            self.total()

    def leave(self):
        self.staged = False
        self.closed.emit()

    # Progress -------------------------------------------------------------------------

    def build_work(self):
        page = QWidget()
        col = box(page, margin=40, gap=14)
        col.addStretch(2)
        self.mark = Mark(84)
        col.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignHCenter)
        self.step = label("", 22, 600, display=True)
        self.step.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(self.step)
        self.now = label("", 14, tone="sub")
        self.now.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(self.now)
        col.addStretch(3)
        self.stack.addWidget(page)

    def busy(self, title, text):
        self.mark.fill(0)
        self.step.setText(title)
        self.now.setText(text)
        self.stack.setCurrentIndex(1)
        announce(self, title)

    def apply(self):
        chosen = self.chosen()
        if not chosen:
            return
        self.names = {c.setting.id: (e, c) for e, c in chosen}
        admin = any(e.admin for e, _ in chosen)
        if self.asked and self.desk.consent() != self.asked:  # Never start on a promise that is no longer true.
            return self.again()
        self.staged = False

        def progress(count, total, result):
            self.mark.fill(count / max(1, total))
            self.step.setText(f"{count} of {total} done")
            self.now.setText(self.name(result.id))

        started = self.desk.apply([c for _, c in chosen], progress, self.finished, asked=self.asked)
        if not started:
            self.staged = True
            return self.note.say("Kiln is still finishing another change. Try again in a moment.")
        self.busy(
            f"Applying {plural(len(chosen), 'change')}",
            words.started(self.asked) if admin else "Each value is saved first, so it can be undone.",
        )

    def again(self):
        """Windows' approval changed after this page described it. Nothing was started, so the person decides again."""
        self.staged = True
        self.stack.setCurrentIndex(0)
        self.total()
        self.note.say("Windows now handles approval differently than a moment ago. Read the line at the bottom, then press Apply again.")

    def name(self, key):
        if key in self.names:
            e, c = self.names[key]
            return f"{e.title}: {model.option(c.setting)}" if c.setting.mode in ("driver", "power", "plan") else e.title
        row = next((r for r in self.desk.history.rows if r["id"] == key), None)
        return model.row_title(row) if row else key

    # Result ---------------------------------------------------------------------------

    def build_result(self):
        page = QWidget()
        outer = box(page)
        body = QWidget()
        col = box(body, margin=(24, 18, 24, 0), gap=6)
        self.headline = inset(label("", 26, 600, display=True))
        col.addWidget(self.headline)
        self.summary = inset(label("", 14, tone="sub"))
        col.addWidget(self.summary)
        self.trouble = Notice("warning")
        col.addWidget(self.trouble)
        col.addSpacing(6)
        self.done_list = Rows("What happened")
        self.done_list.acted.connect(lambda *_: (self.leave(), self.desk.goto("Results", "history")))
        col.addWidget(self.done_list, 1)
        centred(outer, body)
        bar, row = footer()
        self.back_out = Button("Undo all", self.undo_all, symbol="rotate-ccw")
        row.addWidget(self.back_out)
        row.addStretch(1)
        self.measure = Button("Measure the difference", lambda: (self.leave(), self.desk.goto("Results", "compare")))
        row.addWidget(self.measure)
        self.done_button = Button("Done", self.leave, "primary")
        row.addWidget(self.done_button)
        outer.addWidget(bar)
        self.stack.addWidget(page)

    def finished(self, results, error):
        if self.desk.back(results, error):
            return self.again()
        self.results = results
        self.batch = next((r.batch for r in results if r.batch), None)
        self.show_results(error)

    def show_results(self, error="", undone=False):
        """Every sentence here comes from History, not from the absence of an error."""
        history = self.desk.history
        groups = {"applied": [], "waiting": [], "unsure": [], "blocked": [], "undone": []}
        icons = {"applied": "circle-check", "waiting": "clock-3", "undone": "rotate-ccw"}

        def add(section, key, name, reason, text, color, entry=None):
            actions = (("history", "Open History"),) if section == "unsure" else ()
            groups[section].append(Row(key, name, reason, ((text, color),), actions, lead=icons.get(section, "circle-alert"), tone=color, data=entry))

        for r in self.results:
            e, c = self.names.get(r.id, (None, None))
            text, color, section = model.outcome(r.state, model.activation(c.setting) if c else "")
            reason = words.undone(r.message) if r.state == "restored" and r.message else ""
            if section == "blocked":
                reason = words.refused(r.message or "outside this edit") if undone else words.blocked(r.message) or "It is already set this way."
                if undone:
                    text = "Not undone"
                elif model.settled(r, history) == "pending":
                    text, color, section = model.UNSURE
                    reason = f"Windows may have taken it. {reason}"
            add(section, r.uid or r.id, self.name(r.id), reason, text, color, e)
        told = {r.id for r in self.results}
        if undone:
            for row in (r for r in history.rows if r.get("batch") == self.batch and r["state"] != "restored" and r["id"] not in told):
                add("blocked", row["uid"], self.name(row["id"]), "Kiln stopped before it got to this one.", "Not undone", "danger")
        else:
            lost = {r["id"]: r for r in model.open_rows(history, [k for k in self.names if k not in told])}
            self.batch = self.batch or next((r.get("batch") for r in lost.values()), None)
            for key in (k for k in self.names if k not in told):
                if key in lost:
                    add("unsure", lost[key]["uid"], self.name(key), "Kiln got no answer about this one, so it may be on.", *model.UNSURE[:2])
                else:
                    add("blocked", key, self.name(key), "Kiln stopped before it got to this one.", "Not applied", "danger")
        saved, wait, unsure, bad, back = (len(groups[k]) for k in ("applied", "waiting", "unsure", "blocked", "undone"))
        saved += wait
        if undone:
            head = f"{back} of {plural(back + bad, 'change')} undone" if back and bad else f"{plural(back, 'change')} undone" if back else "Nothing was undone"
            tail = f"{bad} {'is' if bad == 1 else 'are'} still in place. Below is why, and what to do." if bad else "Everything is back the way it was." if back else ""
            if any(self.names.get(r.id) and model.activation(self.names[r.id][1].setting) in ("reboot", "sign out") for r in self.results if r.state == "restored"):
                tail += " Restart or sign out so Windows picks up the old values."
        elif saved:
            head = f"{plural(saved, 'change')} saved"
            tail = "Kiln read every one of these back from Windows. " + ("Some only start working after a restart or sign-out. " if wait else "")
            if unsure:
                tail += f"{unsure} more {'is' if unsure == 1 else 'are'} unconfirmed. Check History. "
            if bad:
                tail += f"{bad} {'was' if bad == 1 else 'were'} not applied. The reason is below."
        elif unsure:
            head = "Change unconfirmed. Check History" if unsure == 1 else f"{unsure} changes unconfirmed. Check History"
            tail = "Windows may or may not have taken " + ("it" if unsure == 1 else "them") + ". Kiln kept the old value" + ("" if unsure == 1 else "s") + ", so you can still undo."
        else:
            head, tail = "Nothing was changed", "Your settings are the way they were."
        self.headline.setText(head)
        self.summary.setText(tail.strip())
        self.trouble.say(f"Kiln stopped early. {words.refused(error) if undone else words.blocked(error)}" if error else "")
        rows = []
        for key, title, help_ in (
            ("unsure", "Not sure", "Check again in History reads the value without changing anything."),
            ("waiting", "Waiting for you", "Restart or sign out when it suits you. Kiln never restarts your PC."),
            ("blocked", "Not applied, and why" if not undone else "Not undone, and what to do", ""),
            ("applied", "Done", ""),
            ("undone", "Undone", ""),
        ):
            if groups[key]:
                rows += [Row("head:" + key, title, help_, header=True), *groups[key]]
        self.done_list.show_rows(rows, top=True)
        self.back_out.say("Undo the rest" if undone else "Undo all")
        self.back_out.setVisible(bool(self.batch) and bool(bad if undone else saved + unsure))
        self.measure.setVisible(not undone and saved > 0)
        self.stack.setCurrentIndex(2)
        self.done_button.setFocus(Qt.FocusReason.OtherFocusReason)
        announce(self, head + ". " + tail)

    def undo_all(self):
        def done(results, error):
            self.results = results
            self.show_results(error, undone=True)

        rows = [r for r in self.desk.history.rows if r.get("batch") == self.batch and r["state"] != "restored"]
        admin = sum(map(model.workflows.elevates, rows))
        state = self.desk.consent() if admin else ""
        if admin and state != "asks" and not ask.confirm(self, f"Undo {plural(len(rows), 'change')}?", words.approval(state, "Undo", admin > 1), "Undo"):
            return
        if self.desk.undo(done, batch=self.batch, asked=state):
            self.busy("Undoing the changes", words.started(state) if admin else "Kiln puts the old values back.")
        else:
            self.trouble.say("Kiln is still finishing another change. Try again in a moment.")
