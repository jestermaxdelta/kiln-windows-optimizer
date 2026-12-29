"""Walk through the real window on a pretend PC: check, plan, apply, undo, manual changes, a game session and a test.

Nothing on this computer is changed. Every write goes to values held in memory, and the window stays hidden.
Give a folder to keep pictures of each step:  python smoke.py pictures
"""

import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import demo
import engine
import workflows
from ui import ask, tweaks
from ui.shell import Window
from ui.theme import install


def main(folder, pictures=None):
    app = QApplication([])
    install(app)

    def pump(ready, what, seconds=30):
        end = time.monotonic() + seconds
        while not ready():
            assert time.monotonic() < end, "Timed out: " + what
            app.processEvents()
            time.sleep(0.004)
        for _ in range(4):
            app.processEvents()
        print("ok ", what, flush=True)

    with demo.pretend(folder) as world, patch.object(ask, "confirm", return_value=True):
        win = Window()
        desk = win.desk
        assert desk.history.path.is_relative_to(folder)
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        win.show()

        def snap(name):
            if pictures:
                pictures.mkdir(parents=True, exist_ok=True)
                win.grab().save(str(pictures / f"{name}.png"))

        def settled():
            return desk.ready and desk.plan and not desk.writing

        def rows():
            return engine.Journal(desk.history.path).rows

        # The check runs by itself and says what it found.
        pump(settled, "check and plan")
        home = win.pages["Home"]
        assert "holding this PC back" in home.headline.text(), home.headline.text()
        snap("home")

        # Maximum performance, with one item Windows refuses.
        old = dict(world.registry), dict(world.power), dict(world.index), dict(world.hklm)
        world.refuse["DiagTrack"] = "Access is denied by a policy."
        home.optimize()
        flow = home.flow
        snap("plan")
        flow.modes.choose("max")
        assert all(e.tier != "manual" for e, _ in flow.chosen())
        count = len(flow.chosen())
        flow.apply()
        pump(lambda: flow.stack.currentIndex() == 2 and settled(), f"apply {count} changes with one refused")
        text = [r.meta[0][0] for r in flow.done_list.rows() if r.meta]
        assert text.count("Not applied") == 1 and "Restart to finish" in text, text
        assert workflows.pending_restarts(desk.history)
        snap("result")
        world.refuse.clear()
        flow.undo_all()
        pump(lambda: flow.stack.currentIndex() == 2 and settled(), "undo all")
        now = world.registry, world.power, world.index, world.hklm
        assert all({k: v for k, v in a.items() if v is not None} == {k: v for k, v in b.items() if v is not None} for a, b in zip(old, now))
        flow.leave()

        # Manual changes: one at a time, never in a batch.
        page = win.goto("Tweaks", "manual")

        def privileged():
            page.privileged()
            pump(lambda: desk.privileged and settled(), "administrator check")

        privileged()
        names = [e.key for e in desk.entries if e.tier == "manual" and e.state == "available"]
        assert names
        first = next(e for e in desk.entries if e.key == names[0])
        assert not page.pick(first, first.choices[0]) and not page.selected
        page.look_over("Test", [(first, first.choices[0])])
        assert not page.flow.chosen()
        page.flow.leave()
        safe = next(e for e in desk.entries if e.state == "available" and e.tier != "manual" and e.choices)
        try:
            workflows.apply_batch(desk.history, [safe.choices[0], first.choices[0]])
        except ValueError:
            print("ok  a manual change cannot enter a batch")
        else:
            raise AssertionError("The engine accepted a manual change in a batch")
        for key in names:
            if not any(e.key == key and e.state == "available" for e in desk.entries):
                privileged()
            e = next(e for e in desk.entries if e.key == key)
            dialog = tweaks.Manual(page, e)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            dialog.show()
            assert not dialog.go.isEnabled()
            dialog.agree.setChecked(True)
            dialog.apply()
            pump(lambda: not dialog.busy and settled(), "manual: " + e.title)
            assert rows()[0]["state"] == "applied", dialog.result.text.text()
            dialog.undo(rows()[0]["uid"])
            pump(lambda: not dialog.busy and settled(), "manual undone: " + e.title)
            assert rows()[0]["state"] == "restored", dialog.result.text.text()
            dialog.close()

        # A game session with made-up processes.
        page = win.goto("Boost")
        pump(lambda: page.apps and page.game, "find the game and its background apps")
        snap("boost")
        page.start()
        pump(lambda: page.stack.currentIndex() == 1, "start a game session")
        desk.session.show("running", 754)
        app.processEvents()
        snap("boost-running")
        page.stop()
        pump(lambda: desk.session is None, "stop it and put everything back")

        # Two runs as it is, three with a change and one more without it.
        page = win.goto("Results", "fps").parts["fps"]
        pump(lambda: page.allowed == "yes" and page.game.currentData(), "find a game to measure")
        page.scene.setText("Training map")
        page.count.setInterval(1)
        for condition in "AABBBA":
            page.list.acted.emit("run" + condition, condition)  # The same signal the button sends
            pump(lambda: not page.recording, "record " + condition)
        assert "No measurable difference" in [r.title for r in page.list.rows()]
        snap("verdict")

        # A PC where the basics are already right: the button still leads somewhere useful.
        world.tidy()
        win.goto("Home")
        home.rescan()
        pump(settled, "check a tidy PC")
        assert not desk.chosen() and desk.chosen(True), [e.title for e, _ in desk.chosen()]
        assert "in good shape" in home.headline.text() or "holding" in home.headline.text()
        snap("home-tidy")
        home.optimize()
        assert flow.modes.current() == "core" and not flow.chosen() and "basics are already right" in flow.intro.text()
        assert any(r.key == "head:others" for r in flow.list.rows())
        snap("plan-tidy")
        flow.leave()

        # Every page, at the smallest size.
        win.resize(950, 640)
        for name, parts in (("Home", [""]), ("Tweaks", ["all", "network", "sets", "left"]), ("Apps", ["startup", "running", "store", "storage"]), ("Results", ["idle", "work", "history"])):  # fmt: skip
            for part in parts:
                win.goto(name, part)
                pump(lambda: True, f"open {name} {part}")
                snap(f"{name}-{part}".lower())
        win.close()
        desk.jobs.engine.shutdown(wait=True)
        desk.jobs.pool.shutdown(wait=True)
        app.processEvents()
    print("Finished")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        main(Path(tmp), Path(sys.argv[1]) if len(sys.argv) > 1 else None)
