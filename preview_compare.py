"""Render the actual Compare view with fictional readings on a clean Windows runner."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import app


def main():
    qt = QApplication([])
    qt.setStyle("Fusion")
    qt.setStyleSheet(app.STYLE)
    with TemporaryDirectory() as tmp, patch.object(app, "SAVED", Path(tmp) / "sample.json"), \
            patch.object(app, "Journal", return_value=app.Journal(Path(tmp) / "history.json")), \
            patch.object(app.Workbench, "refresh"):
        window = app.Workbench()
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.timer.stop()
        window.poll.stop()
        window.resize(1190, 880)
        window.recordings = {
            "A": {"date": "Example · 30 samples", "rows": [[37.4, 53, 68, 215, 0.8, 0.3, 15]] * 30},
            "B": {"date": "Example · 30 samples", "rows": [[32.2, 49, 71, 215, 0.9, 0.3, 16.3]] * 30},
        }
        window.goto("Compare")
        window.show()
        qt.processEvents()
        output = Path("dist/compare.png")
        output.parent.mkdir(exist_ok=True)
        if not window.grab().save(str(output)):
            raise RuntimeError("Could not save the comparison preview")
        window.close()


if __name__ == "__main__":
    main()
