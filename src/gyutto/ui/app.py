from __future__ import annotations

import sys


def main() -> None:
    from PySide6.QtWidgets import QApplication

    from .main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Gyutto")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
