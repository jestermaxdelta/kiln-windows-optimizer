"""Apps & cleanup: startup apps, running apps, Store app removal and storage."""

import json
import os
import shutil
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import QComboBox, QLineEdit, QStackedWidget, QWidget

import catalog
import checkup
import debloat
import engine
import maintenance
import monitor
import removals
from ui import ask, model, words
from ui.flow import footer, plural
from ui.rows import Row, Rows
from ui.session import nice
from ui.widgets import Button, Notice, Poll, Tabs, Trace, box, inset, label

GIB = 2**30


def size(count):
    return f"{count / GIB:.1f} GB" if count >= GIB else f"{count / 2**20:,.0f} MB" if count >= 2**20 else f"{count / 1024:,.0f} KB"


class Software(QWidget):
    def __init__(self, desk):
        super().__init__()
        self.desk = desk
        outer = box(self)
        middle = box(horizontal=True)
        outer.addLayout(middle, 1)
        middle.addStretch(1)
        body = QWidget()
        body.setMaximumWidth(980)
        middle.addWidget(body, 1000)
        middle.addStretch(1)
        col = box(body, margin=(24, 14, 24, 0), gap=8)
        self.tabs = Tabs([("startup", "Startup"), ("running", "Running now"), ("store", "Store apps"), ("storage", "Storage")], name="Apps and cleanup")
        self.tabs.changed.connect(self.show_part)
        col.addWidget(self.tabs)
        self.notice = Notice()
        col.addWidget(self.notice)
        self.stack = QStackedWidget()
        col.addWidget(self.stack, 1)
        self.parts = {}
        for key, cls in (("startup", Startup), ("running", Running), ("store", Store), ("storage", Storage)):
            self.parts[key] = part = cls(self)
            self.stack.addWidget(part)
            outer.addWidget(part.bar)
        self.show_part("startup")

    def show_part(self, key):
        part = self.parts[key]
        self.notice.say("")
        self.stack.setCurrentWidget(part)
        for other in self.parts.values():
            other.bar.setVisible(other is part and other.bar_on)
        part.opened()

    def open_part(self, key):
        self.tabs.choose(key)

    def shut(self):
        self.parts["running"].shut()

    def say(self, text):
        self.notice.say(text, "OK" if text else "", lambda: self.notice.say(""))

    def permanent(self, work, done):
        """Run something that cannot be undone. The window stays open until it has finished."""
        desk = self.desk
        desk.removing = True

        def finish(text):
            desk.removing = False
            self.say(text)
            done()

        def failed(error):
            finish(f"Stopped: {error}")

        if not desk.jobs.run("permanent", work, finish, failed):
            desk.removing = False


class Part(QWidget):
    """One tab. `bar` is its own footer, shown only while something is selected."""

    def __init__(self, page):
        super().__init__()
        self.page, self.desk = page, page.desk
        self.col = box(self, gap=8)
        self.bar, self.foot = footer()
        self.bar_on = False
        self.bar.hide()

    def show_bar(self, on):
        self.bar_on = on
        self.bar.setVisible(on and self.page.stack.currentWidget() is self)

    def opened(self):
        pass


