"""Installed software browser. No uninstall command strings enter this module."""

import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QComboBox, QFileDialog, QLineEdit

from engine import HOME, atomic
from visual import INK, JADE, ORANGE, SUB, box, button, glyph, label, panel, rule

FIELDS = ("id", "name", "package", "version", "category", "tier", "reason", "kind", "removable")
LIMIT = 12


def eligible(entry):
    return (
        entry["kind"] == "store" and entry["tier"] in ("light", "review") and entry["removable"] is True
    )


def safe_copy(entry):
    return {k: entry.get(k) for k in (*FIELDS, "size_mb", "consequence", "required_by")}


def visible(entries, query, kind, category, selected):
    checks = {
        "All": lambda e: True,
        "Removable": eligible,
        "Desktop": lambda e: e["kind"] == "desktop",
        "Protected": lambda e: e["kind"] == "store" and not eligible(e),
        "Selected": lambda e: e["id"] in selected,
    }
    words = query.casefold().split()
    return [
        e
        for e in entries
        if checks[kind](e)
        and (not category or e["category"] == category)
        and all(
            w
            in " ".join(
                (e["name"], e["package"], e["category"], e["tier"], e.get("publisher", ""))
            ).casefold()
            for w in words
        )
    ]


def remove_batch(entries, remove, folder=HOME / "removals"):
    if not entries or len({e["id"] for e in entries}) != len(entries) or not all(map(eligible, entries)):
        raise ValueError("Select distinct removable Store apps.")
    folder.mkdir(parents=True, exist_ok=True)
    receipt = folder / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8] + ".json")
    report = [dict(safe_copy(e), status="not attempted") for e in entries]

    def record():
        atomic(receipt, json.dumps(report, indent=2, ensure_ascii=False).encode())

    record()
    completed = 0
    detail = ""
    for item, line in zip(entries, report):
        line["status"] = "pending verification"
        record()
        try:
            remove(item)
        except Exception as exc:
            line.update(status="unverified", error=str(exc))
            detail = f"\n\nStopped at {item['name']}. Refresh the inventory before retrying.\n{exc}"
            record()
            break
        line["status"] = "removed"
        completed += 1
        record()
    return f"{completed} of {len(entries)} removals verified.{detail}\n\nLocal receipt\n{receipt}"


