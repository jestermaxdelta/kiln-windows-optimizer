"""Tweaks: every setting by category, network tests, saved sets, manual changes and what was left out."""

from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QCursor
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QMenu, QStackedWidget, QWidget

import catalog
import engine
import machine
import profiles
from ui import ask, model, network, words
from ui.flow import Flow, footer, plural
from ui.rows import Row, Rows
from ui.widgets import Button, Notice, Tabs, box, label, rule

SIDES = [("all", "All tweaks"), *((k, v[0]) for k, v in model.AREAS.items())]
EXTRA = [("sets", "Saved sets"), ("manual", "Manual"), ("left", "Left out, and why")]
INTRO = {
    "sets": "A set is a list of ordinary Windows and app settings. You always see it before anything changes. Manual settings are never part of a set.",
    "manual": "These can break something you use, so Kiln never ticks them for you. Open one at a time, read its warning, then decide.",
    "left": "Popular tweaks that Kiln does not offer, and the reason.",
}
GUIDES = {  # Engine guide groups by page area
    "games": ("Graphics",), "power": ("Processor & RAM",), "network": ("Network",), "windows": ("Windows",), "privacy": ("Privacy",),
    "notify": ("Focus",), "input": ("Input",), "apps": ("Apps",),
}  # fmt: skip
MANUAL_HELP = {
    "vendor": "Every service on this PC with Intel or HP in its name. Kiln explains the ones it knows, warns about the ones it does not, and locks the ones the PC may need to work.",
    "xbox": "Xbox sign-in, Game Pass, Minecraft, cloud saves and controllers rely on these.",
    "memory": "Risky on a PC with little memory.",
    "services": "Each one belongs to a Windows feature some people need.",
    "system": "Deep settings with side effects and little to gain.",
    "features": "Parts of Windows that other programs may need.",
}


