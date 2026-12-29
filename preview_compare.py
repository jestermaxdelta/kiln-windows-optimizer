"""Draw Results with fictional readings for the docs and the CI build. Nothing on this PC is read or changed."""

import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import demo
from ui.shell import Window
from ui.theme import install, theme


def main(output=Path("dist/compare.png")):
    app = QApplication([])
    install(app)
    theme.force(app, False)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, demo.pretend(folder):
        win = Window(scan=False)
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        win.resize(1180, 820)
        win.show()
        page = win.goto("Results", "fps").parts["fps"]

        def wait(ready):
            end = time.monotonic() + 20
            while not ready():
                if time.monotonic() > end:
                    raise TimeoutError("The comparison did not finish")
                app.processEvents()
                time.sleep(0.004)

        wait(lambda: page.allowed == "yes" and page.game.currentData())
        page.scene.setText("Training map, same route")
        for condition in "AABBBA":
            page.cancel, page.pending = threading.Event(), condition
            page.run_now()
            wait(lambda: not page.recording)
        app.processEvents()
        output.parent.mkdir(exist_ok=True)
        if not win.grab().save(str(output)):
            raise RuntimeError("Could not save the comparison preview")
        win.close()


if __name__ == "__main__":
    main()
