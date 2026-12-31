"""Per-file edit window. A plain list for now; the waveform goes above it later."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from ..core.ranges import Range, format_time, normalize, parse_time

SONG_LENGTH = 90.0  # TV openings and endings nearly always run 1:30


class SkipRow(QWidget):
    def __init__(self, dialog: "EditDialog", skip: Range | None):
        super().__init__()
        self.dialog = dialog
        self.start, self.end = QLineEdit(), QLineEdit()
        for edit, hint, name in ((self.start, "1:30", "Start"), (self.end, "3:00", "End")):
            edit.setPlaceholderText(hint)
            edit.setAccessibleName(name)
            edit.setFixedWidth(100)
            edit.textChanged.connect(dialog.validate)
        self.start.editingFinished.connect(self.fill_end)
        self.note = QLabel()
        remove = QPushButton("Remove")
        remove.setAutoDefault(False)
        remove.clicked.connect(lambda: dialog.remove_row(self))
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        for w in (self.start, QLabel("to"), self.end, self.note):
            row.addWidget(w)
        row.addStretch()
        row.addWidget(remove)
        if skip:
            self.start.setText(format_time(skip[0]))
            self.end.setText(format_time(skip[1]))

    def fill_end(self) -> None:
        """Typing only a start suggests a full-length OP/ED."""
        if self.end.text().strip():
            return
        try:
            start = parse_time(self.start.text())
        except ValueError:
            return
        end = start + SONG_LENGTH
        if self.dialog.duration:
            end = min(end, self.dialog.duration)
        if end > start:
            self.end.setText(format_time(end))
            self.end.selectAll()

    @property
    def blank(self) -> bool:
        return not self.start.text().strip() and not self.end.text().strip()

    def value(self) -> Range:
        start, end = parse_time(self.start.text()), parse_time(self.end.text())
        if end <= start:
            raise ValueError("The end must be after the start")
        if self.dialog.duration and start >= self.dialog.duration:
            raise ValueError("Past the end of the file")
        return start, end


class EditDialog(QDialog):
    def __init__(self, name: str, duration: float, skips: list[Range], parent=None):
        super().__init__(parent)
        self.duration = duration
        self.rows: list[SkipRow] = []
        self.setWindowTitle(f"Edit – {name}")
        self.resize(560, 380)

        title = QLabel(name)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        font = title.font()
        font.setBold(True)
        title.setFont(font)
        length = f" This file is {format_time(round(duration))} long." if duration else ""
        hint = QLabel(
            f"Sections to leave out, such as the OP and ED.{length} "
            "If you only enter a start, the end is filled in 1:30 later."
        )
        hint.setWordWrap(True)

        body = QWidget()
        self.list = QVBoxLayout(body)
        self.list.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)

        add = QPushButton("Add section")
        add.setAutoDefault(False)
        add.clicked.connect(lambda: self.add_row().start.setFocus())
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        for b in self.buttons.buttons():  # Enter in a time box shouldn't close the window
            b.setAutoDefault(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addWidget(scroll, 1)
        layout.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.buttons)

        for skip in skips:
            self.add_row(skip)
        if not skips:
            self.add_row()
        self.rows[0].start.setFocus()
        self.validate()

    def add_row(self, skip: Range | None = None) -> SkipRow:
        row = SkipRow(self, skip)
        self.rows.append(row)
        self.list.insertWidget(self.list.count() - 1, row)
        self.validate()
        return row

    def remove_row(self, row: SkipRow) -> None:
        self.rows.remove(row)
        self.list.removeWidget(row)
        row.hide()
        row.deleteLater()
        self.validate()

    def validate(self) -> None:
        ok = True
        for row in self.rows:
            if row.blank:
                row.note.setText("")
                continue
            try:
                start, end = row.value()
                row.note.setText(f"{format_time(round(end - start, 3))} removed")
            except ValueError as e:
                ok = False
                message = str(e)
                incomplete = not row.start.text().strip() or not row.end.text().strip()
                if incomplete:
                    message = "Needs a start and an end"
                elif message.startswith("Not a time"):
                    message = "Use a time like 1:30"
                row.note.setText(message)
        if hasattr(self, "buttons"):
            self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(ok)

    def skips(self) -> list[Range]:
        return normalize([row.value() for row in self.rows if not row.blank])
