"""Small shared widgets."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QCheckBox, QFrame, QLabel, QMenu, QPushButton, QSizePolicy, QToolButton, QWidget

from ..core.ranges import Range
from .theme import theme


def muted(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "muted")
    return label


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("line")
    line.setFixedHeight(1)
    return line


def button(text: str, action: Callable[[], None], tip: str = "", icon: str = "", primary: bool = False) -> QPushButton:
    b = QPushButton(f" {text}" if icon else text)  # Qt sets icons tight against the text
    b.setAutoDefault(False)  # Enter in a time box shouldn't press anything
    b.setToolTip(tip)
    b.clicked.connect(lambda: action())
    if primary:
        b.setProperty("primary", True)
    if icon:
        theme.set_icon(b, icon, "on_accent" if primary else "text")
    return b


def icon_button(icon: str, tip: str, action: Callable[[], None] | None = None, color: str = "muted") -> QToolButton:
    b = QToolButton()
    b.setProperty("flat", True)
    b.setIconSize(QSize(17, 17))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    theme.set_icon(b, icon, color)
    if action:
        b.clicked.connect(lambda: action())
    return b


class Choice(QToolButton):
    """A dropdown that looks like a plain button, or like quiet text as a chip."""

    chosen = Signal(object)

    def __init__(self, icon: str = "", chip: bool = False, name: str = ""):
        super().__init__()
        self.items: list[tuple[str, object, bool]] = []
        self.value: object = None
        self.setAccessibleName(name)
        self.setProperty("chip", chip)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(14, 14))
        if icon:
            theme.set_icon(self, icon, "muted")
        else:  # a chevron after the text
            theme.set_icon(self, "chevron-down", "muted")
            self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.menu_ = QMenu(self)
        self.menu_.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.setMenu(self.menu_)

    def set_items(self, items: list[tuple[str, object, bool]], value: object) -> None:
        self.items = items
        self.menu_.clear()
        for text, item, enabled in items:
            action = self.menu_.addAction(text.replace("&", "&&"))
            action.setEnabled(enabled)
            action.triggered.connect(lambda _=False, v=item: self.pick(v))
        self.set_value(value)

    def set_value(self, value: object) -> None:
        self.value = value
        text = next((t for t, v, _ in self.items if v == value), "")
        self.setToolTip(text)
        self.setText((text if len(text) <= 34 else text[:20] + "…" + text[-12:]).replace("&", "&&"))

    def pick(self, value: object) -> None:
        if value != self.value:
            self.set_value(value)
            self.chosen.emit(value)


class Toggle(QCheckBox):
    """An on/off switch."""

    def __init__(self, name: str):
        super().__init__()
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(38, 22)
        theme.changed.connect(self.update)

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(theme["text"] if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(theme["accent"] if self.isChecked() else theme["faint"])
        p.drawRoundedRect(QRectF(1, 1, 36, 20), 10, 10)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme["on_accent"] if self.isChecked() else theme["panel"])
        p.drawEllipse(QRectF(19 if self.isChecked() else 3, 3, 16, 16))


class Elided(QLabel):
    """One line of text, shortened in the middle to fit."""

    def __init__(self, text: str):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, self.width())
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class Strip(QWidget):
    """A file at a glance: progress while it runs, then which parts were kept."""

    def __init__(self):
        super().__init__()
        self.keep: list[Range] = []
        self.length = 1.0
        self.progress: float | None = None
        self.setFixedHeight(16)
        theme.changed.connect(self.update)

    def show_progress(self, fraction: float) -> None:
        self.progress = fraction
        self.update()

    def show_kept(self, keep: list[Range], length: float) -> None:
        self.keep, self.length, self.progress = keep, max(length, 0.1), None
        self.update()

    def paintEvent(self, _event) -> None:
        from PySide6.QtGui import QPainterPath

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0, 0, w, h), 4, 4)
        p.setClipPath(shape)
        p.fillRect(self.rect(), theme["hover"])
        if self.progress is not None:
            p.fillRect(QRectF(0, 0, w * self.progress, h), theme["accent"])
            return
        for start, end in self.keep:
            p.fillRect(QRectF(start / self.length * w, 0, (end - start) / self.length * w, h), theme["accent"])
