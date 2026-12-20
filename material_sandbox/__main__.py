"""Launch the Material Sandbox desktop application."""

import sys

from PySide6.QtWidgets import QApplication

from .materials import load_materials
from .ui import MATERIALS_PATH, MainWindow


def main() -> int:
    """Start the Qt application and show its main window."""
    app = QApplication(sys.argv)
    window = MainWindow(load_materials(MATERIALS_PATH))
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