class Tweaks(QWidget):
    def __init__(self, desk):
        super().__init__()
        self.desk = desk
        self.side, self.query = "all", ""
        self.asked = ""  # What the page last said about Windows' approval
        self.selected = {}  # Control: (entry, choice). Manual settings can never get in here.
        self.pool = {}
        layout = box(self)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        page = QWidget()
        outer = box(page)
        middle = box(horizontal=True)
        outer.addLayout(middle, 1)
        middle.addWidget(self.build_side())
        middle.addWidget(self.build_main(), 1)
        bar, row = footer(1286, 0)
        row.setContentsMargins(210, 11, 32, 11)
        self.tray = bar
        self.count = label("", 14, 600)
        row.addWidget(self.count, 1)
        row.addWidget(Button("Clear", self.clear, "link"))
        row.addWidget(Button("Save as a set", self.save_set))
        self.go = Button("Review changes", self.review, "primary")
        row.addWidget(self.go)
        outer.addWidget(bar)
        bar.hide()
        self.stack.addWidget(page)
        self.flow = None
        self.wait = QTimer(self)
        self.wait.setSingleShot(True)
        self.wait.setInterval(0)
        self.wait.timeout.connect(self.fill)
        desk.planned.connect(self.refresh)
        desk.scanned.connect(self.fill)
        self.refresh()

    # Layout ---------------------------------------------------------------------------

    def build_side(self):
        side = QWidget()
        side.setFixedWidth(186)
        col = box(side, margin=(14, 14, 6, 14), gap=2)
        self.tabs = Tabs(SIDES + EXTRA, "side", False, "Categories")
        self.tabs.row.insertWidget(len(SIDES), rule())
        self.tabs.row.insertSpacing(len(SIDES), 6)
        self.tabs.row.insertSpacing(len(SIDES) + 2, 6)
        self.tabs.changed.connect(self.show_side)
        col.addWidget(self.tabs)
        col.addStretch(1)
        return side

    def build_main(self):
        body = QWidget()
        body.setMaximumWidth(1100)
        col = box(body, margin=(10, 14, 18, 0), gap=8)
        bar = box(horizontal=True, gap=8)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Search every tweak, test and guide")
        self.find.setAccessibleName("Search every tweak")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(self.typed)
        self.find.installEventFilter(self)
        bar.addWidget(self.find, 1)
        self.tier = QComboBox()
        self.tier.setAccessibleName("Kind of tweak")
        for key, text in (("", "All kinds"), *words.TIERS.items()):
            if key != "manual":
                self.tier.addItem(text, key)
        self.state = QComboBox()
        self.state.setAccessibleName("State")
        for key, text in (("", "Any state"), ("available", "Can change"), ("set", "Already done"), ("blocked", "Not for this PC")):
            self.state.addItem(text, key)
        for combo in (self.tier, self.state):
            combo.currentIndexChanged.connect(lambda *_: self.fill())
            bar.addWidget(combo)
        col.addLayout(bar)
        self.intro = label("", 13, tone="sub")
        col.addWidget(self.intro)
        self.notice = Notice()
        col.addWidget(self.notice)
        self.network = network.Panel(self.desk, self.look_over)
        self.network.changed.connect(self.fill)
        self.network.hide()
        col.addWidget(self.network)
        self.list = Rows("Tweaks")
        self.list.ticked.connect(self.tick)
        self.list.acted.connect(self.act)
        col.addWidget(self.list, 1)
        return body

    def eventFilter(self, watched, event):
        if watched is self.find and event.type() == event.Type.KeyPress and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Return):
            self.list.setFocus(Qt.FocusReason.TabFocusReason)
            return True
        return super().eventFilter(watched, event)

    def open_part(self, part):
        self.stack.setCurrentIndex(0)
        self.find.clear()
        self.tabs.choose(part)

    def focus_search(self):
        self.stack.setCurrentIndex(0)
        self.find.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.find.selectAll()

    def escape(self):
        if self.stack.currentIndex() == 0:
            self.find.clear()

    # Content --------------------------------------------------------------------------

    def refresh(self):
        """A new scan arrived. Rows are built once here, so typing only filters them."""
        live = {e.key: e for e in self.desk.entries}
        for key in list(self.selected):
            e, c = self.selected[key]
            new = live.get(key)
            match = next((n for n in new.choices if n.setting.id == c.setting.id), None) if new else None
            if match and new.state == "available":
                self.selected[key] = (new, match)
            elif c.setting.mode != "gpu":  # Already applied, or gone from this PC.
                del self.selected[key]
        self.pool = {e.key: self.row(e) for e in self.desk.entries if e.tier != "manual"}
        self.static = {
            "guides": [
                (area, Row(f"guide:{area}:{n}", words.plain(title), words.plain(text), (("Do it yourself in Windows", "sub"),),
                           (("open", "Open"),) if target else (), data=target))
                for area, groups in GUIDES.items()
                for n, (title, text, target) in enumerate(g for name in groups for g in catalog.GUIDES.get(name, ()))
            ],
            "sets": [
                Row(f"set:{n}", p.title, words.plain(p.why), (), (("set", "Look inside"),), lead=p.icon, data=p)
                for n, p in enumerate(profiles.PRESETS)
            ],
            "left": [
                Row("left:" + key, key, words.LEFT_OUT.get(key, text), (), lead="x", tone="faint")
                for key, text in (self.desk.plan.left_out if self.desk.plan else {}).items()
            ],
            "manual": self.manual_rows(),
        }  # fmt: skip
        self.total()
        self.fill()

    def row(self, e):
        picked = self.selected.get(e.key)
        multi = e.choose
        blocked = e.state == "blocked"
        body = e.what + words.caution(e.cost)
        meta = model.marks(e, picked[1] if picked else None, tier=True)
        if blocked:
            meta = ((words.TIERS[e.tier], "sub"), (e.reason, "sub"))
        actions = ()
        if e.state == "available" and multi:
            actions = (("choose", "Change" if picked else "Choose"),)
        check = bool(picked) if e.state == "available" and not multi or picked else None
        area = model.AREAS[e.area][0]
        return Row(e.key, e.title, body, meta, actions, check, locked=blocked, data=e, find=f"{area} {e.setting.title} {e.setting.id}")

    def manual_rows(self):
        """Every manual setting by section, also the ones that are already off or not on this PC."""
        self.asked = self.desk.consent()
        entries = [e for e in self.desk.entries if e.tier == "manual"]
        blocked = dict(self.desk.plan.blocked) if self.desk.plan else {}
        ram = machine.psutil.virtual_memory().total if not self.desk.plan else machine.capabilities()["ram"]
        known = {e.setting.id for e in entries}
        rows = []
        for section, title in model.MANUAL:
            here = [self.manual_row(e) for e in entries if e.kind == section]
            if section == "vendor":
                for key, svc in (self.desk.plan.locked if self.desk.plan else {}).items():
                    here.append(Row(key, svc.display, f"Kiln leaves this one on. {svc.reason}", ((f"Service name: {svc.name}", "sub"), "Locked"),
                                    lead="lock-keyhole", tone="faint", locked=True, find="manual"))  # fmt: skip
            if section == "vendor" and not here and self.desk.plan:
                here = [Row("none:vendor", "This PC has no Intel or HP services", lead="info", tone="faint", locked=True)]
            if section == "xbox":
                missing = [n for n in model.XBOX if "service:" + n not in known and blocked.get("service:" + n, "").startswith("Not installed")]
                if missing:
                    here.append(Row(f"missing:{section}", f"{len(missing)} not on this PC", ", ".join(missing), lead="info", tone="faint", locked=True))
            for key, name in (("mma:MemoryCompression", "Memory compression"), ("feature", "Optional features")):
                if section == {"mma:MemoryCompression": "memory", "feature": "features"}[key] and key in blocked and key not in known:
                    text = blocked[key]
                    if text.startswith("Administrator scan"):
                        here.append(Row("scan:" + key, name, "Windows only shows the current state to an administrator. Checking changes nothing. " + words.approval(self.asked, "Check now").replace("admin change", "check"),
                                        (f"This PC has {ram / 2**30:.0f} GB of memory",) if section == "memory" else (),
                                        (("privileged", "Check now"),), lead="shield-check"))  # fmt: skip
                    else:
                        here.append(Row("scan:" + key, name, words.blocked(text), lead="info", tone="faint", locked=True))
            if not here:
                here = [Row(f"none:{section}", "Nothing here on this PC", lead="info", tone="faint", locked=True)]
            help_ = MANUAL_HELP[section]
            if section == "memory":
                help_ = f"This PC has {ram / 2**30:.0f} GB of memory. " + (
                    "With this little, turning compression off is likely to hurt." if ram <= 9 * 2**30 else "Turning compression off uses more of it."
                )
            rows += [Row("head:" + section, title, help_, header=True), *here]
        return rows

    def manual_row(self, e):
        actions, lead = (), "circle-alert"
        meta = [(f"Now: {e.now}" if e.now not in ("Already done", "Not done", "") else e.now, "sub")] if e.now else []
        if e.state == "available":
            actions = (("manual", "Read the warning"),)
        elif e.state == "set":
            lead, meta = "circle-check", [("Already off", "accent")]
        else:
            lead, meta = "lock-keyhole", [(e.reason, "sub")]
        if e.setting.mode == "service":
            meta.append(f"Service name: {e.setting.where}")
        return Row("manual:" + e.key, e.title, e.what + words.caution(e.cost), tuple(meta), actions, lead=lead, tone="heat" if actions else "accent",
                   locked=e.state == "blocked", data=e, find="manual")  # fmt: skip

    def show_side(self, side):
        self.side = side
        if self.query:
            self.find.blockSignals(True)
            self.find.clear()
            self.find.blockSignals(False)
            self.query = ""
        self.fill(top=True)

    def typed(self, text):
        self.query = " ".join(text.casefold().split())
        if self.query:  # A search looks everywhere, so the category list says so.
            self.side = "all"
            self.tabs.choose("all", quiet=True)
        self.wait.start()

    def matches(self, row, words_):
        return all(w in row.words for w in words_)

    def fill(self, top=False):
        query, side = self.query.split(), self.side
        tier, state = self.tier.currentData(), self.state.currentData()
        plain = not query and side in INTRO
        self.tier.setVisible(not plain)
        self.state.setVisible(not plain)
        tests = side == "network" and not query
        self.network.setVisible(tests)
        rows = []
        if plain:
            self.intro.setText(INTRO[side])
            rows = self.saved_rows() if side == "sets" else self.static[side]
        elif tests and self.network.view != "settings":
            self.intro.setText("")
            rows = self.network.rows()
        else:
            for key, name in SIDES[1:]:
                if side not in ("all", key) and not query:
                    continue
                here = [
                    r for r in self.pool.values()
                    if r.data.area == key and (not tier or r.data.tier == tier) and (not state or r.data.state == state) and self.matches(r, query)
                ]  # fmt: skip
                if not state and side != "all" and not query:
                    here.sort(key=lambda r: r.data.state != "available")
                if here:
                    rows += [Row("head:" + key, name, header=True)] if side == "all" or query else []
                    rows += here
            if not tier and not state and (query or side != "all"):
                guides = [r for area, r in self.static["guides"] if (query or area == side) and self.matches(r, query)]
                if guides:
                    rows += [Row("head:guides", "Do it yourself", "Kiln opens the right Windows page. You make the change.", header=True), *guides]
            cards = ((self.desk.report.facts.get("graphics") or {}) if self.desk.report else {}).get("adapters", ())
            if len(cards) > 1 and side == "games" and not query and not tier and not state:
                rows.insert(0, Row("gpu", "Pick the graphics card for one game", "This PC has two. Tells Windows which one a game should use.",
                                   (("Preference", "sub"),), (("gpu", "Choose a game"),)))  # fmt: skip
            if query and not tier and not state:
                extra = [r for name in ("sets", "manual", "left") for r in self.static[name] if not r.header and self.matches(r, query)]
                extra += [r for r in network.SEARCH if self.matches(r, query)]
                if extra:
                    rows += [Row("head:more", "Elsewhere in Kiln", header=True), *extra]
            found = sum(not r.header for r in rows)
            if query:
                self.intro.setText(f"{plural(found, 'result')} for “{self.find.text().strip()}”")
            elif side == "all":
                self.intro.setText(f"{plural(found, 'setting')}. Tick what you want, then review it. Nothing changes until you press Apply.")
            else:
                self.intro.setText("Tick what you want, then review it. Nothing changes until you press Apply.")
        if not rows:
            busy = not self.desk.plan and not self.desk.plan_error
            title = "Reading your settings…" if busy else "Nothing matches"
            hint = "This takes a few seconds the first time." if busy else self.desk.plan_error or "Try a shorter word, such as discord, mouse or power."
            rows = [Row("none", title, hint)]
        self.intro.setVisible(bool(self.intro.text()))
        self.list.show_rows(rows, top=top or bool(query))

    # Choosing -------------------------------------------------------------------------

    def pick(self, e, choice):
        """Add one setting to the selection. Returns False when it does not belong in a batch."""
        if e.tier == "manual" or choice.setting.tier == "manual":
            return False
        self.selected[e.key] = (e, choice)
        self.pool[e.key] = self.row(e)
        self.total()
        self.fill()
        return True

    def tick(self, key, on):
        e = self.pool[key].data
        if on and e.choices:
            self.pick(e, e.choices[0])
        else:
            self.selected.pop(key, None)
            self.pool[key] = self.row(e)
            self.total()
            self.fill()

    def act(self, key, action):
        row = self.list.row(key)
        if row is None:
            return
        if action == "choose":
            self.menu(row.data)
        elif action == "open":
            self.desk.open(row.data)
        elif action == "set":
            self.preview(row.data.title, row.data.keys, row.data.why)
        elif action == "every":
            suggested = profiles.RECOMMENDED - (profiles.EFFECTS - self.desk.ticks[False])
            self.preview("All ready-made sets", profiles.EVERY, "Suggested settings are ticked. The rest take something away, so tick them only if you want them.", suggested)
        elif action == "import":
            self.load_set()
        elif action == "manual":
            Manual(self, row.data).exec()
        elif action == "privileged":
            self.privileged()
        elif action == "gpu":
            self.pick_game()
        elif action == "goto":
            self.open_part("network")
            self.network.show_view(row.data)
        else:
            self.network.act(key, action)

    def menu(self, e):
        menu = QMenu(self)
        menu.setAccessibleName(e.title)
        now = menu.addAction(f"Now: {e.now}")
        now.setEnabled(False)
        picked = self.selected.get(e.key)
        for c in sorted(e.choices, key=lambda c: str(c.after)):
            act = QAction(model.option(c.setting), menu)
            act.setCheckable(True)
            act.setChecked(bool(picked and picked[1].setting.id == c.setting.id))
            act.triggered.connect(lambda *_, c=c: self.chosen(e, c))
            menu.addAction(act)
        if picked:
            menu.addSeparator()
            menu.addAction("Leave it as it is").triggered.connect(lambda *_: self.tick(e.key, False))
        spot = QCursor.pos()
        for i, r in enumerate(self.list.rows()):
            if r.key == e.key:
                index = self.list.model().index(i)
                rect = self.list.visualRect(index)
                button = self.list.painter_.layout(r, rect.width())["buttons"][-1].translated(rect.topLeft())
                spot = self.list.viewport().mapToGlobal(button.bottomLeft() + QPoint(0, 4))
        menu.popup(spot)
        self.opened = menu

    def chosen(self, e, c):
        if c.setting.mode == "plan":  # A plan switch changes what the other power settings mean.
            return self.look_over("Switch power plan", [(e, c)], "This goes on its own. Kiln reads the power settings of the new plan afterwards.")
        self.pick(e, c)

    def total(self):
        n = len(self.selected)
        self.tray.setVisible(bool(n))
        self.count.setText(f"{plural(n, 'change')} selected")

    def clear(self):
        self.selected.clear()
        self.refresh()

    def review(self):
        self.look_over("Your changes", list(self.selected.values()))

    def look_over(self, title, pairs, intro="", notes=(), ticked=None):
        """Open the shared review screen."""
        if self.flow is None:
            self.flow = Flow(self.desk)
            self.flow.closed.connect(lambda: self.stack.setCurrentIndex(0))
            self.stack.addWidget(self.flow)
        self.flow.review(title, pairs, notes, intro, ticked)
        self.stack.setCurrentWidget(self.flow)

    def pick_game(self):
        path = ask.open_file(self, "Choose a game or app", "Windows app (*.exe)")
        if not path:
            return
        path = str(Path(path))
        menu = QMenu(self)
        for mode, text in (("2", "The fast graphics card"), ("1", "The power saving graphics card")):
            menu.addAction(text).triggered.connect(lambda *_, m=mode: self.desk.prepare(engine.gpu_item(path, m), self.game_ready, self.failed))
        menu.popup(QCursor.pos())
        self.opened = menu

    def game_ready(self, pair):
        e, c = pair
        e.title = f"{Path(c.setting.where[1]).name}: " + ("fast graphics card" if c.after == "2" or "=2" in str(c.after) else "power saving graphics card")
        self.look_over("One game", [(e, c)])

    def failed(self, error):
        text = words.blocked(error) or "It is already set this way."
        self.notice.say(text, "OK", lambda: self.notice.say(""))

    def privileged(self):
        def done(problem):
            if self.desk.back((), problem):
                return again()
            self.notice.say(f"The administrator check did not run: {problem}" if problem else "", "OK", lambda: self.notice.say(""))

        def again():
            self.refresh()
            self.notice.say("Windows now handles approval differently than a moment ago. Read the row again, then press Check now.", "OK", lambda: self.notice.say(""))

        if self.desk.consent() != self.asked:  # Never start on a promise that is no longer true.
            return again()
        self.notice.say(f"{words.started(self.asked)} Kiln only reads.")
        if not self.desk.replan(True, done, asked=self.asked):
            self.notice.say("Kiln is still reading your settings. Try again in a moment.", "OK", lambda: self.notice.say(""))

    # Saved sets -----------------------------------------------------------------------

    def saved_rows(self):
        first = Row("import", "Open a set from a file", "Kiln reads setting names from the file and nothing else. No commands, no registry paths.",
                    actions=(("import", "Open a file"),), lead="folder-open")  # fmt: skip
        every = Row("every", "All of them together", "Every setting from the sets below that this PC supports. Only the ones Kiln suggests start ticked.",
                    actions=(("every", "Look inside"),), lead="layers")  # fmt: skip
        return [first, Row("head:sets", "Ready-made sets", header=True), every, *self.static["sets"]]

    def preview(self, title, keys, why="", ticked=None):
        """Match a set with the plan for this PC, then open the normal review."""
        plan = self.desk.plan
        if not plan:
            return self.notice.say("Kiln is still reading your settings. Try again in a moment.", "OK", lambda: self.notice.say(""))
        try:
            choices, notes = profiles.prepare(keys, plan)
        except ValueError as exc:
            return self.failed(exc)
        pairs = [(model.entry(c.setting, [c], now=model.value(c.setting, c.before)), c) for c in choices]
        reasons = [(name, words.blocked(why_not)) for kind, name, why_not in notes if kind == "blocked"]
        already = sum(not reason for _, reason in reasons)
        refused = [f"{words.plain(name)}: {reason}" for name, reason in reasons if reason]
        unknown = sum(kind == "unknown" for kind, *_ in notes)
        lines = [f"{already} of these {'is' if already == 1 else 'are'} already set."] if already else []
        if refused:
            lines += [f"Left out on this PC: {refused[0]}", *refused[1:4]] + ([f"And {len(refused) - 4} more."] if len(refused) > 4 else [])
        if unknown:
            lines.append(f"{unknown} {'was' if unknown == 1 else 'were'} skipped, because this version of Kiln or Windows does not have {'it' if unknown == 1 else 'them'}.")
        if pairs:
            self.look_over(title, pairs, why, lines, ticked)
        else:
            self.notice.say(f"{title}: everything in it is already set on this PC." if not refused and not unknown else "\n".join(lines), "OK", lambda: self.notice.say(""))

    def save_set(self):
        pairs = [(c.setting, c.before) for _, c in self.selected.values() if profiles.portable(c.setting)]
        left = len(self.selected) - len(pairs)
        if not pairs:
            return ask.tell(self, "Nothing to save", "A set can only hold ordinary Windows and app settings. The ones you ticked belong to this PC only.")
        if left and not ask.confirm(self, "Leave some out?", f"{plural(left, 'setting')} belong{'s' if left == 1 else ''} to this PC only, such as power, driver and system settings, and will not be in the file.", "Save the rest"):
            return
        path = ask.save_file(self, "Save as a set", "My Kiln set.json", "Kiln set (*.json)")
        if path:
            try:
                n = profiles.export_profile(Path(path), pairs)
                self.notice.say(f"Saved {plural(n, 'setting')}.", "OK", lambda: self.notice.say(""))
            except (OSError, ValueError) as exc:
                ask.tell(self, "The set was not saved", str(exc))

    def load_set(self):
        path = ask.open_file(self, "Open a set", "Kiln set (*.json)")
        if path:
            try:
                self.preview("Set from a file", profiles.import_profile(Path(path)))
            except (OSError, ValueError) as exc:
                ask.tell(self, "This is not a Kiln set", str(exc))


