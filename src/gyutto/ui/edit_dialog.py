"""Per-file edit window."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QScrollArea, QScrollBar, QVBoxLayout, QWidget,
)

from ..core import media, pipeline
from ..core.edits import CUT, KEEP, Edit, Session, Trim
from ..core.playback import Player, Preview
from ..core.ranges import Range, format_time, parse_time, pauses
from .theme import theme
from .waveform import Waveform
from .widgets import Choice, Toggle, button, icon_button, muted
from .worker import explain

SONG_LENGTH = 90.0  # TV openings and endings nearly always run 1:30


def show_time(seconds: float) -> str:
    return format_time(round(seconds, 2))


class Reader(QThread):
    """Loads the waveform first, then finds the speech."""

    audio = Signal(object)
    speech = Signal(object, bool)
    failed = Signal(str)

    def __init__(self, job: pipeline.Job, settings: pipeline.Settings):
        super().__init__()
        self.job, self.settings = job, settings
        self._stop = threading.Event()

    def check(self) -> None:
        if self._stop.is_set():
            raise media.Cancelled

    def run(self) -> None:
        try:
            self.audio.emit(Preview(self.job.original(), self.check))
            self.speech.emit(*pipeline.preview(self.job, self.settings, self.check))
        except media.Cancelled:
            pass
        except Exception as e:
            self.failed.emit(explain(e))

    def stop(self) -> None:
        self._stop.set()
        self.wait()


def time_box(name: str, hint: str = "") -> QLineEdit:
    box = QLineEdit()
    box.setFixedWidth(95)
    box.setAccessibleName(name)
    box.setPlaceholderText(hint)
    return box


class EditRow(QWidget):
    def __init__(self, dialog: EditDialog):
        super().__init__()
        self.dialog = dialog
        self.edit = Edit(0, 0)
        self.kind, self.note = QLabel(), muted()
        self.kind.setFixedWidth(45)
        self.start, self.end = time_box("Start"), time_box("End")
        for box in (self.start, self.end):
            box.editingFinished.connect(self.commit)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 0, 4, 0)
        for w in (self.kind, self.start, muted("to"), self.end, self.note):
            row.addWidget(w)
        row.addStretch()
        row.addWidget(icon_button("locate", "Show on the waveform", lambda: dialog.show_edit(self.edit)))
        row.addWidget(icon_button("x", "Remove this change", lambda: dialog.remove_edit(self.edit)))

    def show_edit(self, edit: Edit) -> None:
        self.edit = edit
        self.kind.setText("Cut" if edit.kind == CUT else "Keep")
        self.start.setText(show_time(edit.start))
        self.end.setText(show_time(edit.end))
        source = ", from chapters" if edit.origin == "chapter" else ""
        self.note.setText(f"{format_time(round(edit.end - edit.start))} long{source}")

    def commit(self) -> None:
        if (self.start.text(), self.end.text()) == (show_time(self.edit.start), show_time(self.edit.end)):
            return
        times = self.dialog.read_times(self.start, self.end)
        if times:
            self.dialog.session.change(self.edit, *times)
            self.dialog.refresh()
        else:
            self.show_edit(self.edit)


class EditDialog(QDialog):
    def __init__(self, job: pipeline.Job, settings: pipeline.Settings, parent=None):
        super().__init__(parent)
        self.job, self.settings = job, settings
        self.session = Session(job.edits, job.trim)
        self.duration = job.info.duration
        self.preview: Preview | None = None
        self.player: Player | None = None
        self.detected = self.estimate = False
        self.rows: list[EditRow] = []
        self.setWindowTitle(f"Edit – {job.path.name}")
        self.resize(1080, 660)

        self.wave = Waveform(self.session)
        self.wave.message = "Reading audio…"
        self.wave.set_duration(self.duration or 1)
        self.wave.selected.connect(self.show_selection)
        self.wave.sought.connect(self.seek)
        self.wave.edited.connect(self.refresh)
        self.wave.scrolled.connect(self.sync_scrollbar)
        self.scroll = QScrollBar(Qt.Orientation.Horizontal)
        self.scroll.valueChanged.connect(lambda v: self.wave.look(v / 100, self.wave.span))

        self.play_button = button("Play", self.toggle_play, "Space", "play", primary=True)
        self.play_button.setEnabled(False)
        self.play_button.setMinimumWidth(96)
        self.only_kept = Toggle("Only highlighted parts")
        self.only_kept.setChecked(True)
        self.only_kept.setToolTip("Skips everything that will be cut. Music isn't removed here.")
        self.only_kept.toggled.connect(self.sync_player)
        self.clock = QLabel(format_time(0))
        self.clock.setMinimumWidth(70)
        self.selection_label = muted()
        self.cut_button = button("Cut", lambda: self.mark(CUT), "C or Delete", "scissors")
        self.keep_button = button("Keep", lambda: self.mark(KEEP), "K", "check")
        self.undo_button = icon_button("undo-2", "Undo", self.undo)
        self.redo_button = icon_button("redo-2", "Redo", self.redo)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        for w in (self.play_button, self.clock, self.only_kept, QLabel("Only highlighted parts")):
            tools.addWidget(w)
        tools.addStretch()
        for w in (self.selection_label, self.cut_button, self.keep_button):
            tools.addWidget(w)
        tools.addStretch()
        for w in (self.undo_button, self.redo_button,
                  icon_button("zoom-out", "Zoom out", lambda: self.wave.zoom(0.5)),
                  icon_button("zoom-in", "Zoom in", lambda: self.wave.zoom(2)),
                  icon_button("maximize-2", "Show the whole file", self.wave.fit)):
            tools.addWidget(w)

        self.trim_start, self.trim_end = time_box("File start"), time_box("File end")
        for box in (self.trim_start, self.trim_end):
            box.editingFinished.connect(self.commit_trim)
        self.new_kind = Choice(name="Cut or keep")
        self.new_kind.set_items([("Cut", CUT, True), ("Keep", KEEP, True)], CUT)
        self.new_start, self.new_end = time_box("New start", "1:30"), time_box("New end", "3:00")
        self.new_start.editingFinished.connect(self.fill_end)
        self.new_start.setToolTip("If you only enter a start, the end is filled in 1:30 later")
        self.new_end.returnPressed.connect(self.add_typed)
        entry = QHBoxLayout()
        for w in (QLabel("Use audio from"), self.trim_start, muted("to"), self.trim_end):
            entry.addWidget(w)
        entry.addStretch()
        for w in (QLabel("Add by time"), self.new_kind, self.new_start, muted("to"), self.new_end,
                  button("Add", self.add_typed, icon="plus")):
            entry.addWidget(w)

        body = QWidget()
        body.setObjectName("panel")
        self.list = QVBoxLayout(body)
        self.empty = muted("No changes yet. Highlighted parts are kept. "
                            "Drag across the waveform, then choose Cut or Keep.")
        self.empty.setWordWrap(True)
        self.list.addWidget(self.empty)
        self.list.addStretch()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(body)
        boxed = QFrame()
        boxed.setObjectName("boxed")
        boxed.setMinimumHeight(120)
        inside = QVBoxLayout(boxed)
        inside.setContentsMargins(6, 6, 6, 6)
        inside.addWidget(area)

        self.status = muted()
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(button("Cancel", self.reject))
        bottom.addWidget(button("Save", self.save, primary=True))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(self.wave, 3)
        layout.addWidget(self.scroll)
        layout.addLayout(tools)
        layout.addLayout(entry)
        layout.addWidget(boxed, 2)
        layout.addLayout(bottom)

        # Text boxes take these keys first, so typing never triggers them
        for keys, action in ((Qt.Key.Key_Space, self.toggle_play), (Qt.Key.Key_C, lambda: self.mark(CUT)),
                             (Qt.Key.Key_Delete, lambda: self.mark(CUT)),
                             (Qt.Key.Key_Backspace, lambda: self.mark(CUT)),
                             (Qt.Key.Key_K, lambda: self.mark(KEEP)),
                             (QKeySequence.StandardKey.Undo, self.undo),
                             (QKeySequence.StandardKey.Redo, self.redo)):
            QShortcut(QKeySequence(keys), self, action)

        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.tick)
        self.reader = Reader(job, settings)
        self.reader.audio.connect(self.audio_ready)
        self.reader.speech.connect(self.speech_ready)
        self.reader.failed.connect(self.read_failed)
        self.reader.start()
        self.wave.setFocus()
        self.show_selection()
        self.sync_scrollbar()
        self.refresh()

    # --- loading ------------------------------------------------------------

    def audio_ready(self, preview: Preview) -> None:
        self.preview = self.wave.preview = preview
        self.player = Player(preview)
        if not self.duration:
            self.duration = preview.duration
            self.wave.set_duration(self.duration)
        self.wave.message = ""
        self.play_button.setEnabled(True)
        self.refresh()

    def speech_ready(self, base: list[Range], estimate: bool) -> None:
        self.session.base = base
        self.detected, self.estimate = True, estimate
        self.refresh()

    def read_failed(self, message: str) -> None:
        self.wave.message = message if not self.preview else ""
        self.refresh()
        self.status.setText(message)

    # --- editing ------------------------------------------------------------

    def refresh(self) -> None:
        """Bring everything on screen in line with the session."""
        edits, trim = self.session.edits, self.session.trim
        while len(self.rows) > len(edits):
            row = self.rows.pop()
            self.list.removeWidget(row)
            row.hide()
            row.deleteLater()
        while len(self.rows) < len(edits):
            row = EditRow(self)
            self.rows.append(row)
            self.list.insertWidget(self.list.count() - 1, row)
        for row, edit in zip(self.rows, edits):
            row.show_edit(edit)
        self.empty.setVisible(not edits)
        self.trim_start.setText(show_time(trim.start))
        self.trim_end.setText(show_time(self.duration if trim.end is None else trim.end))
        self.undo_button.setEnabled(self.session.can_undo)
        self.redo_button.setEnabled(self.session.can_redo)
        self.sync_player()
        self.wave.update()
        if not self.detected:
            self.status.setText("Finding speech…" if self.preview else "")
            return
        keep = self.session.keep
        length = sum(e - s for s, e in keep) + sum(pauses(keep, self.settings.pause))
        text = f"Result: about {format_time(round(length))} of {format_time(round(self.duration))}"
        if self.estimate:
            text += ". Highlights may shift a little once the music has been removed."
        self.status.setText(text)

    def show_selection(self) -> None:
        chosen = self.wave.selection
        for b in (self.cut_button, self.keep_button):
            b.setEnabled(bool(chosen))
        self.selection_label.setText(
            f"{show_time(chosen[0])} to {show_time(chosen[1])}" if chosen else "Nothing selected")

    def mark(self, kind: str) -> None:
        if self.wave.selection:
            self.session.mark(*self.wave.selection, kind)
            self.wave.select(None)
            self.refresh()

    def remove_edit(self, edit: Edit) -> None:
        self.session.clear(edit.start, edit.end)
        self.refresh()

    def show_edit(self, edit: Edit) -> None:
        self.wave.reveal(edit.start, edit.end)
        self.wave.select((edit.start, edit.end))
        self.seek(edit.start)

    def undo(self) -> None:
        self.session.undo()
        self.refresh()

    def redo(self) -> None:
        self.session.redo()
        self.refresh()

    def read_times(self, start: QLineEdit, end: QLineEdit) -> Range | None:
        """Two typed times, or None after saying what's wrong with them."""
        try:
            a, b = parse_time(start.text()), parse_time(end.text())
        except ValueError:
            self.status.setText("Use times like 1:30")
            return None
        if self.duration:
            b = min(b, self.duration)
        if b <= a:
            self.status.setText("The end must be after the start, and inside the file")
            return None
        return a, b

    def fill_end(self) -> None:
        """Typing only a start suggests a full-length OP/ED."""
        if self.new_end.text().strip():
            return
        try:
            end = parse_time(self.new_start.text()) + SONG_LENGTH
        except ValueError:
            return
        self.new_end.setText(show_time(min(end, self.duration) if self.duration else end))
        self.new_end.selectAll()

    def add_typed(self) -> bool:
        self.fill_end()
        times = self.read_times(self.new_start, self.new_end)
        if not times:
            return False
        self.session.mark(*times, self.new_kind.value)
        self.new_start.clear()
        self.new_end.clear()
        self.refresh()
        return True

    def commit_trim(self) -> None:
        trim = self.session.trim
        shown = show_time(trim.start), show_time(self.duration if trim.end is None else trim.end)
        if (self.trim_start.text(), self.trim_end.text()) == shown:
            return
        if times := self.read_times(self.trim_start, self.trim_end):
            at_end = times[1] >= round(self.duration, 2) - 0.01
            self.session.set_trim(Trim(times[0], None if at_end else times[1]))
            self.refresh()
        else:
            self.trim_start.setText(shown[0])
            self.trim_end.setText(shown[1])

    # --- playback -----------------------------------------------------------

    def sync_player(self) -> None:
        if self.player:
            self.player.cursor.only_kept = self.only_kept.isChecked()
            self.player.cursor.set_keep(self.session.keep, self.settings.pause)

    def seek(self, time: float) -> None:
        if self.player:
            self.player.cursor.seek(time)
        self.wave.set_playhead(time)
        self.clock.setText(format_time(int(time)))

    def toggle_play(self) -> None:
        if not self.player:
            return
        if self.player.playing:
            self.stop_playing()
            return
        try:
            self.player.play()
        except OSError:
            self.status.setText("Couldn't open an audio output to play this")
            return
        self.play_button.setText(" Pause")
        theme.set_icon(self.play_button, "pause", "on_accent")
        self.timer.start()

    def stop_playing(self) -> None:
        self.timer.stop()
        if self.player:
            self.player.stop()
        self.play_button.setText(" Play")
        theme.set_icon(self.play_button, "play", "on_accent")

    def tick(self) -> None:
        time = self.player.cursor.position / self.preview.pcm.size * self.preview.duration
        self.wave.set_playhead(time, follow=True)
        self.clock.setText(format_time(int(time)))
        if not self.player.playing:
            self.stop_playing()

    def sync_scrollbar(self) -> None:
        self.scroll.blockSignals(True)
        self.scroll.setRange(0, int((self.wave.duration - self.wave.span) * 100))
        self.scroll.setPageStep(max(1, int(self.wave.span * 100)))
        self.scroll.setSingleStep(max(1, int(self.wave.span * 10)))
        self.scroll.setValue(int(self.wave.start * 100))
        self.scroll.blockSignals(False)

    # --- closing ------------------------------------------------------------

    def save(self) -> None:
        if self.new_start.text().strip() and not self.add_typed():
            return  # don't silently drop something half typed
        self.accept()

    def reject(self) -> None:
        if self.session.changed and QMessageBox.question(
            self, "Discard changes?", "Close without saving your changes to this file?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Discard:
            return
        super().reject()

    def done(self, result: int) -> None:
        self.stop_playing()
        self.reader.stop()
        self.wave.preview = None
        if self.player:
            self.player.cursor.pcm = None
        if self.preview:
            self.preview.close()
        super().done(result)