class Startup(Part):
    """Your own sign-in apps can be switched here. The rest is listed and opens in Windows."""

    def __init__(self, page):
        super().__init__(page)
        self.col.addWidget(inset(label("Apps that open by themselves when you sign in. Turning one off does not remove it, and you can undo it.", 14, tone="sub")))
        self.list = Rows("Startup apps")
        self.list.acted.connect(self.act)
        self.col.addWidget(self.list, 1)
        self.items, self.busy = [], ""
        self.desk.changed.connect(self.load)
        self.desk.scanned.connect(self.show_items)
        self.desk.planned.connect(self.show_items)

    def opened(self):
        self.load()

    def load(self):
        def work():
            out = []
            for name, digest in engine.startup().items():
                s = engine.startup_item(name, digest)
                try:
                    now = s.read()
                    on = s.describe(now) != "Disabled"
                    command = engine.registry(engine.RUN, name)
                    out.append((s, now, on, command[1] if command else ""))
                except (OSError, ValueError):
                    continue
            return sorted(out, key=lambda i: (not i[2], i[0].title.casefold()))

        def done(items):
            self.items, self.busy = items, ""
            self.show_items()

        self.desk.jobs.run("startup", work, done, lambda e: self.page.say(f"Kiln could not read your startup apps: {e}"))

    def show_items(self):
        rows = []
        known = {c.setting.id for c in (self.desk.plan.choices if self.desk.plan else ()) if c.setting.mode == "startup" and c.setting.impact > 0}
        for s, _, on, command in self.items:
            key = s.id
            extra = (("Game launcher. Updates and logins wait until you open it", "accent"),) if on and key in known else ()
            actions = (("wait", "Saving…", "off"),) if self.busy == key else (("off", "Turn off"),) if on else (("on", "Turn on"),)
            rows.append(Row(key, s.title, command, (("Opens at sign-in", "sub"), *extra) if on else (("Off", "sub"),), actions, lead="rocket", tone="accent" if on else "faint"))
        if rows:
            rows.insert(0, Row("head:mine", "Your account", header=True))
        facts = self.desk.report.facts if self.desk.report else {}
        others = [e for e in facts.get("startup") or () if e["source"] != "Your Run key"]
        others += [dict(name=t["name"], on=t["on"], source="Scheduled task") for t in (facts.get("tasks") or {}).get("signin", ())]
        if others:
            rows.append(Row("head:others", "Started another way", "Kiln lists these, Windows switches them.", actions=(("windows", "Open Startup apps"),), header=True))
            for n, e in enumerate(sorted(others, key=lambda e: (not e["on"], e["name"].casefold()))):
                rows.append(Row(f"other:{n}", e["name"], e["source"], (("Opens at sign-in", "sub") if e["on"] else ("Off", "sub"),), lead="lock-keyhole", locked=True))
        if not self.items:
            rows.append(Row("none", "No startup apps in your account", "Windows can still start apps for all users.", actions=(("windows", "Open Startup apps"),)))
        self.list.show_rows(rows)

    def act(self, key, action):
        if action == "windows":
            return self.desk.open("ms-settings:startupapps")
        s, now, _, command = next(i for i in self.items if i[0].id == key)
        if action == "on" and not ask.confirm(self, f"Let {s.title} start by itself?", f"It runs this command each time you sign in. Only turn it on if you know the app.\n\n{command}", "Turn on"):
            return
        choice = model.workflows.Choice(s, now, s.wanted(now))

        def done(results, error):
            good = results and results[0].state not in ("failed", "externally changed")
            self.busy = ""
            if good:
                state = "opens at sign-in again" if action == "on" else "no longer opens at sign-in"
                uid = results[0].uid
                self.page.notice.say(f"{s.title} {state}.", "Undo", lambda: self.undo(uid))
            elif lost := next(iter(model.open_rows(self.desk.history, (s.id,))), None):
                self.page.notice.say(f"Kiln could not confirm the change to {s.title}. Check it in Results, History.", "Undo", lambda: self.undo(lost["uid"]))
            else:
                self.page.say(f"{s.title} was not changed. {error or (results[0].message if results else '')}")
            self.load()

        if self.desk.apply([choice], None, done):
            self.busy = key
            self.show_items()

    def undo(self, uid):
        self.desk.undo(lambda results, error: self.page.say("Undone." if results and results[0].state == "restored" else "It was not undone. " + words.refused(error or (results[0].message if results else ""))), uid=uid)


