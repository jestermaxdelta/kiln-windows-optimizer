"""Kiln: a local Windows optimizer. This file only starts it. The pages live in ui/."""

import sys

# The administrator helper runs from this same program. It must be recognized before anything else loads.
if __name__ == "__main__" and sys.argv[1:2] == ["--kiln-helper"]:
    import helper_bootstrap

    sys.exit(helper_bootstrap.main())

SELF_TEST, LAB_TEST = "--self-test", "--lab-test"
# A DNS answer for example.com, so the packaged program proves it can read one without using the network.
PACKET = "123481800001000100000000076578616d706c6503636f6d0000010001c00c000100010000003c0004c0000201"


def recorder():
    """The packaged program must find its own PresentMon, with the pinned hash. It is not started."""
    import bench

    try:
        return bench.find_presentmon().is_file()
    except bench.CaptureError:
        return False


def check(app, win, lab):
    """Load the real checks and settings in a hidden window. Reads only. Exits 0, or 2 when a part is missing."""
    import json
    import time

    from PySide6.QtCore import QTimer

    import netlab
    import vendor

    found, errors, end = {}, [], time.monotonic() + (120 if lab else 40)
    if lab:
        for key, work in (("drivers", vendor.probe), ("adapter", netlab.adapter)):
            win.desk.jobs.run(key, work, lambda v, k=key: found.update({k: v}), lambda e, k=key: errors.append(f"{k}: {e}"))

    def verify():
        desk = win.desk
        waiting = not (desk.ready and (desk.plan or desk.plan_error)) or lab and len(found) + len(errors) < 2
        if waiting and time.monotonic() < end:
            return QTimer.singleShot(200, verify)
        for name in ("Boost", "Tweaks", "Apps", "Results", "Home"):  # Every page must be in the package.
            win.goto(name)
        parts = {
            "checks": bool(desk.report) and not desk.scan_error,
            "settings": bool(desk.plan and desk.entries) and not desk.plan_error,
            "drivers": not lab or bool(found.get("drivers")) and all(isinstance(v, list) for v in found["drivers"].values()),
            "adapter": not lab or "adapter" in found,
            "button": win.pages["Home"].main.isEnabled(),
            "picture": not win.grab().isNull(),
            "recorder": not getattr(sys, "frozen", False) or recorder(),
        }
        if sys.stdout:  # Missing in the windowed program.
            print(json.dumps(parts), desk.scan_error, desk.plan_error, *errors)
        win.close()
        app.exit(0 if all(parts.values()) else 2)

    QTimer.singleShot(200, verify)


def main():
    from PySide6.QtCore import QLockFile, Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from engine import HOME
    from ui import ask
    from ui.theme import ASSETS, install
    from upgrade import prepare_home

    testing = SELF_TEST in sys.argv
    app = QApplication(sys.argv)
    app.setApplicationName("Kiln")
    app.setWindowIcon(QIcon(str(ASSETS / "mark.ico")))
    install(app)
    try:
        prepare_home(HOME, QLockFile)
    except OSError:
        if not testing:
            ask.tell(None, "Kiln could not open its data folder",
                     "Close any older Kiln that is still open and check that you may write to the folder. Your earlier History was left in place. Then open Kiln again.")  # fmt: skip
        return 1
    lock = QLockFile(str(HOME / "session.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        if testing:
            return 3
        ask.tell(None, "Kiln is already running", "Use the window that is open, or close it first.")
        return 1
    win = None
    try:
        from ui.shell import Window

        win = Window()
        if testing:
            win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            if LAB_TEST in sys.argv:
                from dns.message import from_wire

                if from_wire(bytes.fromhex(PACKET)).resolve_chaining().answer[0].address != "192.0.2.1":
                    return 4
            check(app, win, LAB_TEST in sys.argv)
        win.show()
        return app.exec()
    except Exception as exc:
        if not testing:
            ask.tell(None, "Kiln could not start", str(exc))
        return 1
    finally:
        if win:  # A worker may still be at it. The next Kiln must not start before it is done.
            win.desk.jobs.wait()
        lock.unlock()


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    sys.exit(main())
