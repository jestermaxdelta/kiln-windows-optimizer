"""Kiln • a local Windows tuning workbench."""

import csv
import json
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import psutil
from PySide6.QtCore import QLockFile, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QWidget,
)

import checkup
import comparison
import debloat
import experiments
import inventory_ui
import lab_ui
import netlab
import power_tuning
import profiles
import vendor
from catalog import GROUPS, GUIDES, catalog
from engine import HOME, RUN, SYSTEM, Journal, atomic, control_key, gpu_item, plans, registry, resolve
from maintenance import (
    TEMP,
    delete_files,
    large_files,
    old_files,
)
from monitor import GB, Monitor, hardware, processes, request_close, workloads
from upgrade import prepare_home
from visual import (
    ASSETS,
    INK,
    JADE,
    MINT,
    ORANGE,
    STYLE,
    SUB,
    TEXT,
    VIOLET,
    Silicon,
    Trace,
    box,
    button,
    glyph,
    icon,
    label,
    panel,
    rule,
    section,
)

UNIT = comparison.UNIT
SAVED = HOME / "samples.json"


def compact(text, limit):
    return text if len(text) <= limit else text[: limit - 1] + "…"


def notify(title, message, danger=False, action=None):
    dialog = QDialog(QApplication.activeWindow())
    dialog.setWindowTitle("Kiln")
    dialog.setFixedWidth(510)
    layout = box(dialog, margin=25, gap=16)
    layout.addWidget(glyph("circle-alert" if danger else "info", "#ac4627" if danger else JADE, 25))
    heading = label(title, 21, INK, 650, True)
    layout.addWidget(heading)
    # Explicit wrapping keeps long registry values and file paths inside the dialog.
    info = QPlainTextEdit()
    info.setReadOnly(True)
    info.setStyleSheet("background:transparent;border:0;")
    info.setPlainText(message)
    info.setFixedHeight(
        min(350, max(90, sum(1 + len(line) // 52 for line in message.splitlines()) * 22 + 18))
    )
    layout.addWidget(info)
    buttons = box(horizontal=True, gap=10)
    buttons.addStretch()
    if action:
        cancel = button("Cancel", dialog.reject)
        buttons.addWidget(cancel)
        cancel.setDefault(True)
        accept = button(action, dialog.accept, "danger" if danger else "primary")
        accept.setAutoDefault(False)
        buttons.addWidget(accept)
    else:
        buttons.addWidget(button("Close", dialog.accept, "primary"))
    layout.addLayout(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted


class Workbench(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("main")
        self.setWindowTitle("Kiln — AIO Windows Optimizer")
        self.setMinimumSize(950, 640)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(screen.width() - 46, 1220), min(screen.height() - 70, 840))
        self.pool = ThreadPoolExecutor(3)
        self.monitor = Monitor()
        self.samples = deque(maxlen=60)
        self.hw = {}
        self.nav = {}
        self.jobs = {}
        self.results = {}
        self.errors = {}
        self.busy = False
        self.active = ""
        self.journal = Journal()
        self.capture = None
        self.sample_error = False
        self.history_batch = None
        self.frame_text = ""
        try:
            self.recordings = experiments.load_runs(SAVED)
        except FileNotFoundError:
            self.recordings = {}
        except (OSError, ValueError, OverflowError, RecursionError):
            self.recordings = {}
            self.sample_error = True
        self.workload = self.recordings.get("A", {}).get("label", "")
        self.schemes = {}
        self.items = catalog({})
        self.sample_number = 0
        self.pending = {}
        self.selected_apps = {}
        self.power_items = []
        self.processor_tab = "Power plans"
        self.network_tab = "DNS test"
        self.graphics_tab = "Driver controls"
        self.filters = {}
        self.process_data = []
        self.sort_cpu = False
        self.build()
        self.tick()
        self.goto("Overview")
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.finish_jobs)
        self.poll.start(150)

    def build(self):
        root = box(self, True)
        rail, side = panel("rail", margin=(14, 14, 14, 10))
        rail.setFixedWidth(211)
        root.addWidget(rail)
        logo = box(horizontal=True, margin=(7, 0, 0, 8), gap=8)
        mark = label("")
        mark.setPixmap(QIcon(str(ASSETS / "mark.ico")).pixmap(37, 37))
        mark.setFixedSize(37, 37)
        logo.addWidget(mark)
        logo.addWidget(label("Kiln", 23, "#f6fffa", 680), 1)
        side.addLayout(logo)
        nav_scroll = self.nav_scroll = QScrollArea()
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        nav_scroll.setStyleSheet(
            "QScrollBar:vertical{width:4px;} QScrollBar::handle:vertical{background:#41645c;}"
        )
        nav_root = QWidget()
        menu = box(nav_root, gap=1)
        nav_scroll.setWidget(nav_root)
        side.addWidget(nav_scroll, 1)
        for name, (symbol, _) in GROUPS.items():
            if name == "Search":
                continue
            headings = {"Processor & RAM": "Optimise", "Storage": "Maintain", "Compare": "Tools"}
            if name in headings:
                group = label(headings[name], 12, "#89aaa4", 600)
                group.setContentsMargins(13, 10, 0, 5)
                menu.addWidget(group)
            b = button("   " + name.replace("&", "&&"), lambda n=name: self.goto(n), "nav")
            b.setCheckable(True)
            b.setMinimumHeight(31)
            b.setMaximumHeight(42)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            b.setIconSize(QSize(18, 18))
            self.nav[name] = b
            menu.addWidget(b, 1)
        menu.addStretch(1)
        self.status = button("   No telemetry", self.about, "nav")
        self.status.setIcon(icon("lock-keyhole", MINT))
        self.status.setMinimumHeight(32)
        side.addWidget(self.status)

        right = box(margin=(28, 22, 20, 14), gap=14)
        root.addLayout(right, 1)
        header = box(horizontal=True, gap=10, margin=(0, 0, 10, 0))
        names = box(gap=2)
        self.heading = label("", 30, INK, 680)
        self.subtitle = label("", 14, SUB, 400, True)
        names.addWidget(self.heading)
        names.addWidget(self.subtitle)
        header.addLayout(names, 1)
        self.find = QLineEdit()
        self.find.setFixedSize(220, 39)
        self.find.setPlaceholderText("Search tweaks     Ctrl K")
        self.find.setClearButtonEnabled(True)
        self.find.addAction(icon("search", SUB), QLineEdit.ActionPosition.LeadingPosition)
        self.assess_button = button("Check this PC", self.check_pc, "primary", "scan-line")
        header.addWidget(self.assess_button)
        header.addWidget(self.find)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(
            lambda: self.goto("Search" if self.find.text() else "Overview")
        )
        self.find.textEdited.connect(lambda: self.search_timer.start(220))
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.focus_search)
        QShortcut(QKeySequence("Escape"), self, activated=lambda: self.goto("Overview"))
        reload = button("", self.refresh, "", "refresh-cw")
        reload.setFixedSize(39, 39)
        reload.setToolTip("Rescan hardware and settings")
        header.addWidget(reload)
        right.addLayout(header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right.addWidget(self.scroll, 1)
        self.tray, t = panel("tray", True, (16, 9, 12, 9), 10)
        self.count = label("", 14, INK, 600)
        t.addWidget(glyph("layers"))
        t.addWidget(self.count, 1)
        t.addWidget(button("Edit", self.edit_selection, "link"))
        t.addWidget(button("Save profile", self.save_profile, "link"))
        t.addWidget(button("Clear", self.clear, "link"))
        t.addWidget(button("Review changes", self.review, "primary"))
        right.addWidget(self.tray)
        self.tray.hide()

    def focus_search(self):
        self.find.setFocus()
        self.find.selectAll()

    def about(self):
        notify(
            "Kiln  2.3.1  •  AIO Windows Optimizer",
            "Windows 10 & 11  •  64-bit\n\nNo analytics, accounts or background service. History and comparison samples stay in\n"
            + str(HOME)
            + "\n\nReview every change. Applied means the saved value was verified. Windows policy, app updates and drivers can override it. Guides and external Windows tools are outside History.\n\nBuilt with Qt for Python and Lucide icons. See the bundled notices for licences.",
        )

    def job(self, key, work):
        if key not in self.jobs:
            self.errors.pop(key, None)
            self.jobs[key] = self.pool.submit(work)

    def refresh(self):
        self.job("hardware", hardware)
        self.job("plans", plans)
        self.job("processes", processes)
        if self.active == "Network":
            self.job("adapter", netlab.adapter)
        if self.active == "Graphics":
            self.job("drivers", vendor.probe)
        if self.active == "Running apps":
            self.job("workloads", workloads)
        if self.active == "Debloat" and not self.busy:
            self.selected_apps.clear()
            self.job("packages", debloat.inventory)
        self.power_items = []
        self.job("power", power_tuning.discover)
        if self.active == "Storage":
            self.job("files", old_files)
        self.items = catalog(self.schemes) + self.power_items
        self.render(True)

    def finish_jobs(self):
        redraw = False
        for key, job in list(self.jobs.items()):
            if not job.done():
                continue
            self.jobs.pop(key)
            try:
                value = job.result()
                self.results[key] = value
                if key == "hardware":
                    self.hw = value
                elif key == "plans":
                    self.schemes = value
                    self.items = catalog(self.schemes) + self.power_items
                elif key == "power":
                    self.power_items = value
                    self.items = catalog(self.schemes) + value
                elif key == "processes":
                    self.process_data = value
                    if self.active == "Overview":
                        self.update_apps()
                    continue
                elif key == "action":
                    self.busy = False
                    self.results.pop("packages", None)
                    self.results.pop("files", None)
                    self.refresh()
                    notify(
                        "Removal incomplete" if "Stopped at " in value else "Maintenance complete",
                        value,
                        "Stopped at " in value,
                    )
            except Exception as exc:
                self.errors[key] = str(exc)
                if key == "action":
                    self.busy = False
                    self.refresh()
                    notify("Could not finish", str(exc), True)
            if key in ("packages", "action") or self.active != "Debloat":
                redraw = True
        if redraw:
            self.render(True)

    def tick(self):
        values = self.monitor.sample()
        self.samples.append(values)
        self.sample_number += 1
        if self.capture:
            key, rows = self.capture
            rows.append(values)
            if len(rows) >= 30:
                self.recordings[key] = experiments.finish(self.capture_info, rows, self.journal.rows)
                self.capture = None
                self.save_runs()
                if self.active == "Compare":
                    self.render()
        if self.capture:
            self.status.setText(f"   Run {self.capture[0]}   {len(self.capture[1])} / 30")
        else:
            self.status.setText("   No telemetry")
        if self.active == "Overview":
            if self.sample_number % 5 == 0:
                self.job("processes", processes)
            self.update_traces()
        if self.active == "Compare" and self.capture:
            self.progress.setText(
                f"Recording {self.capture[0]}    ·    {len(self.capture[1])} of 30 samples"
            )
        if self.active == "Network":
            self.network_label.setText(f"↓  {values[4]:.2f} Mbps      ↑  {values[5]:.2f} Mbps")

    def goto(self, name, batch=None):
        self.history_batch = batch if name == "History" else None
        self.search_timer.stop()
        self.active = name
        if name == "Search":
            self.filters.pop("Search", None)
        if name != "Search":
            self.find.clear()
        for n, b in self.nav.items():
            b.setChecked(n == name)
            b.setIcon(icon(GROUPS[n][0], MINT if n == name else "#a4c4bc"))
        if name in self.nav:
            self.nav_scroll.ensureWidgetVisible(self.nav[name], 0, 4)
        if name == "Network":
            self.job("adapter", netlab.adapter)
        if name == "Graphics" and "drivers" not in self.results:
            self.job("drivers", vendor.probe)
        if name == "Running apps":
            self.job("workloads", workloads)
        if name == "Debloat" and "packages" not in self.results and not self.busy:
            self.job("packages", debloat.inventory)
        if name == "Storage":
            self.job("files", old_files)
        if name == "Startup":
            self.items = catalog(self.schemes) + self.power_items
        self.render()

    def render(self, keep=False):
        name = self.active
        self.assess_button.setVisible(name == "Overview")
        self.heading.setText(name)
        self.subtitle.setText(GROUPS[name][1])
        prev = self.scroll.verticalScrollBar().value()
        container = QWidget()
        self.body = box(container, margin=(0, 3, 9, 6), gap=16)
        if name == "Overview":
            self.overview()
        elif name == "Running apps":
            self.running()
        elif name == "Profiles":
            self.profiles()
        elif name == "History":
            self.history()
        elif name == "Compare":
            self.compare()
        else:
            self.library(name)
        self.body.addStretch(1)
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        self.scroll.setWidget(container)
        self.scroll.verticalScrollBar().setValue(prev if keep else 0)

    def check_pc(self):
        findings = checkup.assess(self.samples, self.items, self.hw, self.process_data)
        dlg = QDialog(self)
        dlg.setWindowTitle("Kiln")
        dlg.resize(650, 540)
        v = box(dlg, margin=22, gap=13)
        v.addWidget(label("Review this PC", 22, INK, 650))
        measured = min(30, len(self.samples))
        info = (
            f"Resource averages use the last {measured} readings."
            if measured >= 10
            else "Collecting usage data. Check again after ten seconds."
        )
        if any(k in self.jobs for k in ("hardware", "plans", "power")):
            info += " Hardware detection is still running."
        v.addWidget(
            label(
                info + " These are prompts for investigation. Opening a section makes no changes.",
                14,
                SUB,
                400,
                True,
            )
        )
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        w, c = panel()
        scroll.setWidget(w)
        v.addWidget(scroll, 1)

        def jump(group):
            dlg.accept()
            if group == "Processor & RAM":
                self.processor_tab = "Active plan settings"
            self.filters.pop(group, None)
            if group == "Graphics":
                self.graphics_tab = "Windows & games"
            self.goto(group)

        for idx, f in enumerate(findings):
            self.entry(
                c,
                f.title,
                f.detail,
                GROUPS[f.group][0],
                button("Open", lambda g=f.group: jump(g), "", "arrow-right"),
                first=idx == 0,
            )
        if not findings:
            c.addWidget(
                label(
                    "No review prompts at this sample. Run this check again during the workload you want to improve.",
                    15,
                    INK,
                    500,
                    True,
                )
            )
        c.addStretch()

        workload = QLineEdit(self.workload)
        workload.setMaxLength(80)
        workload.setPlaceholderText("Optional workload label for your baseline")
        v.addWidget(workload)

        def baseline():
            self.workload = workload.text()
            dlg.accept()
            self.goto("Compare")
            self.record("A")

        start = button("Record baseline", baseline, "primary", "circle-play")
        start.setEnabled(not self.capture)
        v.addWidget(start)
        v.addWidget(button("Close", dlg.reject))
        dlg.exec()

    def overview(self):
        pending = sum(isinstance(row, dict) and row.get("state") == "pending" for row in self.journal.rows)
        if pending:
            self.card(
                f"Unverified changes · {pending}",
                "An edit was interrupted or could not be verified. Review it before applying more changes.",
                "history",
                button("Open History", lambda: self.goto("History"), "link", "history"),
            )
        self.card(
            "Optimize this PC",
            "Review all built-in profiles together. Choose what to apply and restore the batch in History.",
            "zap",
            button("Run all optimizations", self.run_optimizations, "primary", "zap"),
        )
        top = box(horizontal=True, gap=16)
        self.body.addLayout(top)
        w, col = panel(margin=(22, 17, 22, 15), gap=12)
        top.addWidget(w, 6)
        section(col, "Resource monitor", label("●  Live", 13, JADE, 600))
        self.traces = []
        for i, (title, sym, tint, bg) in enumerate(
            [
                ("CPU", "cpu", JADE, "#ddf7ed"),
                ("RAM", "memory-stick", VIOLET, "#f0eaff"),
                ("GPU", "gpu", ORANGE, "#fef0df"),
            ]
        ):
            rule(col)
            h = box(horizontal=True, gap=12)
            h.addWidget(glyph(sym, tint, 20, bg))
            v = box()
            v.addWidget(label(title, 13, SUB, 550))
            number = label("", 24, INK, 630)
            number.setFixedWidth(77)
            v.addWidget(number)
            h.addLayout(v)
            chart = Trace(self.samples, i, tint)
            h.addWidget(chart, 1)
            self.traces.append((number, chart))
            col.addLayout(h, 1)
        rule(col)
        foot = box(horizontal=True)
        self.free = label("", 13, SUB, 500, True)
        foot.addWidget(self.free, 1)
        foot.addWidget(
            button("Compare runs", lambda: self.goto("Compare"), "link", "chart-no-axes-combined")
        )
        col.addLayout(foot)
        self.update_traces()

        w, c = panel("green", margin=(21, 17, 21, 19), gap=6)
        top.addWidget(w, 4)
        h = box(horizontal=True)
        h.addWidget(label("This PC", 18, "#fcfffe", 650), 1)
        h.addWidget(glyph("monitor", MINT))
        c.addLayout(h)
        c.addWidget(Silicon())
        c.addStretch()
        hw = self.hw
        osname = hw.get("os", "Reading hardware…").replace("Microsoft ", "")
        c.addWidget(label(osname, 17, "#ffffff", 600, True))
        cpu = re.sub(r"\s+\d+-Core Processor$", "", hw.get("cpu", self.errors.get("hardware", "")))
        for sym, txt in [
            ("cpu", cpu),
            ("gpu", hw.get("gpu", "")),
            (
                "memory-stick",
                f"{psutil.virtual_memory().total / GB:.1f} GiB usable   ·   {hw.get('modules', '–')} modules",
            ),
        ]:
            line = box(horizontal=True, gap=8)
            line.addWidget(glyph(sym, MINT, 15))
            detail = label(txt, 13, "#deefe9", 450, True)
            detail.setToolTip(txt)
            line.addWidget(detail, 1)
            c.addLayout(line)
        c.addWidget(
            label(
                f"Build {hw.get('build', '?')}    ·    {hw.get('threads', '?')} logical processors",
                12,
                "#a9d5c9",
                450,
                True,
            )
        )
        bottom = box(horizontal=True, gap=16)
        self.body.addLayout(bottom)
        w, c = panel(gap=14)
        bottom.addWidget(w, 6)
        section(
            c,
            "Memory by app",
            button("Running apps", lambda: self.goto("Running apps"), "link", "arrow-up-right"),
        )
        self.apps = []
        for i in range(5):
            h = box(horizontal=True, gap=10)
            name = label("Reading…" if i == 0 else "", 14, INK, 550)
            name.setMinimumWidth(1)
            name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            size = label("", 13, SUB, 550)
            size.setFixedWidth(80)
            size.setAlignment(Qt.AlignmentFlag.AlignRight)
            bar = QFrame()
            bar.setFixedHeight(6)
            bar.setStyleSheet("background:#37ac8b;border-radius:3px;")
            rail = QFrame()
            rail.setFixedSize(76, 6)
            rail.setStyleSheet("background:#e5efeb;border-radius:3px;")
            bar.setParent(rail)
            h.addWidget(name, 1)
            h.addWidget(rail)
            h.addWidget(size)
            c.addLayout(h)
            self.apps.append((name, size, bar))
        rule(c)
        c.addWidget(
            label("Working sets include shared pages. Updated every 5 seconds.", 12, SUB, 400, True)
        )
        self.update_apps()
        w, c = panel(gap=10)
        bottom.addWidget(w, 4)
        section(c, "Quick access")
        for idx, (target, title, subtitle) in enumerate(
            [
                (
                    "Startup",
                    "Startup apps",
                    f"{sum(i.mode == 'startup' for i in self.items)} user launch entries",
                ),
                ("Apps", "App settings", "Discord, Spotify and browsers"),
                ("Storage", "Free up space", f"{self.samples[-1][3]:.1f} GiB free on {SYSTEM.drive}"),
                ("Debloat", "Software inventory", "Review Store and desktop apps"),
            ]
        ):
            if idx:
                rule(c)
            h = box(horizontal=True, gap=10)
            h.addWidget(glyph(GROUPS[target][0], JADE, 18, "#edf7f3"))
            v = box()
            b = button(title, lambda t=target: self.goto(t), "link")
            b.setStyleSheet("text-align:left;padding:0;color:#193d36;")
            v.addWidget(b)
            v.addWidget(label(subtitle, 12, SUB, 400, True))
            h.addLayout(v, 1)
            h.addWidget(button("", lambda t=target: self.goto(t), "link", "chevron-right"))
            c.addLayout(h, 1)

    def update_apps(self):
        for (name, size, bar), (mb, proc, n) in zip(self.apps, self.process_data):
            name.setText(compact(proc.removesuffix(".exe"), 26) + (f"  ({n})" if n > 1 else ""))
            name.setToolTip(proc)
            size.setText(f"{mb:,.0f} MiB" if mb < 1024 else f"{mb / 1024:.2f} GiB")
            bar.setFixedWidth(max(2, int(mb / self.process_data[0][0] * 76)))

    def update_traces(self):
        for i, (number, chart) in enumerate(self.traces):
            x = self.samples[-1][i]
            number.setText("—" if x is None else f"{x:.0f}%")
            chart.update()
        self.free.setText(f"{self.samples[-1][6]:.1f} GiB RAM available")

    def card(self, title, description, symbol="info", action=None):
        w, c = panel(horizontal=True, margin=18, gap=14)
        c.addWidget(glyph(symbol, JADE, 21, "#e4f7ef"))
        v = box(gap=4)
        title_label = label(title, 16, INK, 630, True)
        v.addWidget(title_label)
        v.addWidget(label(description, 13, SUB, 400, True))
        c.addLayout(v, 1)
        if action:
            c.addWidget(action)
        self.body.addWidget(w)
        return title_label

    def entry(self, layout, title, body, sym, button_widget=None, caption="", first=False):
        if not first:
            rule(layout)
        row = box(horizontal=True, margin=(0, 6, 0, 6), gap=14)
        row.addWidget(glyph(sym, JADE, 20, "#e8f5ef"))
        detail = box(gap=4)
        detail.addWidget(label(title, 15, INK, 620, True))
        detail.addWidget(label(body, 13, SUB, 400, True))
        if caption:
            detail.addWidget(label(caption, 12, JADE, 550, True))
        row.addLayout(detail, 1)
        if button_widget:
            row.addWidget(button_widget)
        layout.addLayout(row)

    def network_busy(self):
        return self.busy or any(k in self.jobs for k in ("benchmark", "idle", "loaded"))

    def start_path(self, mode, info):
        if self.network_busy():
            return
        if not notify(
            "Measure latency under load?" if mode == "loaded" else "Measure idle latency?",
            (
                "Keep a normal large transfer running during this test. "
                if mode == "loaded"
                else "Pause large transfers first. "
            )
            + "Kiln sends 20 small ICMP echoes each to your gateway and Cloudflare (1.1.1.1). No downloads are started. Skip this on a VPN or restricted network.",
            action="Measure",
        ):
            return
        self.results.pop(mode, None)
        if mode == "idle":
            self.results.pop("loaded", None)
            self.errors.pop("loaded", None)
        self.job(mode, lambda: netlab.path_test(info))
        self.render()

    def start_dns(self):
        if self.network_busy():
            return
        if not notify(
            "Test public resolvers?",
            "Send direct, unencrypted A-record requests for the following public names to your configured IPv4 DNS and both addresses of Cloudflare, Google and Quad9. The providers can see your public IP and queries. No browsing history is used.\n\n"
            + ", ".join(netlab.NAMES)
            + "\n\nSkip this test on a VPN, work or school connection, or where public DNS is restricted. Your settings will stay unchanged.",
            action="Run test",
        ):
            return
        self.results.pop("benchmark", None)
        self.job("benchmark", netlab.run_test)
        self.render()

    def direct_change(self, setting, before, restore=None):
        if self.busy:
            notify("Another operation is running", "Wait for maintenance to finish first.")
            return
        if setting.mode in ("dns", "stack") and self.network_busy():
            notify("Network test in progress", "Finish the test before changing the network.")
            return
        desired = restore["before"] if restore else setting.wanted(before)
        title = "Restore this change?" if restore else "Apply this change?"
        text = self.summary(setting, before, desired)
        if setting.mode == "dns" and desired and not restore:
            text += "\n\nConfirm the adapter and both addresses. If neither public address answers after a switch, Kiln requests approval again to restore the previous list."
        if not notify(title, text, True, "Restore" if restore else "Apply now"):
            return

        class Progress(QDialog):
            def reject(self):
                pass

        dlg = Progress(self)
        dlg.setWindowTitle("Kiln")
        dlg.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        dlg.setFixedWidth(450)
        layout = box(dlg, margin=24, gap=12)
        layout.addWidget(label("Checking and saving…", 20, INK, 650))
        layout.addWidget(
            label(
                "Please wait for the driver."
                if setting.mode == "driver"
                else "Approve the Windows prompt if it appears. Verification can take several seconds.",
                14,
                SUB,
                400,
                True,
            )
        )
        self.busy = True
        job = (
            self.pool.submit(self.journal.undo, setting, restore)
            if restore
            else self.pool.submit(self.journal.apply, setting, before)
        )
        poll = QTimer(dlg)
        poll.timeout.connect(lambda: dlg.accept() if job.done() else None)
        poll.start(100)
        dlg.exec()
        poll.stop()
        self.busy = False
        try:
            job.result()
        except Exception as exc:
            notify(
                "Could not verify the change",
                str(exc) + "\n\nRefresh and check History for a pending entry.",
                True,
            )
        else:
            notify(
                "Verified",
                setting.title
                + " was read back successfully. Check the result under your usual workload.",
            )
        if setting.mode == "driver":
            self.results.pop("drivers", None)
        else:
            self.results.pop("benchmark", None)
        self.refresh()

    def library(self, name):
        query = self.find.text().casefold().strip()
        shortcuts = name == "Search" and query and lab_ui.search(self, query)
        if name == "Processor & RAM":
            h = self.hw
            vm = psutil.virtual_memory()
            self.card(
                f"{vm.available / GB:.1f} GiB available now",
                "Review heavy apps before changing power or memory settings. The system reuses cached pages automatically.",
                "activity",
                button("Running apps", lambda: self.goto("Running apps"), "", "arrow-right"),
            )
            self.card(
                h.get("cpu", "Processor information"),
                f"{h.get('cores', '–')} cores   ·   {h.get('threads', '–')} logical processors   ·   {len(self.schemes)} installed plans\n"
                + self.errors.get(
                    "plans",
                    self.errors.get(
                        "hardware", "Select one plan at a time. Custom plans may have duplicate names."
                    ),
                ),
                "cpu",
            )
            self.card(
                f"{psutil.virtual_memory().total / GB:.1f} GiB usable memory",
                f"{h.get('modules', '–')} modules   ·   Configured speed reported by firmware   {h.get('speeds', '–')}\nAutomatic page file management   "
                + {True: "On", False: "Off"}.get(h.get("page"), "Unknown"),
                "memory-stick",
            )
        if name == "Graphics":
            if lab_ui.graphics(self):
                return
            self.card(
                self.hw.get("gpu", "Graphics adapter"),
                "Driver   "
                + self.hw.get("driver", "–")
                + "\nChoose an executable to request a GPU. Other graphics flags are preserved.",
                "gpu",
                button("Choose app", self.pick_gpu, "primary", "plus"),
            )
        if name == "Apps":
            self.card(
                "Hardware acceleration",
                "Quit the app before applying. These experimental file edits depend on the client version. If a file is unavailable, use Discord → Advanced or Spotify → Compatibility.",
                "app-window",
            )
        if name == "Privacy":
            self.card(
                "Personal choices",
                "Privacy settings are not speed boosts. Check required app permissions first. Organisation policy can take precedence.",
                "shield-check",
            )
        if name == "Network" and lab_ui.network(self):
            return
        if name == "Storage":
            self.storage()
        if name == "Debloat":
            self.debloat()
            return
        guides = [
            (g, t, b, d)
            for g, rows in GUIDES.items()
            for t, b, d in rows
            if (name == g or name == "Search" and query in (g + " " + t + " " + b).casefold())
        ]
        matches = [
            s
            for s in self.items
            if name == s.group
            or name == "Search"
            and query in (" ".join((s.group, s.title, s.why, s.effect, s.id))).casefold()
        ]
        if name == "Processor & RAM":
            tabs = box(horizontal=True, gap=8)
            self.body.addLayout(tabs)
            for tab, mode in [
                ("Power plans", "plan"),
                ("Active plan settings", "power"),
                ("Guided steps", None),
            ]:
                tabs.addWidget(
                    button(
                        tab,
                        lambda key=tab: self.switch_power(key),
                        "primary" if tab == self.processor_tab else "",
                    )
                )
                if self.processor_tab == tab:
                    matches = [s for s in matches if s.mode == mode]
                    if mode:
                        guides = []
                    if mode == "power" and not matches:
                        self.card(
                            "Active plan",
                            self.errors.get(
                                "power",
                                "Reading controls…"
                                if "power" in self.jobs
                                else "No supported settings found.",
                            ),
                        )
            tabs.addStretch()
        if name == "Startup":
            self.guide_list(guides)
            guides = []
            if not matches:
                self.card(
                    "No current-user Run entries",
                    "Check Windows Startup apps for other launch sources.",
                    "rocket",
                )
        if matches:
            w, c = panel(gap=10)
            self.body.addWidget(w)
            section(
                c,
                {
                    "Startup": "Sign-in entries",
                    "Processor & RAM": self.processor_tab,
                    "Search": "Matching settings",
                }.get(name, "Settings"),
                label(f"{len(matches)} controls", 13, SUB),
            )
            faceted = name in (
                "Windows",
                "Privacy",
                "Input",
                "Focus",
                "Graphics",
                "Apps",
                "Startup",
                "Search",
            )
            state, category = self.filters.get(name, ("All states", "All areas"))
            if faceted:
                filters = box(horizontal=True, gap=8)
                states, areas = QComboBox(), QComboBox()
                states.addItems(["All states", "Available", "Already set", "Selected", "Unavailable"])
                areas.addItems(["All areas", *sorted({s.effect for s in matches})])
                states.setCurrentText(state)
                areas.setCurrentText(category)
                category = areas.currentText()
                for combo in (states, areas):
                    combo.setFixedHeight(34)
                    combo.currentTextChanged.connect(
                        lambda *_: self.filter_library(name, states.currentText(), areas.currentText())
                    )
                    filters.addWidget(combo)
                filters.addStretch()
                counter = label("", 13, SUB)
                filters.addWidget(counter)
                c.addLayout(filters)
            shown = 0
            active_plan = None
            for s in matches:
                if category != "All areas" and s.effect != category:
                    continue
                available = True
                done = False
                try:
                    if s.mode == "plan":
                        if active_plan is None:
                            active_plan = s.read()
                        current = active_plan
                    else:
                        current = s.read()
                    done = current == s.wanted(current)
                    status = (
                        ("Active" if s.mode == "plan" else "Disabled" if s.mode == "startup" else "Set")
                        if done
                        else "Select"
                    )
                    if s.mode == "startup":
                        status = "Enable" if s.wanted(current)[1].startswith("02") else "Disable"
                    detail = (
                        ("Current   " + compact(s.describe(current), 60))
                        if s.mode != "plan"
                        else s.target
                    )
                    if s.mode == "startup" and current is None:
                        detail = "No approval flag   ·   Typically enabled"
                    if s.id in self.pending:
                        status = "Selected"
                    b = button(
                        status,
                        lambda item=s, value=current: self.stage(item, value),
                        "primary" if status == "Selected" else "",
                    )
                    b.setEnabled(not done or s.id in self.pending)
                    b.setToolTip(s.location())
                except Exception as exc:
                    available = False
                    b = button("Unavailable", lambda: None)
                    b.setEnabled(False)
                    detail = (
                        "File not found" if isinstance(exc, FileNotFoundError) else compact(str(exc), 75)
                    )
                    b.setToolTip(str(exc))
                if not {
                    "All states": True,
                    "Available": available and not done,
                    "Already set": done,
                    "Selected": s.id in self.pending,
                    "Unavailable": not available,
                }[state]:
                    b.deleteLater()
                    continue
                shown += 1
                b.setMinimumWidth(100)
                self.entry(
                    c,
                    s.title,
                    s.why,
                    s.icon,
                    b,
                    (s.group if name == "Search" else s.effect) + "    ·    " + detail,
                )
            if faceted:
                counter.setText(f"{shown} shown")
                if not shown:
                    c.addWidget(label("No settings match these filters.", 14, SUB))
        self.guide_list(guides)
        if name == "Search" and not shortcuts and not matches and not guides:
            self.card(
                "No results", "Try a shorter term such as memory, gaming, capture or Discord.", "search"
            )

    def filter_library(self, name, state, category):
        self.filters[name] = (state, category)
        self.render(True)

    def guide_list(self, guides):
        if not guides:
            return
        w, c = panel(gap=10)
        self.body.addWidget(w)
        section(c, "Guided steps", label("Changes here are manual", 13, SUB))
        for group, title, body, dest in guides:
            b = (
                button("Open", lambda d=dest: self.open_tool(d), "link", "arrow-up-right")
                if dest
                else None
            )
            self.entry(c, title, body, GROUPS[group][0], b)

    def open_tool(self, dest):
        try:
            if dest.endswith(".exe"):
                subprocess.Popen([str(SYSTEM / dest)])
            elif dest.endswith((".cpl", ".msc")):
                os.startfile(str(SYSTEM / dest))
            else:
                os.startfile("ms-settings:" + dest)
        except OSError as exc:
            notify("Unavailable on this system", str(exc), True)

    def switch_power(self, key):
        self.processor_tab = key
        self.render(True)

    def pick_gpu(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a game or app", "", "Windows app (*.exe)")
        if not path:
            return
        path = str(Path(path))
        dlg = QDialog(self)
        dlg.setWindowTitle("GPU preference")
        col = box(dlg, margin=22, gap=14)
        col.addWidget(label(compact(Path(path).name, 45), 18, INK, 600))
        for code, title in [("2", "High performance"), ("1", "Power saving")]:
            col.addWidget(button(title, lambda i=int(code): dlg.done(i)))
        chosen = dlg.exec()
        if chosen:
            s = gpu_item(path, str(chosen))
            try:
                before = s.read()
                if before == s.wanted(before):
                    notify("Already configured", s.title)
                else:
                    self.stage(s, before)
            except Exception as exc:
                notify("Could not read GPU preference", str(exc), True)

    def profiles(self):
        self.card(
            "Start with a profile",
            "Preview a set, remove any unwanted entries and stage it for review. Import accepts known preference IDs only. No commands, uninstallers or registry paths are read from a profile.",
            "layers",
            button("Import", self.load_profile, "primary", "folder-open"),
        )
        w, c = panel(gap=10)
        self.body.addWidget(w)
        section(c, "Built-in profiles", label("No automatic changes", 13, JADE, 600))
        for preset in profiles.PRESETS:
            changes, notes = profiles.prepare(preset.keys, self.items)
            self.entry(
                c,
                preset.title,
                preset.why,
                preset.icon,
                button("Preview", lambda p=preset: self.preview_profile(p.title, p.keys)),
                f"{len(changes)} available   ·   {len(notes)} already set or unavailable",
            )
        self.card(
            "Create your own",
            "Select settings from any page, then choose Save profile in the selection bar. Startup entries, GPU paths, notification senders and power plans stay on this PC.",
            "sliders-horizontal",
        )

    def save_profile(self):
        portable = [x for x in self.pending.values() if profiles.portable(x[0])]
        if not portable:
            notify(
                "No portable settings",
                "Choose Windows or desktop app settings. Machine-specific entries are excluded.",
            )
            return
        if len(portable) != len(self.pending) and not notify(
            "Exclude machine-specific settings?",
            f"{len(portable)} of {len(self.pending)} selections can be shared. Power plans, startup and GPU entries and individual notification senders are excluded.",
            action="Continue",
        ):
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export profile", "My Kiln profile.json", "JSON (*.json)"
        )
        if path:
            try:
                profiles.export_profile(Path(path), portable)
            except Exception as exc:
                notify("Profile could not be saved", str(exc), True)

    def load_profile(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import profile", "", "JSON (*.json)")
        if path:
            try:
                self.preview_profile("Imported profile", profiles.import_profile(Path(path)))
            except Exception as exc:
                notify("Cannot read this profile", str(exc), True)

    def preview_profile(self, title, keys):
        changes, notes = profiles.prepare(keys, self.items)
        self.selection_dialog(title, changes, notes, False)

    def run_optimizations(self):
        if any(isinstance(r, dict) and r.get("state") == "pending" for r in self.journal.rows):
            notify(
                "Unverified changes",
                "Resolve interrupted changes in History before running optimizations.",
            )
            return
        try:
            changes, notes = profiles.optimizations(self.items, self.pending.values())
        except ValueError as exc:
            notify("Cannot combine profiles", str(exc), True)
            return
        self.selection_dialog("Run all optimizations", changes, notes, False, optimize=True)

    def edit_selection(self):
        self.selection_dialog("Edit selection", list(self.pending.values()), [], True)

    def selection_dialog(self, title, changes, notes, editing, *, optimize=False):
        if not changes:
            message = (
                "No additional optimizations available." if optimize else "No additional settings to stage."
            )
            notify(title, message + "\n\n" + "\n".join(notes))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Kiln")
        dlg.resize(635, 500)
        v = box(dlg, margin=23, gap=12)
        v.addWidget(label(title, 21, INK, 650))
        if optimize:
            hint = (
                "Recommended changes start checked. Selecting all can disable capture, alerts and sharing. "
                "Your existing selection stays separate. Review before applying."
            )
        elif editing:
            hint = "Uncheck any changes to drop them from your selection."
        else:
            hint = (
                "Checked preferences will join your current selection. "
                "They replace conflicting choices. Review before applying."
            )
        v.addWidget(label(hint, 14, SUB, 400, True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        card, entries = panel(gap=10, margin=16)
        scroll.setWidget(card)
        checks = []
        previous_group = None
        for s, before in changes:
            if checks:
                rule(entries)
            recommended = s.id in profiles.RECOMMENDED
            if optimize and recommended != previous_group:
                entries.addWidget(label("Recommended" if recommended else "Optional", 15, JADE, 650))
                previous_group = recommended
            h = box(horizontal=True, gap=10)
            check = QCheckBox()
            check.setAccessibleName(s.title)
            check.setChecked(not optimize or recommended)
            checks.append(check)
            check.setToolTip(self.summary(s, before, s.wanted(before)))
            h.addWidget(check)
            body = box(gap=4)
            body.addWidget(label(s.title, 15, INK, 620, True))
            body.addWidget(label(s.why, 13, SUB, 400, True))
            h.addLayout(body, 1)
            entries.addLayout(h)
        for note in notes:
            rule(entries)
            entries.addWidget(label(note, 13, JADE, 550, True))
        entries.addStretch()
        v.addWidget(scroll, 1)
        bar = box(horizontal=True, gap=10)
        if optimize:
            confirm = button("Review changes", dlg.accept, "primary")

            def update_count():
                count = sum(check.isChecked() for check in checks)
                confirm.setText(f"Review changes ({count})")
                confirm.setEnabled(count > 0)

            def select_all(all_items):
                for check, (item, _) in zip(checks, changes):
                    check.setChecked(all_items or item.id in profiles.RECOMMENDED)

            for check in checks:
                check.toggled.connect(update_count)
            update_count()
            bar.addWidget(button("Select all", lambda: select_all(True), "link"))
            bar.addWidget(button("Recommended only", lambda: select_all(False), "link"))
        else:
            confirm = button("Update selection" if editing else "Add to selection", dlg.accept, "primary")
        bar.addStretch()
        bar.addWidget(button("Cancel", dlg.reject))
        bar.addWidget(confirm)
        v.addLayout(bar)
        if not dlg.exec():
            return
        if optimize:
            self.review_changes([pair for check, pair in zip(checks, changes) if check.isChecked()])
            return
        if editing:
            self.pending.clear()
        for i, (s, before) in enumerate(changes):
            if checks[i].isChecked():
                for k, (other, _) in list(self.pending.items()):
                    if control_key(s) == control_key(other):
                        del self.pending[k]
                self.pending[s.id] = (s, before)
        self.update_tray()
        self.render(True)

    def stage(self, s, before):
        if s.id in self.pending:
            self.pending.pop(s.id)
        else:
            for k, (old, _) in list(self.pending.items()):
                if {old.mode, s.mode} == {"plan", "power"}:
                    notify(
                        "Apply separately",
                        "Apply your plan switch separately from edits to the active scheme. Clear or edit your selection first.",
                    )
                    return
                if control_key(old) == control_key(s):
                    del self.pending[k]
            self.pending[s.id] = (s, before)
        self.update_tray()
        self.render(True)

    def update_tray(self):
        n = len(self.pending)
        self.tray.setVisible(bool(n))
        self.count.setText(f"{n} change{'s' if n != 1 else ''} selected")

    def clear(self):
        self.pending.clear()
        self.update_tray()
        self.render(True)

    def summary(self, s, before, after):
        def fmt(value):
            if s.mode == "plan":
                return self.schemes.get(value, value)
            return s.describe(value)

        if s.mode == "startup":
            command = registry(RUN, s.where[1])
            if command:
                return f"{s.title}\n{fmt(before)}   →   {fmt(after)}\nLaunch command\n{command[1]}\n{s.note}"
        return f"{s.title}\n{fmt(before)}   →   {fmt(after)}\n{s.why}\n{s.location()}\n{s.note}"

    def review(self):
        self.review_changes(list(self.pending.values()), staged=True)

    def review_changes(self, changes, *, staged=False):
        if not changes:
            return
        try:
            text = "\n\n".join(self.summary(s, b, s.wanted(b)) for s, b in changes)
            enable = any(s.mode == "startup" and s.wanted(b)[1].startswith("02") for s, b in changes)
            if enable:
                text = (
                    "You are enabling sign-in software. Verify the command before continuing.\n\n" + text
                )
            if not notify(
                "Review changes",
                text
                + "\n\nSettings are saved individually. If a change fails, review successful edits in History.",
                danger=enable,
                action="Apply changes",
            ):
                return
            # Validate the entire selection before the first mutation.
            for s, b in changes:
                s.ready()
                if s.read() != b:
                    raise ValueError(
                        s.title + " changed during review. Clear the selection and refresh."
                    )
            batch = uuid.uuid4().hex
            for s, b in changes:
                self.journal.apply(s, b, batch, batch_size=len(changes))
                if staged:
                    del self.pending[s.id]
        except Exception as exc:
            notify(
                "Stopped before completing the selection",
                str(exc) + "\n\nCheck History for any saved or pending edits.",
                True,
            )
        else:
            notify(
                "Saved and verified",
                "Checked the stored values. Restart affected apps or sign out where needed. Use History to restore a setting.",
            )
        self.update_tray()
        self.refresh()

    def history(self):
        rows = self.journal.rows
        if self.history_batch:
            rows = [r for r in rows if r.get("batch") == self.history_batch]
            self.card(
                "Compared batch" if rows else "Batch no longer available",
                "Only entries for this comparison are shown. Restore checks the current values.",
                "history", button("Show all", lambda: self.goto("History"), "link"),
            )
            if not rows:
                return
        if not rows:
            self.card(
                "No saved changes",
                "When you apply a setting, its previous value will appear here. File deletion, package removal and manual steps are outside this history.",
                "history",
            )
            return
        self.card(
            "Restoring changes",
            "Restore newer changes first. A pending entry indicates an interrupted or unverified change. If the value is already back at its original state, Restore will just close the entry.",
            "history",
        )
        w, c = panel()
        self.body.addWidget(w)
        groups = {}
        for row in rows:
            if row.get("batch") and row["state"] != "restored":
                groups.setdefault(row["batch"], []).append(row)
        for i, row in enumerate(rows):
            batch = groups.get(row.get("batch"), [])
            if len(batch) > 1 and batch[0] is row:
                section(
                    c,
                    f"{len(batch)} changes in this batch",
                    button(
                        "Restore batch", lambda rows=batch: self.restore_batch(rows), "", "rotate-ccw"
                    ),
                )
            item = resolve(row["id"], self.items)
            state = row["state"]
            b = button(
                "Restored" if state == "restored" else "Restore",
                lambda s=item, r=row: self.restore(s, r),
            )
            b.setEnabled(state != "restored" and item is not None)
            date = datetime.fromtimestamp(row["when"]).strftime("%d %b %Y  ·  %H:%M")
            detail = item.location() if item else "Original control unavailable"
            self.entry(
                c, row["title"], detail, "history", b, date + "    ·    " + state.capitalize(), i == 0
            )

    def restore(self, s, row):
        if s.mode in ("driver", "dns", "stack"):
            self.direct_change(s, row["after"], row)
            return
        if notify("Restore saved value", self.summary(s, row["after"], row["before"]), action="Restore"):
            try:
                self.journal.undo(s, row)
            except Exception as exc:
                notify("Could not restore", str(exc), True)
            self.refresh()

    def restore_batch(self, rows):
        try:
            actions = []
            for row in rows:
                s = resolve(row["id"], self.items)
                if not s:
                    raise ValueError(
                        row["title"] + " is unavailable. Restore individual changes instead."
                    )
                self.journal.check_undo(s, row)
                actions.append((s, row))
            text = "\n\n".join(self.summary(s, r["after"], r["before"]) for s, r in actions)
            if not notify(
                "Restore this batch?",
                text
                + "\n\nEach value is checked again before restoring. Review History if interrupted.",
                action="Restore batch",
            ):
                return
            for s, r in actions:
                self.journal.undo(s, r)
        except Exception as exc:
            notify("Restoration stopped", str(exc), True)
        self.refresh()

    def storage(self):
        disk = shutil.disk_usage(SYSTEM.anchor)
        self.card(
            f"{SYSTEM.drive}   ·   {disk.free / GB:.1f} GiB free of {disk.total / GB:.1f} GiB",
            f"{100 * disk.used / disk.total:.1f}% used on the Windows volume. Review system cleanup and maintenance below.",
            "hard-drive",
        )
        files = self.results.get("files", [])
        msg = f"{len(files)} files   ·   {sum(x[1][2] for x in files) / 1024**2:,.2f} MiB"
        b = button("Review files", lambda: self.choose_files(files))
        b.setEnabled(bool(files) and not self.busy and "files" not in self.jobs)
        self.card(
            "Local temporary files",
            self.errors.get("files", "Scanning…" if "files" in self.jobs else msg)
            + "\nOnly top-level .tmp files older than seven days in your local Temp folder.",
            "trash-2",
            b,
        )

        scanning = "large" in self.jobs
        choose = button(
            "Scanning…" if scanning else "Choose folder", self.scan_folder, "", "folder-open"
        )
        choose.setEnabled(not scanning)
        self.card(
            "Find large files",
            "Inspect the 20 largest files among the first 100,000 reachable local files. Offline files, links and inaccessible folders are skipped. No files are changed.",
            "scan-line",
            choose,
        )
        if "large" in self.results:
            w, c = panel()
            self.body.addWidget(w)
            section(c, "Largest files" if self.results["large"] else "No accessible files")
            for size, path in self.results["large"]:
                self.entry(
                    c,
                    f"{size / 1024**2:,.1f} MiB    ·    {Path(path).name}",
                    str(Path(path).parent),
                    "hard-drive",
                    button("Show", lambda p=path: self.reveal(p), "link", "arrow-up-right"),
                )

    def scan_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Scan a local folder")
        if folder:
            self.results.pop("large", None)
            self.job("large", lambda: large_files(folder))
            self.render(True)

    def reveal(self, path):
        try:
            subprocess.Popen([str(SYSTEM.parent / "explorer.exe"), "/select,", path])
        except OSError as exc:
            notify("Cannot show file", str(exc), True)

    def choose_files(self, files):
        dlg = QDialog(self)
        dlg.setWindowTitle("Review temporary files")
        dlg.resize(650, 490)
        col = box(dlg, margin=20, gap=14)
        col.addWidget(label("Check individual files for permanent deletion", 17, INK, 630))
        col.addWidget(label(str(TEMP), 13, SUB, 400, True))
        view = QListWidget()
        for path, (_, mtime, size) in files:
            text = f"{datetime.fromtimestamp(mtime / 1e9):%Y-%m-%d}     {size / 1024:,.0f} KiB     {path.name}"
            item = QListWidgetItem(text, view)
            item.setCheckState(Qt.CheckState.Unchecked)
        col.addWidget(view)
        col.addWidget(button("Review selection", dlg.accept, "primary"))
        if not dlg.exec():
            return
        checked = [e for i, e in enumerate(files) if view.item(i).checkState() == Qt.CheckState.Checked]
        if checked and notify(
            f"Delete {len(checked)} files permanently?",
            "These files bypass the Recycle Bin. Close apps first. There is no undo.\n\n"
            + "\n".join(str(p) for p, _ in checked),
            True,
            "Delete permanently",
        ):
            self.run_action(lambda: delete_files(checked))

    def run_action(self, func):
        if not self.busy:
            self.busy = True
            self.job("action", func)
            self.render(True)

    def debloat(self):
        if self.busy or "packages" in self.jobs:
            self.card(
                "Working…",
                "Processing your selections. Leave Kiln open."
                if self.busy
                else "Reading Store and desktop registrations for this PC.",
                "clock-3",
            )
        elif "packages" in self.errors:
            self.card(
                "Scan unavailable",
                self.errors["packages"],
                "circle-alert",
                button("Retry", self.refresh),
            )
        else:
            self.inventory_browser = inventory_ui.Browser(
                self, self.results.get("packages", []), notify, debloat.remove
            )
            self.card(
                "Current account only",
                f"Checks {len(debloat.CATALOG)} known package names. Unknown, protected and shared components stay locked. Use Installed apps for desktop software. Removal receipts contain names and versions, not backups.",
                "shield-check",
                button("Receipts", self.receipts),
            )

    def receipts(self):
        folder = HOME / "removals"
        if folder.exists():
            os.startfile(str(folder))
        else:
            notify("No receipts yet", "A receipt is saved locally when you confirm an uninstall.")

    def running(self):
        self.card(
            "Review before closing",
            "Snapshot by executable name. CPU is a short sample across all logical processors. Working sets can include shared pages. Close only windows you recognise. Some apps stay in the tray.",
            "activity",
            button("Task Manager", lambda: self.open_tool("Taskmgr.exe"), "", "arrow-up-right"),
        )
        if "workloads" in self.jobs or "workloads" not in self.results:
            self.card("Process snapshot", self.errors.get("workloads", "Measuring CPU and memory…"))
            return
        totals, windows = self.results["workloads"]
        w, c = panel()
        self.body.addWidget(w)
        section(
            c,
            "Top 15 by " + ("CPU" if self.sort_cpu else "memory"),
            button(
                "Sort by " + ("memory" if self.sort_cpu else "CPU"),
                self.toggle_sort,
                "link",
                "list-filter",
            ),
        )
        for name, (cpu, mb, count) in sorted(
            totals.items(), key=lambda t: t[1][0 if self.sort_cpu else 1], reverse=True
        )[:15]:
            self.entry(
                c,
                name,
                f"{count} process{'es' if count != 1 else ''}    ·    {cpu:.1f}% CPU    ·    {mb:,.0f} MiB",
                "activity",
                button("Windows", lambda n=name: self.window_picker(n))
                if any(x[3] == name for x in windows)
                else None,
            )

    def toggle_sort(self):
        self.sort_cpu = not self.sort_cpu
        self.render()

    def window_picker(self, name):
        dlg = QDialog(self)
        dlg.setWindowTitle("Open windows")
        dlg.setFixedWidth(540)
        v = box(dlg, margin=20, gap=12)
        v.addWidget(label("Choose one window", 18, INK, 600))
        choices = [x for x in self.results["workloads"][1] if x[3] == name]
        view = QListWidget()
        for x in choices:
            view.addItem(x[4])
        v.addWidget(view)
        b = button("Review close request", dlg.accept)
        b.setEnabled(False)
        view.currentRowChanged.connect(lambda i: b.setEnabled(i >= 0))
        v.addWidget(b)
        if dlg.exec() and view.currentRow() >= 0:
            item = choices[view.currentRow()]
            if notify(
                "Ask " + name + " to close?",
                item[4]
                + "\n\nSave your work first. This sends a normal close request. The app may prompt, exit, stay open or minimise to the tray.",
                True,
                "Request close",
            ):
                try:
                    request_close(item)
                    self.goto("Running apps")
                except Exception as exc:
                    notify("Could not close window", str(exc), True)

    def save_runs(self):
        try:
            if self.sample_error:
                backup = SAVED.with_name(f"samples-damaged-{uuid.uuid4().hex}.json")
                shutil.copyfile(SAVED, backup)
                self.sample_error = False
                notify("Original samples preserved", f"The damaged file was copied to {backup}")
            atomic(SAVED, json.dumps(self.recordings).encode())
        except OSError as exc:
            notify("Session kept in memory only", str(exc), True)

    def copy_samples(self):
        path, _ = QFileDialog.getSaveFileName(self, "Copy original", "samples-damaged.json", "JSON (*.json)")
        if path:
            try:
                shutil.copyfile(SAVED, path)
            except OSError as exc:
                notify("Copy failed", str(exc), True)

    def import_frames(self):
        path, _ = QFileDialog.getOpenFileName(self, "Illusion frame summary", "", "JSON (*.json)")
        if path:
            try:
                self.frame_text = experiments.frame_summary(Path(path))
                self.render(True)
            except (OSError, ValueError, OverflowError, RecursionError) as exc:
                notify("Cannot display frame summary", str(exc), True)

    def rate(self, rating):
        self.recordings["B"]["outcome"] = rating
        self.save_runs()

    def compare(self):
        self.progress = self.card(
            "Two 30-sample runs",
            "Run A while using your normal workload. Change one setting, let the system settle, then repeat for B. Samples are roughly a second apart. Means reflect utilisation, not FPS or latency. Missing GPU counters are excluded.",
            "chart-no-axes-combined",
        )
        if self.sample_error:
            self.card(
                "Saved readings could not be opened",
                "History is independent. A fresh recording backs up the original before saving.",
                "info", button("Copy original", self.copy_samples, "link"),
            )
        workload = QLineEdit(self.workload)
        workload.setMaxLength(80)
        workload.setPlaceholderText("Optional workload label for the next recording · stored locally")
        workload.textEdited.connect(lambda value: setattr(self, "workload", value))
        workload.setEnabled(not self.capture)
        self.body.addWidget(workload)
        if self.capture:
            self.progress.setText("Recording " + self.capture[0])
        controls = box(horizontal=True, gap=14)
        self.body.addLayout(controls)
        for key, title in [("A", "Baseline"), ("B", "After change")]:
            data = self.recordings.get(key, {})
            w, c = panel()
            controls.addWidget(w, 1)
            section(c, key + "   " + title)
            c.addWidget(label(data.get("date", "No run saved"), 13, SUB))
            if data:
                c.addWidget(label(data.get("label") or "Unlabelled workload", 13, TEXT, 500, True))
            b = button("Record " + key, lambda k=key: self.record(k), "primary", "circle-play")
            b.setEnabled(not self.capture)
            c.addWidget(b)
        if self.capture:
            self.body.addWidget(button("Cancel recording", self.cancel_run))
        w, c = panel(gap=11)
        self.body.addWidget(w)
        batch = self.recordings.get("B", {}).get("batch")
        if batch and not experiments.unpaired(self.recordings):
            c.addWidget(button("Open compared batch in History", lambda: self.goto("History", batch), "link"))
        c.addWidget(label(experiments.status(self.recordings), 13, SUB, 500, True))
        section(
            c,
            "Average readings",
            button("Export CSV", self.export, "link", "download") if self.recordings else None,
        )

        def row(values, heading=False):
            h = box(horizontal=True, gap=12)
            for i, txt in enumerate(values):
                cell = label(
                    txt,
                    13 if heading else 14,
                    JADE if i == 3 else SUB if heading else TEXT,
                    600 if heading or i == 3 else 450,
                )
                h.addWidget(cell, 2 if not i else 1)
            c.addLayout(h)

        row(["Metric", "A", "B", "B − A", "Count A/B"], True)
        for title, a, b, delta in comparison.summary(self.recordings):
            rule(c)
            row([title, comparison.number(a.mean), comparison.number(b.mean), delta, f"{a.count} / {b.count}"])
        c.addWidget(
            label(
                "pp = percentage points. GPU shows the busiest measured engine across adapters.",
                12,
                SUB,
                400,
                True,
            )
        )

        if self.recordings:
            c.addWidget(button("Save report with percentiles (.html)", self.export_report, "link", "download"))

        if len(self.recordings) == 2 and not experiments.unpaired(self.recordings):
            rating = QComboBox()
            rating.addItems(experiments.OUTCOMES)
            rating.setCurrentText(self.recordings["B"].get("outcome", experiments.OUTCOMES[0]))
            rating.currentTextChanged.connect(self.rate)
            section(c, "Did the workload feel better?", rating)
        self.card(
            "Frame pacing · separate PresentMon captures",
            self.frame_text or "Import a comparison exported from Illusion Tweaks. Frames are separate from utilisation.",
            "chart-no-axes-combined", button("Import summary", self.import_frames, "link"),
        )

    def export_report(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save comparison", "Kiln.html", "HTML (*.html)")
        if path:
            try:
                atomic(Path(path), comparison.report(self.recordings).encode("utf8"))
            except OSError as exc:
                notify("Export failed", str(exc), True)

    def record(self, key):
        if key not in self.recordings or notify(
            "Replace run " + key + "?",
            "The previous run is replaced when recording finishes. Export first to keep a copy.",
            action="Record",
        ):
            self.capture_info = experiments.begin(key, self.workload, self.recordings, self.journal.rows)
            self.capture = (key, [])
            self.render()

    def cancel_run(self):
        self.capture = None
        self.render()

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save readings", "Kiln.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(["Run", "Date", "Sample", *UNIT])
                    for key, data in self.recordings.items():
                        for i, values in enumerate(data["rows"], 1):
                            writer.writerow([key, data["date"], i, *values])
            except OSError as exc:
                notify("Export failed", str(exc), True)

    def closeEvent(self, event):
        if self.busy:
            notify("Maintenance in progress", "Wait for the current operation to finish.")
            event.ignore()
            return
        self.timer.stop()
        self.poll.stop()
        self.monitor.gpu.close()
        self.pool.shutdown(wait=False, cancel_futures=True)
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setApplicationName("Kiln")
    app.setWindowIcon(QIcon(str(ASSETS / "mark.ico")))
    try:
        prepare_home(HOME, QLockFile)
    except OSError:
        if "--self-test" not in sys.argv:
            notify(
                "Could not open local data",
                "Close earlier versions and check local folder permissions. "
                "Your previous records have been left in place. Reopen Kiln to retry.",
                True,
            )
        return 1
    lock = QLockFile(str(HOME / "session.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        if "--self-test" in sys.argv:
            return 3
        notify(
            "Kiln is already running", "Close the other window before starting a second session."
        )
        return 1
    try:
        win = Workbench()
        if "--self-test" in sys.argv:
            win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)

            lab = "--lab-test" in sys.argv
            if lab:
                win.job("drivers", vendor.probe)
                win.job("adapter", netlab.adapter)
                # Exercise DNS record loading in the frozen application without network traffic.
                from dns.message import from_wire

                packet = bytes.fromhex(
                    "123481800001000100000000076578616d706c6503636f6d0000010001c00c000100010000003c0004c0000201"
                )
                if from_wire(packet).resolve_chaining().answer[0].address != "192.0.2.1":
                    return 4

            def verify():
                if win.jobs:
                    QTimer.singleShot(200, verify)
                    return
                success = bool(
                    win.hw
                    and win.schemes
                    and win.process_data
                    and not win.errors
                    and (
                        not lab
                        or (
                            "adapter" in win.results
                            and "drivers" in win.results
                            and all(isinstance(v, list) for v in win.results["drivers"].values())
                        )
                    )
                    and any(
                        b.text() == "Run all optimizations" and b.isEnabled() and b.isVisibleTo(win)
                        for b in win.scroll.widget().findChildren(QPushButton)
                    )
                    and not win.grab().isNull()
                )
                win.close()
                app.exit(0 if success else 2)

            QTimer.singleShot(2500, verify)
        win.show()
        return app.exec()
    except Exception as exc:
        if "--self-test" not in sys.argv:
            notify("Startup failed", str(exc), True)
        return 1
    finally:
        lock.unlock()


if __name__ == "__main__":
    mp.freeze_support()
    sys.exit(main())
