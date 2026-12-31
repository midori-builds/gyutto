from __future__ import annotations

import sys


def main() -> None:
    from PySide6.QtWidgets import QApplication

    from .main_window import MainWindow
    from .theme import app_icon

    app = QApplication(sys.argv)
    app.setApplicationName("Gyutto")
    app.setApplicationDisplayName("Gyutto")
    app.setDesktopFileName("gyutto")
    app.setWindowIcon(app_icon())
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
