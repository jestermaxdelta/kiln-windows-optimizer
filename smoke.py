"""Native render smoke test. No live settings are applied."""

import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog

import app
from engine import Journal, Setting


def main(tmp):
    app.SAVED = Path(tmp) / "test.json"
    q = QApplication([])
    q.setStyle("Fusion")
    q.setStyleSheet(app.STYLE)
    w = app.Workbench()
    w.journal = Journal(Path(tmp) / "changes.json")
    w.resize(1190, 815)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.show()

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            q.processEvents()
            time.sleep(0.02)

    pump(4)
    print(w.errors)

    def snap(name):
        pump(0.12)
        w.grab().save(name + ".png")
        print(name, w.scroll.verticalScrollBar().maximum(), w.scroll.widget().size())

    snap("home")
    w.goto("Windows")
    w.filter_library("Windows", "Available", "Explorer")
    snap("Explorer")
    w.filter_library("Windows", "All states", "All areas")
    for n in app.GROUPS:
        if n == "Search":
            w.find.setText("discord")
        w.goto(n)
        pump(1.4 if n == "Running apps" else 0.06)
        if n in ("Network", "Graphics"):
            end = time.time() + 70
            while ("adapter" if n == "Network" else "drivers") in w.jobs and time.time() < end:
                pump(0.12)
            if n == "Graphics":
                snap("driver")
                print(
                    "driver support",
                    [(k, len(v) if isinstance(v, list) else v) for k, v in w.results["drivers"].items()],
                )
                w.graphics_tab = "Windows & games"
                w.render()
            else:
                import netlab

                info = w.results["adapter"]
                if info["physical"] and not info["managed"]:
                    w.results["benchmark"] = netlab.benchmark(
                        info, lambda ip, name, source: float(ip.split(".")[-1]) + 1, 1
                    )
                    w.render()
                    snap("dns")
                    w.results.pop("benchmark")
                    w.network_tab = "Latency"
                    sample = dict(
                        connection=netlab.connection(info),
                        rows={
                            "Router": netlab.summarize([0] * 20),
                            "Cloudflare": netlab.summarize([31] * 20),
                        },
                    )
                    w.results.update(idle=sample, loaded=sample)
                    w.render()
                    snap("latency")
                w.network_tab = "Adapter & TCP"
                w.render()
                snap("tcp")
        if n == "Processor & RAM":
            w.switch_power("Active plan settings")
            snap("power")
        if n in ["Apps", "Startup", "Compare", "Search", "Running apps", "Profiles", "Focus", "Input"]:
            snap(n)
    s = next(s for s in w.items if s.mode == "registry")
    w.stage(s, s.read())

    def reject():
        dlg = q.activeModalWidget()
        dlg.grab().save("review.png")
        dlg.reject()

    QDialog_show = QDialog.exec

    def hidden(self):
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        return QDialog_show(self)

    QDialog.exec = hidden
    QTimer.singleShot(200, reject)
    w.review()
    w.clear()
    w.goto("Overview")
    QTimer.singleShot(200, reject)
    w.check_pc()
    w.goto("Profiles")
    QTimer.singleShot(200, reject)
    w.preview_profile("Game session", app.profiles.PRESETS[0].keys)
    assert not w.pending
    w.resize(950, 640)
    w.goto("Overview")
    snap("small")
    w.goto("Compare")
    w.record("A")
    for _ in range(30):
        w.tick()
    assert len(w.recordings["A"]["rows"]) == 30
    report = Path(tmp) / "Workload report.html"
    with patch.object(app.QFileDialog, "getSaveFileName", return_value=(str(report), "")):
        w.export_report()
    assert "A p95" in report.read_text("utf8")
    w.goto("Debloat")
    end = time.time() + 90
    while "packages" in w.jobs and time.time() < end:
        pump(0.1)
    snap("optional")
    browser = w.inventory_browser
    browser.mode.setCurrentText("Desktop")
    browser.order.setCurrentText("Largest first")
    snap("desktop")
    browser.mode.setCurrentText("Removable")
    browser.find.setText("nonexistent-entry-987654")
    assert browser.total.text().startswith("0 matches")
    browser.find.clear()
    assert not w.selected_apps
    w.goto("Profiles")
    snap("smallprofiles")
    # Drive the real batch UI against in-memory values and a temporary journal only.
    state = {}

    def read_setting(s):
        return state.get(s.id)

    def write_setting(s, value):
        assert s.mode == "registry"
        state[s.id] = value

    with (
        patch.object(Setting, "read", read_setting),
        patch.object(Setting, "write", write_setting),
        patch.object(app, "notify", return_value=True),
        patch.object(w, "refresh"),
    ):
        choices = [s for s in w.items if s.id in {"AutoGameModeEnabled", "HistoricalCaptureEnabled"}]
        assert len(choices) == 2
        for s in choices:
            w.stage(s, None)
        w.review()
        assert not w.pending and len(w.journal.rows) == 2
        assert all(state[s.id] == s.target for s in choices)
        assert len({r["batch"] for r in w.journal.rows}) == 1
        w.goto("History")
        w.restore_batch(w.journal.rows)
        assert all(state[s.id] is None for s in choices)
        assert all(r["state"] == "restored" for r in w.journal.rows)
    # Review, apply and undo a driver choice through the modal worker path.
    with patch.object(app, "notify", return_value=True), patch.object(w, "refresh"):
        current = [2, True]

        def driver(brand, edit=None):
            nonlocal current
            if edit:
                assert current == edit[2]
                current = edit[3]
            return [("base", "threads", current, "NVIDIA")]

        with patch.object(app.vendor, "query", side_effect=driver):
            item = app.vendor.DriverSetting("base", "threads", 0)
            w.direct_change(item, current)
            assert current == [0, False]
            w.restore(item, w.journal.rows[0])
            assert current == [2, True]
    print("Errors", w.errors)
    assert not w.errors, w.errors
    w.close()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        main(tmp)
