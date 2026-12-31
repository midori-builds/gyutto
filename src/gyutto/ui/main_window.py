from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QMainWindow, QProgressBar, QPushButton,
    QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core import media, store, subs
from ..core.edits import Trim
from ..core.pipeline import Job, Settings, collect
from ..core.ranges import format_time
from .edit_dialog import EditDialog
from .worker import Loader, Runner

FILE, TRACK, SOURCE, EDIT, STATUS = range(5)
SENSITIVITY = {"Low (less noise)": 0.7, "Normal": 0.5, "High (catch quiet lines)": 0.3}


def padded(widget: QWidget) -> QWidget:
    """Table cells stretch their widget edge to edge; leave some air around it."""
    cell = QWidget()
    box = QHBoxLayout(cell)
    box.setContentsMargins(4, 4, 4, 4)
    box.addWidget(widget)
    return cell


class Row:
    """The widgets for one job. state: loading, waiting, running, done or failed."""

    def __init__(self, job: Job):
        self.job = job
        self.state = "loading"
        self.item = QTableWidgetItem(job.path.name)
        self.item.setToolTip(str(job.path))
        self.track, self.source = QComboBox(), QComboBox()
        self.edit = QPushButton("Edit")
        self.label, self.bar = QLabel("Reading…"), QProgressBar()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setContentsMargins(8, 0, 8, 0)
        self.status = QStackedWidget()
        self.status.addWidget(self.label)
        self.status.addWidget(self.bar)
        for combo in (self.track, self.source):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            combo.wheelEvent = lambda e: e.ignore()  # scrolling the list mustn't change choices
        self.enable(False)

    def enable(self, on: bool) -> None:
        for w in (self.track, self.source, self.edit):
            w.setEnabled(on)

    def set_state(self, state: str, text: str = "") -> None:
        self.state = state
        self.enable(state in ("waiting", "done", "failed") and self.job.info is not None)
        self.label.setText(text)
        self.label.setToolTip(text)
        self.status.setCurrentWidget(self.bar if state == "running" else self.label)

    def show_edits(self) -> None:
        n = len(self.job.edits) + (self.job.trim != Trim())
        self.edit.setText(f"Edit ({n} change{'s' * (n != 1)})" if n else "Edit")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Gyutto")
        self.resize(1080, 620)
        self.setAcceptDrops(True)
        self.rows: list[Row] = []
        self.runner: Runner | None = None
        self.stopping = False
        self.prefs = QSettings("Gyutto", "Gyutto")
        self.loader = Loader()
        self.loader.loaded.connect(self.on_loaded)
        self.loader.start()

        add_files = QPushButton("Add files…")
        add_files.clicked.connect(self.pick_files)
        add_folder = QPushButton("Add folder…")
        add_folder.clicked.connect(self.pick_folder)
        self.remove_button = QPushButton("Remove selected")
        self.remove_button.clicked.connect(self.remove_selected)
        self.clear_button = QPushButton("Clear finished")
        self.clear_button.clicked.connect(self.clear_finished)
        top = QHBoxLayout()
        top.addWidget(add_files)
        top.addWidget(add_folder)
        top.addStretch()
        top.addWidget(self.remove_button)
        top.addWidget(self.clear_button)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["File", "Audio track", "Cut using", "Edits", "Status"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(FILE, QHeaderView.ResizeMode.Stretch)
        for col, width in ((TRACK, 150), (SOURCE, 200), (EDIT, 130), (STATUS, 210)):
            self.table.setColumnWidth(col, width)
        self.table.itemSelectionChanged.connect(self.refresh)
        self.table.cellDoubleClicked.connect(self.open_output)
        for key in (QKeySequence.StandardKey.Delete, QKeySequence(Qt.Key.Key_Backspace)):
            QShortcut(QKeySequence(key), self.table, self.remove_selected,
                      context=Qt.ShortcutContext.WidgetShortcut)

        empty = QLabel("Drop videos, audio files or folders here")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = empty.font()
        font.setPointSizeF(font.pointSizeF() * 1.4)
        empty.setFont(font)
        self.stack = QStackedWidget()
        self.stack.addWidget(empty)
        self.stack.addWidget(self.table)

        self.message = QLabel()
        self.start = QPushButton("Start")
        self.start.setMinimumWidth(130)
        self.start.clicked.connect(self.start_or_cancel)
        bottom = QHBoxLayout()
        bottom.addWidget(self.message, 1)
        bottom.addWidget(self.start)

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addLayout(top)
        layout.addWidget(self.stack, 1)
        layout.addLayout(self.build_settings())
        layout.addLayout(bottom)
        root = QWidget()
        root.setLayout(layout)
        self.setCentralWidget(root)
        self.refresh()

    # --- settings -----------------------------------------------------------

    def build_settings(self) -> QHBoxLayout:
        d = Settings()

        def seconds(key: str, default: float, tip: str) -> QDoubleSpinBox:
            box = QDoubleSpinBox()
            box.setRange(0, 5)
            box.setSingleStep(0.05)
            box.setSuffix(" s")
            box.setToolTip(tip)
            box.setValue(float(self.prefs.value(key, default)))
            box.valueChanged.connect(self.settings_changed)
            return box

        self.format = QComboBox()
        self.format.addItems(list(media.FORMATS))
        self.format.setCurrentText(str(self.prefs.value("format", d.format)))
        self.sensitivity = QComboBox()
        self.sensitivity.addItems(list(SENSITIVITY))
        self.sensitivity.setCurrentText(str(self.prefs.value("sensitivity", "Normal")))
        for combo in (self.format, self.sensitivity):
            combo.currentTextChanged.connect(self.settings_changed)
        self.padding = seconds("padding", d.padding, "Extra audio kept before and after each line")
        self.join = seconds("join_gap", d.join_gap, "Lines closer together than this are kept as one")
        self.pause = seconds("pause", d.pause, "Silence left where something was cut")

        self.remove_music = QCheckBox("Remove music")
        self.remove_music.setToolTip(
            "Removes background music, but not singing. Some sound effects may go too.\n"
            "Slower, and downloads a 64 MB model the first time.")
        self.remove_music.setChecked(self.prefs.value("remove_music", False, type=bool))
        self.remove_music.toggled.connect(self.settings_changed)

        self.output_dir = str(self.prefs.value("output_dir", ""))
        self.folder_label = QLabel()
        self.folder_label.setTextFormat(Qt.TextFormat.PlainText)
        choose = QPushButton("Choose…")
        choose.clicked.connect(self.pick_output)
        self.reset_folder = QPushButton("Reset")
        self.reset_folder.clicked.connect(lambda: self.set_output(""))
        folder = QHBoxLayout()
        folder.addWidget(self.folder_label, 1)
        folder.addWidget(choose)
        folder.addWidget(self.reset_folder)
        self.show_folder()

        left, middle, right = QFormLayout(), QFormLayout(), QFormLayout()
        left.addRow("Format", self.format)
        left.addRow("Save to", folder)
        middle.addRow("Padding around speech", self.padding)
        middle.addRow("Join lines closer than", self.join)
        right.addRow("Pause between lines", self.pause)
        right.addRow("Speech sensitivity", self.sensitivity)
        middle.addRow(self.remove_music)
        box = QHBoxLayout()
        box.setSpacing(28)
        box.addLayout(left, 1)
        box.addLayout(middle)
        box.addLayout(right)
        return box

    def settings(self) -> Settings:
        return Settings(
            self.format.currentText(), self.output_dir, self.padding.value(),
            self.join.value(), self.pause.value(), SENSITIVITY[self.sensitivity.currentText()],
            self.remove_music.isChecked(),
        )

    def settings_changed(self) -> None:
        for key, value in (
            ("format", self.format.currentText()), ("sensitivity", self.sensitivity.currentText()),
            ("padding", self.padding.value()), ("join_gap", self.join.value()),
            ("pause", self.pause.value()), ("output_dir", self.output_dir),
            ("remove_music", self.remove_music.isChecked()),
        ):
            self.prefs.setValue(key, value)
        for row in self.rows:
            if row.state == "done":
                row.set_state("waiting", "Settings changed")
        self.refresh()

    def pick_output(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, "Save condensed files to", self.output_dir):
            self.set_output(folder)

    def set_output(self, folder: str) -> None:
        self.output_dir = folder
        self.show_folder()
        self.settings_changed()

    def show_folder(self) -> None:
        self.folder_label.setText(Path(self.output_dir).name or self.output_dir if self.output_dir
                                  else "Next to the original")
        self.folder_label.setToolTip(self.output_dir)
        self.reset_folder.setVisible(bool(self.output_dir))

    # --- adding and removing ------------------------------------------------

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        self.add_paths([Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()])
        event.acceptProposedAction()

    def pick_files(self) -> None:
        patterns = " ".join(f"*{e}" for e in sorted(media.MEDIA_EXTS))
        names, _ = QFileDialog.getOpenFileNames(self, "Add files", "", f"Video and audio ({patterns})")
        self.add_paths([Path(n) for n in names])

    def pick_folder(self) -> None:
        if name := QFileDialog.getExistingDirectory(self, "Add folder"):
            self.add_paths([Path(name)])

    def add_paths(self, paths: list[Path]) -> None:
        if not paths:
            return
        known = {row.job.path for row in self.rows}
        found = collect(paths)
        for path in found:
            if path not in known:
                self.add_row(Row(Job(path)))
        self.refresh()
        if not found:
            self.message.setText("No video or audio files found there")

    def add_row(self, row: Row) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, FILE, row.item)
        self.table.setCellWidget(r, TRACK, padded(row.track))
        self.table.setCellWidget(r, SOURCE, padded(row.source))
        self.table.setCellWidget(r, EDIT, padded(row.edit))
        self.table.setCellWidget(r, STATUS, padded(row.status))
        self.rows.append(row)
        row.track.activated.connect(lambda _: self.track_chosen(row))
        row.source.activated.connect(lambda _: self.source_chosen(row))
        row.edit.clicked.connect(lambda: self.edit_row(row))
        self.loader.jobs.put(row.job)

    def row_for(self, job: Job) -> Row | None:
        return next((r for r in self.rows if r.job is job), None)

    def on_loaded(self, job: Job, error: str) -> None:
        if not (row := self.row_for(job)):
            return
        if error:
            row.set_state("failed", error)
        else:
            for t in job.info.audio:
                row.track.addItem(t.label, t.index)
            row.track.setCurrentIndex(job.audio_track)
            self.fill_sources(row)
            row.show_edits()
            row.set_state("waiting", "Waiting")
        self.refresh()

    def remove_rows(self, rows: list[Row]) -> None:
        for row in rows:
            if row.state != "running":
                i = self.rows.index(row)
                self.table.removeRow(i)
                row.job.forget_audio()
                del self.rows[i]
        self.refresh()

    def remove_selected(self) -> None:
        picked = {i.row() for i in self.table.selectionModel().selectedRows()}
        self.remove_rows([self.rows[i] for i in picked])

    def clear_finished(self) -> None:
        self.remove_rows([r for r in self.rows if r.state == "done"])

    # --- per-file choices ---------------------------------------------------

    def fill_sources(self, row: Row) -> None:
        job, combo = row.job, row.source
        combo.clear()
        combo.addItem("Speech detection", "speech")
        for t in job.info.subtitles:
            combo.addItem(f"Subtitles: {t.label}", f"track:{t.index}")
            if t.codec in media.IMAGE_SUB_CODECS:
                last = combo.count() - 1
                combo.setItemText(last, f"{combo.itemText(last)} (image, not supported yet)")
                combo.model().item(last).setEnabled(False)
        files = subs.find_beside(job.path)
        if job.source.startswith("file:") and Path(job.source[5:]) not in files:
            files.append(Path(job.source[5:]))
        for f in files:
            combo.addItem(f.name, f"file:{f}")
        combo.addItem("Choose a subtitle file…", "choose")
        combo.setCurrentIndex(max(0, combo.findData(job.source)))

    def changed(self, row: Row) -> None:
        store.save(row.job)
        row.set_state("waiting", "Waiting")
        self.refresh()

    def track_chosen(self, row: Row) -> None:
        if row.track.currentData() != row.job.audio_track:
            row.job.audio_track = row.track.currentData()
            self.changed(row)

    def source_chosen(self, row: Row) -> None:
        choice = row.source.currentData()
        if choice == "choose":
            patterns = " ".join(f"*{e}" for e in sorted(subs.SUB_EXTS))
            name, _ = QFileDialog.getOpenFileName(
                self, "Choose subtitles", str(row.job.path.parent), f"Subtitles ({patterns})")
            choice = f"file:{Path(name)}" if name else row.job.source
        if choice != row.job.source:
            row.job.source = choice
            self.changed(row)
        self.fill_sources(row)

    def edit_row(self, row: Row) -> None:
        job = row.job
        dialog = EditDialog(job, self.settings(), self)
        # The queue may have started this file while the window was open
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.session.changed:
            if row.state == "running":
                self.message.setText(f"{job.path.name} already started, so the change wasn't saved")
                return
            job.edits, job.trim = dialog.session.state
            row.show_edits()
            self.changed(row)

    def open_output(self, r: int, _column: int) -> None:
        row = self.rows[r]
        if row.job.output and row.job.output.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(row.job.output)))

    # --- running ------------------------------------------------------------

    def start_or_cancel(self) -> None:
        if self.runner:
            self.stopping = True
            self.runner.cancel()
            self.refresh()
            return
        for row in self.rows:  # Start also retries failures that might work now
            if row.state == "failed" and row.job.info:
                row.set_state("waiting", "Waiting")
        self.stopping = False
        self.run_next()

    def run_next(self) -> None:
        row = next((r for r in self.rows if r.state == "waiting"), None)
        if row and not self.stopping:
            row.set_state("running")
            row.bar.setValue(0)
            self.runner = Runner(row.job, copy.copy(self.settings()))
            self.runner.progressed.connect(self.on_progress)
            self.runner.done.connect(self.on_done)
            self.runner.start()
        self.refresh()

    def on_progress(self, job: Job, stage: str, fraction: float) -> None:
        if row := self.row_for(job):
            row.bar.setValue(int(fraction * 100))
            row.bar.setFormat(f"{stage}  %p%")

    def on_done(self, job: Job, result: str) -> None:
        self.runner.wait()
        self.runner = None
        if row := self.row_for(job):
            if result == "cancelled":
                row.set_state("waiting", "Cancelled")
            elif result:
                row.set_state("failed", result)
            else:
                before, after = round(job.in_length), round(job.out_length)
                row.set_state("done", f"Done: {format_time(before)} → {format_time(after)}")
                row.label.setToolTip(f"{job.output}\nDouble-click the file name to play it")
        self.run_next()

    def refresh(self) -> None:
        self.stack.setCurrentIndex(1 if self.rows else 0)
        count = lambda *states: sum(r.state in states for r in self.rows)
        retry = sum(r.state == "failed" and r.job.info is not None for r in self.rows)
        self.start.setText("Cancel" if self.runner else "Start")
        self.start.setEnabled(not self.stopping if self.runner else bool(count("waiting") or retry))
        self.remove_button.setEnabled(bool(self.table.selectionModel().selectedRows()))
        self.clear_button.setEnabled(bool(count("done")))
        parts = [f"{n} {name}" for name, n in (
            ("waiting", count("waiting", "loading")), ("done", count("done")), ("failed", count("failed"))
        ) if n]
        self.message.setText("Stopping…" if self.runner and self.stopping else ", ".join(parts))

    def closeEvent(self, event) -> None:
        self.stopping = True
        self.hide()  # stopping can take a few seconds while music is being removed
        if self.runner:
            self.runner.cancel()
            self.runner.wait()
        self.loader.stop()
        for row in self.rows:
            row.job.forget_audio()
        event.accept()