class Running(Part):
    READINGS = (("CPU", 0, "accent"), ("Memory", 1, "accent"), ("Graphics card", 2, "accent"))

    def __init__(self, page):
        super().__init__(page)
        row = box(horizontal=True, margin=(14, 4, 14, 0), gap=22)
        self.meters = []
        for name, index, tone in self.READINGS:
            part = box(gap=2)
            text = label(name, 13, 600)
            trace = Trace(name, tone)
            part.addWidget(text)
            part.addWidget(trace)
            row.addLayout(part, 1)
            self.meters.append((name, index, text, trace))
        self.col.addLayout(row)
        self.prompt = Notice()
        self.col.addWidget(self.prompt)
        top = box(horizontal=True, margin=(0, 0, 14, 0), gap=8)
        top.addWidget(inset(label("Everything running, by app. Closing asks the app nicely, so it can still save your work.", 14, tone="sub")), 1)
        self.order = QComboBox()
        self.order.setAccessibleName("Sort by")
        self.order.addItems(["Most memory", "Most CPU"])
        self.order.currentIndexChanged.connect(lambda *_: self.show_apps())
        top.addWidget(self.order)
        top.addWidget(Button("Refresh", self.load))
        top.addWidget(Button("Task Manager", lambda: self.desk.open("Taskmgr.exe"), "link"))
        self.col.addLayout(top)
        self.list = Rows("Running apps")
        self.list.acted.connect(self.close_app)
        self.col.addWidget(self.list, 1)
        self.samples, self.monitor, self.data = deque(maxlen=60), None, None
        self.poll = Poll(self, 1000, self.sample)

    def opened(self):
        self.load()

    def sample(self):
        def work():
            if self.monitor is None:
                self.monitor = monitor.Monitor()
            return self.monitor.sample()

        self.desk.jobs.run("sample", work, self.show_sample, lambda e: None)

    def show_sample(self, values):
        self.samples.append(values)
        for name, index, text, trace in self.meters:
            now = values[index]
            text.setText(f"{name}  {now:.0f}%" if now is not None else f"{name}  not reported")
            trace.show_values([v[index] for v in self.samples])
        if len(self.samples) % 5 == 0:
            top = sorted(((mb, name, n) for name, (_, mb, n) in self.data[0].items()), reverse=True) if self.data else []
            found = [f for f in checkup.assess(self.samples, [], {}, top) if f.group in ("Running apps", "Graphics")]
            self.prompt.say(f"{found[0].title} over the last half minute. {found[0].detail}" if found else "")

    def load(self):
        if self.data is None:
            self.list.show_rows([Row("wait", "Measuring for a second…")])

        def done(data):
            self.data = data
            self.show_apps()

        self.desk.jobs.run("workloads", monitor.workloads, done, lambda e: self.page.say(f"Kiln could not list running apps: {e}"))

    def show_apps(self):
        if not self.data:
            return
        totals, windows = self.data
        by = 0 if self.order.currentIndex() else 1
        rows = []
        for name, (cpu, mb, count) in sorted(totals.items(), key=lambda t: -t[1][by])[:30]:
            mine = [w for w in windows if w[3] == name]
            text = f"{mb:,.0f} MB, {cpu:.1f}% CPU, {'1 process' if count == 1 else f'{count} processes'}"
            rows.append(Row(name, nice(name), text, actions=(("close", "Close a window" if len(mine) > 1 else "Close"),) if mine else ()))
        self.list.show_rows(rows)

    def close_app(self, name, _):
        windows = [w for w in self.data[1] if w[3] == name]
        if len(windows) > 1:
            sheet = ask.Sheet(f"Which {nice(name)} window?", self)
            picked = Rows("Open windows", fit=True)
            picked.show_rows([Row(str(n), w[4], actions=(("pick", "Close this one"),)) for n, w in enumerate(windows)])
            chosen = []
            picked.acted.connect(lambda key, _: (chosen.append(int(key)), sheet.accept()))
            sheet.column.addWidget(picked)
            sheet.foot.addWidget(Button("Cancel", sheet.reject))
            if not sheet.exec() or not chosen:
                return
            window = windows[chosen[0]]
        else:
            window = windows[0]
        if ask.confirm(self, f"Close {nice(name)}?", f"“{window[4]}”\n\nSave your work first. The app may ask you something, or keep running in the tray.", "Close it", danger=True):
            try:
                monitor.request_close(window)
                self.page.say(f"Kiln asked {nice(name)} to close.")
            except (OSError, ValueError) as exc:
                self.page.say(f"{nice(name)} was not closed. {exc}")
            self.load()

    def shut(self):
        self.poll.stop()
        if self.monitor:
            self.monitor.gpu.close()


