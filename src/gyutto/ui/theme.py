"""Colors, icons and the style sheet. Follows the system's light or dark mode."""

from __future__ import annotations

import weakref
from importlib.resources import files

import shiboken6
from PySide6.QtCore import QByteArray, QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

ACCENTS = {
    "Indigo": "#5661E8", "Blue": "#2F86EB", "Teal": "#149C9C", "Green": "#1D9E75",
    "Amber": "#E09B1A", "Coral": "#E8694A", "Pink": "#DE5590", "Violet": "#9157DB",
}
DEFAULT_ACCENT = ACCENTS["Indigo"]

LIGHT = dict(window="#F6F6F8", panel="#FFFFFF", line="#E2E3E8", hover="#EDEEF2", field="#FFFFFF",
             text="#1D1F24", muted="#676C78", faint="#A9ADB8", danger="#C4372F")
DARK = dict(window="#17181B", panel="#1F2125", line="#33363D", hover="#2B2E34", field="#26292E",
            text="#ECEDEF", muted="#9DA2AD", faint="#646A76", danger="#F0827A")

STYLE = """
* {{ outline: none; }}
QMainWindow, QDialog {{ background: {window}; }}
QToolTip {{ background: {panel}; color: {text}; border: 1px solid {line}; padding: 4px; }}
QLabel {{ background: transparent; }}
QLabel[role="muted"] {{ color: {muted}; }}
QLabel[role="danger"] {{ color: {danger}; }}
#panel {{ background: {panel}; border: none; }}
#header {{ background: {panel}; border: none; border-bottom: 1px solid {line}; }}
#sidebar {{ background: {window}; border: none; border-left: 1px solid {line}; }}
#row {{ background: {panel}; border: none; border-bottom: 1px solid {line}; }}
#line {{ background: {line}; border: none; }}
#drop {{ background: transparent; border: 2px dashed {faint}; border-radius: 14px; }}
#drop[over="true"] {{ border-color: {accent}; }}
QScrollArea {{ background: transparent; border: none; }}
#boxed {{ background: {panel}; border: 1px solid {line}; border-radius: 8px; }}

QPushButton, QToolButton {{
    background: {field}; color: {text}; border: 1px solid {line}; border-radius: 7px; padding: 5px 11px;
}}
QPushButton:hover, QToolButton:hover {{ background: {hover}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {accent}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {faint}; background: transparent; }}
QToolButton::menu-indicator {{ image: none; }}
QToolButton[flat="true"] {{ background: transparent; border: 1px solid transparent; padding: 5px; }}
QToolButton[flat="true"]:hover {{ background: {hover}; }}
QToolButton[flat="true"]:focus {{ border-color: {accent}; }}
QToolButton[chip="true"] {{
    background: transparent; border: 1px solid transparent; color: {muted}; padding: 2px 5px;
}}
QToolButton[chip="true"]:hover {{ background: {hover}; color: {text}; }}
QToolButton[chip="true"]:focus {{ border-color: {accent}; }}
QPushButton[primary="true"] {{
    background: {accent}; color: {on_accent}; border: 1px solid {accent}; font-weight: 600; padding: 8px 16px;
}}
QPushButton[primary="true"]:hover {{ background: {accent_hover}; }}
QPushButton[primary="true"]:focus {{ border-color: {text}; }}
QPushButton[primary="true"]:disabled {{ background: {hover}; color: {faint}; border-color: {hover}; }}

QLineEdit, QDoubleSpinBox {{
    background: {field}; color: {text}; border: 1px solid {line}; border-radius: 6px; padding: 4px 7px;
    selection-background-color: {accent}; selection-color: {on_accent};
}}
QLineEdit:focus, QDoubleSpinBox:focus {{ border-color: {accent}; }}
QMenu {{ background: {panel}; color: {text}; border: 1px solid {line}; padding: 5px; }}
QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 5px; }}
QMenu::item:selected {{ background: {hover}; }}
QMenu::item:disabled {{ color: {faint}; }}
QMenu::icon {{ padding-left: 8px; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 5px 4px; }}
QScrollBar {{ background: transparent; border: none; }}
QScrollBar:vertical {{ width: 10px; }}
QScrollBar:horizontal {{ height: 10px; }}
QScrollBar::handle {{ background: {faint}; border-radius: 3px; margin: 2px; }}
QScrollBar::handle:vertical {{ min-height: 30px; }}
QScrollBar::handle:horizontal {{ min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""


def data(name: str) -> bytes:
    return files("gyutto").joinpath("data", *name.split("/")).read_bytes()


def app_icon() -> QIcon:
    return QIcon(_render(data("icon.svg"), 512))


def _render(svg: bytes, size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg)).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def swatch(color: str) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(4, 4, 56, 56)
    painter.end()
    return QIcon(pixmap)


class Theme(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.accent = QColor(DEFAULT_ACCENT)
        self.colors = dict(LIGHT, accent=DEFAULT_ACCENT, accent_hover=DEFAULT_ACCENT, on_accent="#FFFFFF")
        self._icons: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
        self._following = False

    def __getitem__(self, name: str) -> QColor:
        return QColor(self.colors[name])

    def apply(self, accent: str | None = None) -> None:
        app = QGuiApplication.instance()
        if accent and QColor(accent).isValid():
            self.accent = QColor(accent)
        hints = app.styleHints()
        if not self._following:
            self._following = True
            app.setStyle("Fusion")  # the native styles ignore much of the style sheet
            hints.colorSchemeChanged.connect(lambda _: self.apply())
        self.colors = dict(DARK if hints.colorScheme() == Qt.ColorScheme.Dark else LIGHT)
        r, g, b, _ = self.accent.getRgbF()
        bright = 0.299 * r + 0.587 * g + 0.114 * b > 0.62
        self.colors.update(
            accent=self.accent.name(), on_accent="#1D1F24" if bright else "#FFFFFF",
            accent_hover=(self.accent.darker(108) if bright else self.accent.lighter(110)).name())

        palette, role = QPalette(), QPalette.ColorRole
        for r, name in ((role.Window, "window"), (role.Base, "panel"), (role.AlternateBase, "hover"),
                        (role.Button, "field"), (role.WindowText, "text"), (role.Text, "text"),
                        (role.ButtonText, "text"), (role.ToolTipBase, "panel"), (role.ToolTipText, "text"),
                        (role.PlaceholderText, "faint"), (role.Highlight, "accent"),
                        (role.HighlightedText, "on_accent"), (role.Link, "accent")):
            palette.setColor(r, self[name])
        for r in (role.WindowText, role.Text, role.ButtonText):
            palette.setColor(QPalette.ColorGroup.Disabled, r, self["faint"])
        app.setPalette(palette)
        app.setStyleSheet(STYLE.format(**self.colors))
        for widget, (name, color) in list(self._icons.items()):
            if shiboken6.isValid(widget):
                widget.setIcon(self.icon(name, color))
        self.changed.emit()

    def pixmap(self, name: str, color: str = "text", size: int = 64) -> QPixmap:
        svg = data(f"icons/{name}.svg").replace(b"currentColor", self.colors[color].encode())
        return _render(svg, size)

    def icon(self, name: str, color: str = "text") -> QIcon:
        icon = QIcon(self.pixmap(name, color))
        icon.addPixmap(self.pixmap(name, "faint"), QIcon.Mode.Disabled)
        return icon

    def set_icon(self, button, name: str, color: str = "text") -> None:
        """Give a button an icon that's redrawn whenever the theme changes."""
        self._icons[button] = (name, color)
        button.setIcon(self.icon(name, color))


theme = Theme()