class Browser:
    def __init__(self, app, entries, notify, remove):
        self.app, self.entries, self.notify, self.remove = app, entries, notify, remove
        self.entries = sorted(entries, key=lambda e: (not eligible(e), e["name"].casefold()))
        self.page = 0
        self.draw()

    def draw(self):
        a = self.app
        w, c = panel(gap=13)
        a.body.addWidget(w)
        h = box(horizontal=True, gap=16)
        for head, value in [
            ("Installed", len(self.entries)),
            ("Removable", sum(map(eligible, self.entries))),
            ("Desktop", sum(e["kind"] == "desktop" for e in self.entries)),
        ]:
            v = box(gap=1)
            v.addWidget(label(str(value), 23, JADE, 650))
            v.addWidget(label(head, 12, SUB, 550))
            h.addLayout(v, 1)
        h.addWidget(button("Export", self.export, "", "download"))
        h.addWidget(button("Installed apps", lambda: a.open_tool("appsfeatures"), "", "arrow-up-right"))
        c.addLayout(h)
        rule(c)
        filters = box(horizontal=True, gap=8)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Filter by app or publisher")
        self.find.setClearButtonEnabled(True)
        filters.addWidget(self.find, 1)
        self.mode = QComboBox()
        self.mode.addItems(["All", "Removable", "Desktop", "Protected", "Selected"])
        self.category = QComboBox()
        self.category.addItems(["All categories", *sorted({e["category"] for e in self.entries})])
        self.category.setMaximumWidth(185)
        self.order = QComboBox()
        self.order.addItems(["Optional first", "A to Z", "Largest first"])
        for cb in (self.mode, self.category, self.order):
            cb.setFixedHeight(36)
            cb.currentIndexChanged.connect(self.reset)
            filters.addWidget(cb)
        c.addLayout(filters)
        self.find.textChanged.connect(self.reset)
        bar = box(horizontal=True, gap=8)
        self.total = label("", 13, SUB, 550, True)
        bar.addWidget(self.total, 1)
        self.clear_btn = button("Clear", self.clear, "link")
        self.review_btn = button("Review removal", self.review, "danger")
        bar.addWidget(self.clear_btn)
        bar.addWidget(self.review_btn)
        c.addLayout(bar)
        self.content = box(gap=0)
        a.body.addLayout(self.content)
        self.fill()

    def reset(self, *args):
        self.page = 0
        self.fill()

    def clear(self):
        self.app.selected_apps.clear()
        self.fill()

    def turn(self, offset):
        self.page += offset
        self.fill()
        self.app.scroll.verticalScrollBar().setValue(0)

    def toggle(self, entry):
        selected = self.app.selected_apps
        key = entry["id"]
        if key in selected:
            selected.pop(key)
        elif eligible(entry):
            selected[key] = entry
        self.fill()

    def fill(self):
        if self.content.count():
            old = self.content.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        w, c = panel(gap=9)
        self.content.addWidget(w)
        selected = self.app.selected_apps
        matches = visible(
            self.entries,
            self.find.text(),
            self.mode.currentText(),
            self.category.currentText() if self.category.currentIndex() else "",
            selected,
        )
        if self.order.currentIndex() == 1:
            matches.sort(key=lambda e: e["name"].casefold())
        if self.order.currentIndex() == 2:
            matches.sort(key=lambda e: e.get("size_mb") or 0, reverse=True)
        pages = max(1, (len(matches) + LIMIT - 1) // LIMIT)
        self.page = max(0, min(self.page, pages - 1))
        count = len(selected)
        self.total.setText(f"{len(matches)} matches    ·    {count} selected across all filters")
        self.review_btn.setEnabled(count > 0 and not self.app.busy)
        self.clear_btn.setEnabled(bool(count))
        nav = box(horizontal=True, gap=8)
        nav.addWidget(label("Software inventory", 17, INK, 650), 1)
        nav.addWidget(label(f"Page {self.page + 1} of {pages}", 13, SUB))
        for title, offset in [("Previous", -1), ("Next", 1)]:
            b = button(title, lambda n=offset: self.turn(n))
            b.setEnabled(0 <= self.page + offset < pages)
            nav.addWidget(b)
        c.addLayout(nav)
        if not matches:
            c.addWidget(
                label("No matches. Try a different filter or refresh the scan.", 14, SUB, 400, True)
            )
        for e in matches[self.page * LIMIT : (self.page + 1) * LIMIT]:
            rule(c)
            h = box(horizontal=True, margin=(0, 4, 0, 4), gap=12)
            store = e["kind"] == "store"
            ok = eligible(e)
            selected_now = e["id"] in selected
            review = e["tier"] == "review" and ok
            status = (
                ("Review carefully" if review else "Optional")
                if ok
                else ("Protected" if store else "Desktop")
            )
            h.addWidget(
                glyph(
                    "blocks" if ok else "lock-keyhole" if store else "monitor",
                    ORANGE if review else JADE,
                    18,
                    "#fff1df" if review else "#e8f5ef",
                )
            )
            info = box(gap=3)
            info.addWidget(label(e["name"], 15, INK, 620, True))
            info.addWidget(
                label(
                    "   ·   ".join(str(x) for x in (status, e["category"], e["version"]) if x),
                    12,
                    ORANGE if review else JADE,
                    550,
                    True,
                )
            )
            info.addWidget(label(e["reason"], 13, SUB, 400, True))
            if ok and e.get("consequence"):
                info.addWidget(label(e["consequence"], 13, INK, 450, True))
            if e.get("size_mb"):
                info.addWidget(label(f"Reported size    {e['size_mb']:,.1f} MiB", 12, JADE, 550, True))
            if e["package"] and e["package"] != e["name"]:
                info.addWidget(label(e["package"], 12, SUB, 400, True))
            h.addLayout(info, 1)
            if ok:
                b = button(
                    "Selected" if selected_now else "Select",
                    lambda item=e: self.toggle(item),
                    "primary" if selected_now else "",
                )
                b.setMinimumWidth(92)
                h.addWidget(b)
            c.addLayout(h)

    def review(self):
        chosen = list(self.app.selected_apps.values())
        if not chosen or self.app.busy:
            return
        desc = "\n\n".join(
            f"{x['name']}  •  {x['version']}\n{x['package']}\n{x['reason']}\n{x.get('consequence', '')}"
            for x in chosen
        )
        if self.notify(
            f"Uninstall {len(chosen)} Store apps?",
            "Current account only. Back up local data first. Uninstalling can erase data and break features. Reinstallation may be unavailable. History cannot undo these removals. Processing stops at the first error.\n\n"
            + desc,
            True,
            "Uninstall",
        ):
            self.app.selected_apps.clear()
            self.app.run_action(lambda: remove_batch(chosen, self.remove))

    def export(self):
        file, _ = QFileDialog.getSaveFileName(
            self.app, "Export complete inventory", "Kiln-inventory.json", "JSON (*.json)"
        )
        if file:
            try:
                Path(file).write_text(
                    json.dumps([safe_copy(e) for e in self.entries], indent=2, ensure_ascii=False),
                    encoding="utf8",
                )
            except OSError as exc:
                self.notify("Export failed", str(exc), True)