class Store(Part):
    KINDS = (("Removable", "Can be removed"), ("All", "Everything"), ("Desktop", "Desktop programs"), ("Protected", "Locked"), ("Selected", "Ticked"))

    def __init__(self, page):
        super().__init__(page)
        self.col.addWidget(inset(label("Removes Store apps from your account. This is permanent: Undo cannot bring an app or its data back. Desktop programs are listed here, but Windows removes them.",
            14, tone="sub")))  # fmt: skip
        bar = box(horizontal=True, margin=(14, 0, 14, 0), gap=8)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Search installed apps")
        self.find.setAccessibleName("Search installed apps")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(lambda *_: self.fill())
        bar.addWidget(self.find, 1)
        self.kind = QComboBox()
        self.kind.setAccessibleName("Show")
        for key, text in self.KINDS:
            self.kind.addItem(text, key)
        self.order = QComboBox()
        self.order.setAccessibleName("Sort by")
        self.order.addItems(["A to Z", "Largest first"])
        for combo in (self.kind, self.order):
            combo.currentIndexChanged.connect(lambda *_: self.fill())
            bar.addWidget(combo)
        self.col.addLayout(bar)
        self.list = Rows("Installed apps")
        self.list.ticked.connect(self.tick)
        self.list.acted.connect(lambda key, action: getattr(self, action)())
        self.col.addWidget(self.list, 1)
        self.apps, self.chosen, self.error = None, {}, ""
        self.count = label("", 14, 600)
        self.foot.addWidget(self.count, 1)
        self.foot.addWidget(Button("Clear", self.clear, "link"))
        self.go = Button("Remove for good", self.remove, "danger")
        self.foot.addWidget(self.go)

    def opened(self):
        if self.apps is None:
            self.load()

    def load(self):
        def done(apps):
            self.apps, self.error = apps, ""
            live = {a["id"]: a for a in apps}
            self.chosen = {k: live[k] for k in self.chosen if k in live and removals.eligible(live[k])}
            self.fill()

        def failed(error):
            self.apps, self.error = [], str(error)
            self.fill()

        self.apps, self.error = None, ""
        self.desk.jobs.run("packages", debloat.inventory, done, failed)
        self.fill()

    def fill(self):
        self.count.setText(f"{plural(len(self.chosen), 'app')} to remove")
        self.go.setEnabled(not self.desk.removing)
        self.show_bar(bool(self.chosen))
        if self.apps is None:
            return self.list.show_rows([Row("wait", "Reading your installed apps…", "This takes a few seconds.")])
        if self.error:
            return self.list.show_rows([Row("error", "Kiln could not read your apps", self.error, actions=(("load", "Try again"),))])
        found = removals.visible(self.apps, self.find.text(), self.kind.currentData(), "", self.chosen)
        found.sort(key=lambda a: a["name"].casefold())
        if self.order.currentIndex():
            found.sort(key=lambda a: a.get("size_mb") or 0, reverse=True)
        rows = []
        for a in found:
            can = removals.eligible(a)
            meta = [a["category"]]
            if a.get("size_mb"):
                meta.append(f"{a['size_mb']:,.0f} MB")
            if can:
                meta.insert(0, ("Look before you remove", "heat") if a["tier"] == "review" else ("Optional", "accent"))
            text = a["reason"] + (f"\n{a['consequence']}" if can and a.get("consequence") else "")
            rows.append(Row(a["id"], a["name"], text, tuple(meta), check=a["id"] in self.chosen if can else None,
                            lead="" if can else "monitor" if a["kind"] == "desktop" else "lock-keyhole", tone="faint", locked=not can, data=a))  # fmt: skip
        if not rows:
            rows.append(Row("none", "Nothing matches", "Try another word, or show everything."))
        rows.append(Row("head:tools", "More", header=True))
        rows.append(Row("windows", "Desktop programs", "Windows removes these with their own uninstaller.", actions=(("installed", "Open Installed apps"),), lead="app-window"))
        rows.append(Row("list", "This list as a file", "Names, versions and sizes. No folders.", actions=(("export", "Save"),), lead="download"))
        rows.append(Row("receipts", "What Kiln removed before", "A small file per removal, kept on this PC.", actions=(("receipts", "Open folder"),), lead="history"))
        rows.append(Row("again", "Read the list again", actions=(("load", "Refresh"),), lead="refresh-cw"))
        self.list.show_rows(rows)

    def tick(self, key, on):
        app = next(a for a in self.apps if a["id"] == key)
        if on and removals.eligible(app):
            self.chosen[key] = app
        else:
            self.chosen.pop(key, None)
        self.fill()

    def clear(self):
        self.chosen.clear()
        self.fill()

    def remove(self):
        chosen = list(self.chosen.values())
        if not chosen or self.desk.removing:
            return
        text = "\n\n".join(f"{a['name']}\n{a.get('consequence') or a['reason']}" for a in chosen)
        if not ask.confirm(self, f"Remove {plural(len(chosen), 'app')} for good?",
                           "There is no undo. Data inside these apps can be lost, and some may not be in the Store any more. Kiln stops at the first problem.\n\n" + text,
                           "Remove for good", danger=True):  # fmt: skip
            return
        self.chosen.clear()
        folder = engine.HOME / "removals"
        self.page.permanent(lambda: self.report(removals.remove_batch(chosen, debloat.remove, folder)), self.load)
        self.list.show_rows([Row("wait", f"Removing {plural(len(chosen), 'app')}…", "Keep Kiln open.")])
        self.show_bar(False)

    @staticmethod
    def report(text):
        done, _, rest = text.partition(" removals verified.")
        good, _, total = done.partition(" of ")
        stopped = rest.partition("\n\nLocal receipt")[0].strip().split("\n")
        if good == total:
            return f"{plural(int(good), 'app')} removed. Kiln checked that {'it is' if good == '1' else 'they are'} gone."
        return f"{good} of {total} apps removed. {' '.join(stopped)}"

    def installed(self):
        self.desk.open("ms-settings:appsfeatures")

    def receipts(self):
        folder = engine.HOME / "removals"
        if folder.is_dir():
            os.startfile(str(folder))
        else:
            self.page.say("Kiln has not removed anything yet.")

    def export(self):
        path = ask.save_file(self, "Save the app list", "Kiln apps.json", "JSON (*.json)")
        if path:
            try:
                Path(path).write_text(json.dumps([removals.safe_copy(a) for a in self.apps], indent=2, ensure_ascii=False), encoding="utf8")
            except OSError as exc:
                ask.tell(self, "The list was not saved", str(exc))