class Manual(ask.Sheet):
    """One risky change with its own warning. It applies this one setting and nothing else."""

    def __init__(self, page, e):
        super().__init__(e.title, page, 560)
        self.page, self.desk, self.entry = page, page.desk, e
        self.choice = e.choices[0]
        s = self.choice.setting
        self.action = "Turn it off" if s.mode in ("service", "feature", "mma", "hibernate") else "Apply this one change"
        col = self.column
        col.addWidget(label(e.what, 14))
        warning = Notice("warning")
        warning.say("\n".join(self.warnings(e, s)))
        col.addWidget(warning)
        facts = [f"Now: {e.now}" if e.now != "Not done" else "Now: on", e.evidence]
        if s.mode == "service":
            facts.insert(0, f"Service name: {s.where}")
        later = {"reboot": "It takes effect after a restart. Kiln never restarts your PC.", "sign out": "It takes effect after you sign out and back in."}
        if s.activation in later:
            facts.append(later[s.activation])
        self.told, self.facts = facts, label("", 13, tone="sub")
        self.approval()
        col.addWidget(self.facts)
        self.agree = QCheckBox("I have read this and want to go ahead")
        self.agree.toggled.connect(lambda on: self.go.setEnabled(on and not self.desk.writing))
        col.addWidget(self.agree)
        self.result = Notice()
        col.addWidget(self.result)
        self.foot.insertWidget(0, Button("Source", lambda: self.desk.open(e.source), "link"))
        self.close_button = Button("Leave it alone", self.reject)
        self.foot.addWidget(self.close_button)
        self.go = Button(self.action, self.apply, "danger")
        self.go.setEnabled(False)
        self.foot.addWidget(self.go)
        self.close_button.setDefault(True)
        self.busy = False

    def approval(self):
        self.asked = self.desk.consent() if self.entry.admin else ""
        last = words.approval(self.asked, f"“{self.action}”") + " " if self.entry.admin else ""
        self.facts.setText("\n".join([*self.told, last + "You can undo it here or in Results."]))

    @staticmethod
    def warnings(e, s):
        name = s.id.partition(":")[2]
        if name in model.XBOX:
            return [e.cost, "Leave it alone if you use Game Pass, Minecraft, cloud saves or Xbox accessories."]
        if s.mode == "mma":
            ram = machine.capabilities()["ram"] / 2**30
            size = "That is not much. Expect stutter or crashes when memory fills up." if ram <= 9 else (
                "That is enough for most games, but heavy ones plus a browser can still fill it." if ram <= 17 else "That is plenty, so there is also little to gain.")  # fmt: skip
            return [f"This PC has {ram:.0f} GB of memory. {size}", "Without compression, Windows moves memory to the much slower drive sooner."]
        return [e.cost]

    def apply(self):
        if self.busy or not self.agree.isChecked():  # The button says no as well. This is the one that counts.
            return
        if self.entry.admin and self.desk.consent() != self.asked:  # Never start on a promise that is no longer true.
            return self.review()
        self.busy = True
        for w in (self.go, self.agree, self.close_button):
            w.setEnabled(False)
        self.result.say("Working." if not self.asked else "Waiting for Windows. Approve the prompt to continue." if self.asked == "asks" else words.started(self.asked))
        self.fit()
        if not self.desk.apply_manual(self.choice, self.finished_with, asked=self.asked):
            self.finished_with([], "Kiln is still finishing another change. Try again in a moment.")

    def review(self):
        """Windows' approval changed after this window described it. Nothing was started, so the person decides again."""
        self.approval()
        self.agree.setEnabled(True)
        self.agree.setChecked(False)
        self.result.say("Windows now handles approval differently than a moment ago. Read the line above, then tick the box again.")
        self.fit()

    def finished_with(self, results, error):
        self.busy = False
        self.close_button.setEnabled(True)
        if self.desk.back(results, error):
            return self.review()
        self.close_button.say("Close")
        s, history = self.choice.setting, self.desk.history
        r = results[0] if results else None
        section = model.outcome(r.state, s.activation)[2] if r else "blocked"
        why = words.blocked(error or (r.message if r else ""))
        lost = next(iter(model.open_rows(history, (s.id,))), None)
        if section != "blocked":
            self.go.hide()
            self.agree.hide()
            done = "Turned off." if self.go.text() == "Turn it off" else "Saved."
            self.result.say(done + (" Restart the PC to finish." if section == "waiting" else ""), "Undo", lambda: self.undo(r.uid))
        elif lost:
            self.go.hide()
            self.agree.hide()
            self.result.say(f"This change is unconfirmed. Windows may have taken it. {why}".strip() + "\nUndo puts the old value back. You can also check it in Results, History.",
                            "Undo", lambda: self.undo(lost["uid"]))  # fmt: skip
        else:
            self.result.say(f"Nothing was changed. {why}".strip())
            self.agree.setEnabled(True)
            self.go.setEnabled(self.agree.isChecked())
        self.fit()

    def undo(self, uid):
        self.busy = True
        self.close_button.setEnabled(False)
        state = self.desk.consent() if self.entry.admin else ""
        self.result.say("Undoing." + (" " + words.started(state) if state else ""))

        def done(results, error):
            self.busy = False
            self.close_button.setEnabled(True)
            row = next((r for r in self.desk.history.rows if r["uid"] == uid), None)
            if row and row["state"] == "restored":
                self.result.say(f"Undone. The old value is back. {model.after_undo(row)}".strip())
            else:
                self.approval()
                self.result.say("It was not undone. " + words.refused(error or (results[0].message if results else "")), "Try again", lambda: self.undo(uid))
            self.fit()

        if not self.desk.undo(done, uid=uid, asked=state):
            done([], "Kiln is still finishing another change.")

    def reject(self):
        if not self.busy:
            super().reject()