class Storage(Part):
    def __init__(self, page):
        super().__init__(page)
        self.list = Rows("Storage")
        self.list.acted.connect(self.act)
        self.list.ticked.connect(self.tick)
        self.col.addWidget(self.list, 1)
        self.files, self.big, self.chosen, self.scanning = None, None, set(), False
        self.count = label("", 14, 600)
        self.foot.addWidget(self.count, 1)
        self.foot.addWidget(Button("Clear", self.clear, "link"))
        self.foot.addWidget(Button("Delete for good", self.delete, "danger"))

    def opened(self):
        self.load()

    def load(self):
        def done(value):
            self.disk, self.files = value
            self.chosen &= {str(p) for p, _ in self.files}
            self.fill()

        self.desk.jobs.run("files", lambda: (shutil.disk_usage(engine.SYSTEM.anchor), maintenance.old_files()), done, lambda e: self.page.say(str(e)))
        if self.files is None:
            self.list.show_rows([Row("wait", "Looking at your drive…")])

    def fill(self):
        disk, files = self.disk, self.files
        rows = [Row("disk", f"{size(disk.free)} free of {size(disk.total)}", "On the drive that Windows is on.", lead="hard-drive",
                    tone="danger" if disk.free < 15 * GIB else "accent", actions=(("windows", "Open Storage settings"),))]  # fmt: skip
        rows.append(Row("head:temp", "Old temporary files", "Leftover .tmp files in your own Temp folder that nobody touched for a week. Deleting is permanent and skips the Recycle Bin.",
                        actions=(("all", "Tick all"),) if files else (), header=True))  # fmt: skip
        for path, (_, stamp, count) in files:
            rows.append(Row(str(path), path.name, f"{size(count)}, last changed {datetime.fromtimestamp(stamp / 1e9):%d %b %Y}", check=str(path) in self.chosen))
        if not files:
            rows.append(Row("clean", "None found", "Nothing to clean up here.", lead="circle-check"))
        rows.append(Row("head:big", "Large files", "Looks through one folder you choose and lists the 20 biggest files. Kiln does not delete these.",
                        actions=(("scan", "Looking…", "off") if self.scanning else ("scan", "Choose a folder"),), header=True))  # fmt: skip
        for count, path in self.big or ():
            rows.append(Row("big:" + str(path), Path(path).name, str(Path(path).parent), (size(count),), (("show", "Show in folder"),)))
        if self.big == []:
            rows.append(Row("nobig", "No files Kiln could read in that folder"))
        rows.append(Row("head:guides", "Do it yourself", "Kiln opens the right Windows page. You make the change.", header=True))
        for n, (title, text, target) in enumerate(catalog.GUIDES["Storage"]):
            rows.append(Row(f"guide:{n}", words.plain(title), words.plain(text), actions=(("open", "Open"),), data=target))
        self.list.show_rows(rows)
        total = sum(mark[2] for path, mark in files if str(path) in self.chosen)
        self.count.setText(f"{plural(len(self.chosen), 'file')}, {size(total)}")
        self.show_bar(bool(self.chosen))

    def tick(self, key, on):
        (self.chosen.add if on else self.chosen.discard)(key)
        self.fill()

    def clear(self):
        self.chosen.clear()
        self.fill()

    def act(self, key, action):
        if action == "all":
            self.chosen = {str(p) for p, _ in self.files}
            self.fill()
        elif action == "windows":
            self.desk.open("ms-settings:storagesense")
        elif action == "open":
            self.desk.open(self.list.row(key).data)
        elif action == "show":
            self.desk.reveal(key.removeprefix("big:"))
        elif action == "scan":
            self.scan()

    def scan(self):
        folder = ask.open_folder(self, "Look for large files in")
        if not folder:
            return

        def done(found):
            self.big, self.scanning = found, False
            self.fill()

        def failed(error):
            self.scanning = False
            self.page.say(f"Kiln could not look through that folder: {error}")
            self.fill()

        if self.desk.jobs.run("large", lambda: maintenance.large_files(folder, self.desk.cancel), done, failed):
            self.scanning = True
            self.fill()

    def delete(self):
        chosen = [f for f in self.files if str(f[0]) in self.chosen]
        if not chosen or self.desk.removing:
            return
        names = "\n".join(p.name for p, _ in chosen[:40]) + (f"\nand {len(chosen) - 40} more" if len(chosen) > 40 else "")
        if ask.confirm(self, f"Delete {plural(len(chosen), 'file')} for good?", "These skip the Recycle Bin, so there is no undo. Close your other apps first.\n\n" + names, "Delete for good", danger=True):
            self.chosen.clear()
            self.page.permanent(lambda: maintenance.delete_files(chosen), self.load)

