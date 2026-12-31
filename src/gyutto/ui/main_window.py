from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractSpinBox, QColorDialog, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout,
    QLabel, QMainWindow, QMenu, QPushButton, QScrollArea, QStackedWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from ..core import media, store, subs
from ..core.edits import CUT, Trim
from ..core.pipeline import Job, Settings, collect
from ..core.ranges import format_time
from .edit_dialog import EditDialog
from .theme import ACCENTS, DEFAULT_ACCENT, swatch, theme
from .widgets import Choice, Elided, Strip, Toggle, button, divider, icon_button, muted
from .worker import Loader, Runner

SENSITIVITY = {"Low": 0.7, "Normal": 0.5, "High": 0.3}
STATE_ICONS = {
    "loading": ("loader-circle", "muted"), "waiting": ("clock", "muted"),
    "running": ("loader-circle", "accent"), "done": ("circle-check", "accent"),
    "failed": ("circle-alert", "danger"),
}


class Row(QFrame):
    """One file. state: loading, waiting, running, done or failed."""

    def __init__(self, job: Job, window: MainWindow):
        super().__init__()
        self.setObjectName("row")
        self.job, self.state = job, "loading"
        self.icon = QLabel()
        self.icon.setFixedSize(18, 18)
        self.icon.setScaledContents(True)
        self.name = Elided(job.path.name)
        self.name.setToolTip(str(job.path))
        font = self.name.font()
        font.setBold(True)
        self.name.setFont(font)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.play = icon_button("play", "Play the result", lambda: window.play(self), "text")
        self.edit = button("Edit", lambda: window.edit_row(self), icon="audio-lines")
        self.edit.setIconSize(QSize(15, 15))
        self.remove = icon_button("x", "Remove from the list", lambda: window.remove_rows([self]))
        self.strip = Strip()
        self.track = Choice("languages", chip=True, name="Audio track")
        self.source = Choice("mic", chip=True, name="Cut using")
        self.track.chosen.connect(lambda v: window.track_chosen(self, v))
        self.source.chosen.connect(lambda v: window.source_chosen(self, v))
        self.changes = muted()

        top = QHBoxLayout()
        top.setSpacing(8)
        for w in (self.icon, self.name, self.status, self.play, self.edit, self.remove):
            top.addWidget(w, 1 if w is self.name else 0)
        self.details = QWidget()
        chips = QHBoxLayout(self.details)
        chips.setContentsMargins(20, 0, 0, 0)
        chips.setSpacing(6)
        for w in (self.track, self.source, self.changes):
            chips.addWidget(w)
        chips.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 11, 12, 11)
        layout.setSpacing(6)
        layout.addLayout(top)
        layout.addWidget(self.strip)
        layout.addWidget(self.details)
        self.set_state("loading", "Reading…")

    def set_state(self, state: str, text: str = "") -> None:
        self.state = state
        self.status.setText(text if len(text) < 60 else text[:58] + "…")
        self.status.setToolTip(text)
        self.status.setProperty("role", {"failed": "danger", "done": ""}.get(state, "muted"))
        self.status.style().polish(self.status)
        usable = self.job.info is not None
        self.strip.setVisible(state in ("running", "done"))
        self.details.setVisible(usable and state != "running")
        self.edit.setVisible(usable and state != "running")
        self.remove.setVisible(state != "running")
        self.play.setVisible(state == "done")
        self.paint_icon()

    def paint_icon(self) -> None:
        name, color = STATE_ICONS[self.state]
        self.icon.setPixmap(theme.pixmap(name, color))

    def show_edits(self) -> None:
        edits, parts = self.job.edits, []
        songs = sum(e.origin == "chapter" for e in edits)
        cuts = sum(e.kind == CUT and e.origin != "chapter" for e in edits)
        keeps = sum(e.kind != CUT for e in edits)
        if songs:
            parts.append("OP/ED cut")
        if cuts:
            parts.append(f"{cuts} cut{'s' * (cuts > 1)}")
        if keeps:
            parts.append(f"{keeps} kept")
        if self.job.trim != Trim():
            parts.append("start/end set")
        self.changes.setText(", ".join(parts))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Gyutto")
        self.resize(980, 640)
        self.setMinimumSize(760, 480)
        self.setAcceptDrops(True)
        self.rows: list[Row] = []
        self.runner: Runner | None = None
        self.stopping = False
        self.notice = ""
        self.prefs = QSettings("Gyutto", "Gyutto")
        theme.apply(str(self.prefs.value("accent", DEFAULT_ACCENT)))
        theme.changed.connect(self.theme_changed)
        self.loader = Loader()
        self.loader.loaded.connect(self.on_loaded)
        self.loader.start()

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        left = QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(self.build_header())
        left.addWidget(self.build_list(), 1)
        body.addLayout(left, 1)
        body.addWidget(self.build_sidebar())
        root = QWidget()
        root.setObjectName("panel")
        root.setLayout(body)
        self.setCentralWidget(root)
        root.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        root.setFocus()
        self.refresh()

    # --- layout -------------------------------------------------------------

    def build_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("header")
        self.message = muted()
        add = QToolButton()
        add.setText("Add")
        add.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        theme.set_icon(add, "plus")
        menu = QMenu(add)
        menu.addAction("Files…", self.pick_files)
        menu.addAction("Folder…", self.pick_folder)
        add.setMenu(menu)
        self.clear_button = icon_button("check-check", "Clear finished files", self.clear_finished)
        more = icon_button("ellipsis", "More")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more_menu = QMenu(more)
        more_menu.addAction("Clear the whole list", lambda: self.remove_rows(list(self.rows)))
        more.setMenu(more_menu)
        box = QHBoxLayout(header)
        box.setContentsMargins(16, 10, 12, 10)
        box.addWidget(self.message, 1)
        for w in (add, self.clear_button, more):
            box.addWidget(w)
        return header

    def build_list(self) -> QStackedWidget:
        self.drop = QFrame()
        self.drop.setObjectName("drop")
        self.drop_icon = QLabel()
        self.drop_icon.setFixedSize(40, 40)
        self.drop_icon.setScaledContents(True)
        self.drop_icon.setPixmap(theme.pixmap("audio-lines", "accent", 160))
        title = QLabel("Drop videos, audio files or folders here")
        font = title.font()
        font.setPointSizeF(font.pointSizeF() * 1.25)
        font.setBold(True)
        title.setFont(font)
        pick = QHBoxLayout()
        pick.addStretch()
        pick.addWidget(button("Choose files…", self.pick_files, icon="file-plus"))
        pick.addWidget(button("Choose folder…", self.pick_folder, icon="folder"))
        pick.addStretch()
        inside = QVBoxLayout(self.drop)
        inside.setSpacing(14)
        inside.addStretch()
        for w in (self.drop_icon, title):
            inside.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)
        inside.addLayout(pick)
        inside.addStretch()
        empty = QWidget()
        around = QVBoxLayout(empty)
        around.setContentsMargins(20, 20, 20, 20)
        around.addWidget(self.drop)

        holder = QWidget()
        holder.setObjectName("panel")
        self.list = QVBoxLayout(holder)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(0)
        self.list.addStretch()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(holder)
        self.stack = QStackedWidget()
        self.stack.addWidget(empty)
        self.stack.addWidget(area)
        return self.stack

    def build_sidebar(self) -> QFrame:
        d = Settings()
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(270)
        box = QVBoxLayout(side)
        box.setContentsMargins(16, 14, 16, 16)
        box.setSpacing(12)

        def line(text: str, widget: QWidget, tip: str = "", into: QVBoxLayout = box) -> None:
            row = QHBoxLayout()
            label = QLabel(text)
            label.setToolTip(tip)
            widget.setToolTip(tip or widget.toolTip())
            row.addWidget(label, 1)
            row.addWidget(widget)
            into.addLayout(row)

        self.format = Choice(name="Format")
        saved = str(self.prefs.value("format", d.format))
        self.format.set_items([(f, f, True) for f in media.FORMATS], saved if saved in media.FORMATS else d.format)
        self.format.chosen.connect(self.settings_changed)
        line("Format", self.format)

        self.output_dir = str(self.prefs.value("output_dir", ""))
        self.folder = QPushButton()
        folder_menu = QMenu(self.folder)
        folder_menu.addAction("Next to the original", lambda: self.set_output(""))
        folder_menu.addAction("Choose a folder…", self.pick_output)
        self.folder.clicked.connect(
            lambda: folder_menu.popup(self.folder.mapToGlobal(self.folder.rect().bottomLeft())))
        line("Save to", self.folder)
        self.show_folder()

        self.remove_music = Toggle("Remove music")
        self.remove_music.setChecked(self.prefs.value("remove_music", False, type=bool))
        self.remove_music.toggled.connect(self.settings_changed)
        line("Remove music", self.remove_music,
             "Removes background music, but not singing. Some sound effects may go too.\n"
             "Slower, and downloads a 64 MB model the first time.")

        box.addWidget(divider())
        self.tuning_button = QToolButton()
        self.tuning_button.setProperty("flat", True)
        self.tuning_button.setText("Fine-tuning")
        self.tuning_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.tuning_button.setCheckable(True)
        self.tuning_button.setStyleSheet("padding-left: 0")
        self.tuning = QWidget()
        inner = QVBoxLayout(self.tuning)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(10)

        def seconds(text: str, key: str, default: float, tip: str) -> QDoubleSpinBox:
            spin = QDoubleSpinBox()
            spin.setRange(0, 5)
            spin.setSingleStep(0.05)
            spin.setSuffix(" s")
            spin.setFixedWidth(76)
            spin.setAccessibleName(text)
            spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin.setValue(float(self.prefs.value(key, default)))
            spin.valueChanged.connect(self.settings_changed)
            line(text, spin, tip, inner)
            return spin

        self.padding = seconds("Padding around speech", "padding", d.padding,
                               "Extra audio kept before and after each line")
        self.join = seconds("Join lines closer than", "join_gap", d.join_gap,
                            "Lines closer together than this are kept as one")
        self.pause = seconds("Pause between lines", "pause", d.pause, "Silence left where something was cut")
        self.sensitivity = Choice(name="Speech sensitivity")
        chosen = str(self.prefs.value("sensitivity", "Normal")).split(" (")[0]
        self.sensitivity.set_items([(s, s, True) for s in SENSITIVITY], chosen if chosen in SENSITIVITY else "Normal")
        self.sensitivity.chosen.connect(self.settings_changed)
        line("Speech sensitivity", self.sensitivity,
             "High catches more quiet lines. Low leaves out more noise.", inner)
        self.tuning_button.toggled.connect(self.show_tuning)
        box.addWidget(self.tuning_button, 0, Qt.AlignmentFlag.AlignLeft)
        box.addWidget(self.tuning)
        self.show_tuning(False)

        box.addStretch()
        self.accent = QToolButton()
        self.accent.setProperty("flat", True)
        self.accent.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.accent.setAccessibleName("Accent color")
        colors = QMenu(self.accent)
        for name, color in ACCENTS.items():
            colors.addAction(swatch(color), name, lambda c=color: self.set_accent(c))
        colors.addSeparator()
        colors.addAction("Custom…", self.custom_accent)
        self.accent.setMenu(colors)
        self.accent.setIcon(swatch(theme.accent.name()))
        line("Accent color", self.accent)

        self.start = button("Start", self.start_or_cancel, primary=True)
        self.start.setMinimumHeight(38)
        box.addWidget(self.start)
        return side

    # --- appearance ---------------------------------------------------------

    def set_accent(self, color: str) -> None:
        self.prefs.setValue("accent", color)
        theme.apply(color)

    def custom_accent(self) -> None:
        color = QColorDialog.getColor(theme.accent, self, "Accent color")
        if color.isValid():
            self.set_accent(color.name())

    def theme_changed(self) -> None:
        self.accent.setIcon(swatch(theme.accent.name()))
        self.drop_icon.setPixmap(theme.pixmap("audio-lines", "accent", 160))
        for row in self.rows:
            row.paint_icon()

    def show_tuning(self, on: bool) -> None:
        self.tuning.setVisible(on)
        theme.set_icon(self.tuning_button, "chevron-down" if on else "chevron-right", "muted")

    # --- settings -----------------------------------------------------------

    def settings(self) -> Settings:
        return Settings(
            self.format.value, self.output_dir, self.padding.value(), self.join.value(),
            self.pause.value(), SENSITIVITY[self.sensitivity.value], self.remove_music.isChecked(),
        )

    def settings_changed(self) -> None:
        for key, value in (
            ("format", self.format.value), ("sensitivity", self.sensitivity.value),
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
        name = (Path(self.output_dir).name or self.output_dir) if self.output_dir else "Next to original"
        self.folder.setText((name if len(name) <= 18 else name[:17] + "…").replace("&", "&&"))
        self.folder.setToolTip(self.output_dir)

    # --- adding and removing ------------------------------------------------

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.show_drop(True)

    def dragLeaveEvent(self, _event) -> None:
        self.show_drop(False)

    def dropEvent(self, event) -> None:
        self.show_drop(False)
        self.add_paths([Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()])
        event.acceptProposedAction()

    def show_drop(self, over: bool) -> None:
        self.drop.setProperty("over", over)
        self.drop.style().polish(self.drop)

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
                row = Row(Job(path), self)
                self.rows.append(row)
                self.list.insertWidget(self.list.count() - 1, row)
                self.loader.jobs.put(row.job)
        self.notice = "" if found else "No video or audio files found there"
        self.refresh()

    def row_for(self, job: Job) -> Row | None:
        return next((r for r in self.rows if r.job is job), None)

    def on_loaded(self, job: Job, error: str) -> None:
        if not (row := self.row_for(job)):
            return
        if error:
            row.set_state("failed", error)
        else:
            row.track.set_items([(t.label, t.index, True) for t in job.info.audio], job.audio_track)
            self.fill_sources(row)
            row.show_edits()
            row.set_state("waiting", "Waiting")
        self.refresh()

    def remove_rows(self, rows: list[Row]) -> None:
        for row in rows:
            if row.state != "running":
                self.rows.remove(row)
                self.list.removeWidget(row)
                row.hide()
                row.deleteLater()
                row.job.forget_audio()
        self.refresh()

    def clear_finished(self) -> None:
        self.remove_rows([r for r in self.rows if r.state == "done"])

    # --- per-file choices ---------------------------------------------------

    def fill_sources(self, row: Row) -> None:
        job = row.job
        items: list[tuple[str, object, bool]] = [("Speech detection", "speech", True)]
        for t in job.info.subtitles:
            image = t.codec in media.IMAGE_SUB_CODECS
            note = " (image, not supported yet)" if image else ""
            items.append((f"Subtitles: {t.label}{note}", f"track:{t.index}", not image))
        beside = subs.find_beside(job.path)
        if job.source.startswith("file:") and Path(job.source[5:]) not in beside:
            beside.append(Path(job.source[5:]))
        items += [(f.name, f"file:{f}", True) for f in beside]
        items.append(("Choose a subtitle file…", "choose", True))
        row.source.set_items(items, job.source)
        theme.set_icon(row.source, "mic" if job.source == "speech" else "captions", "muted")

    def changed(self, row: Row) -> None:
        store.save(row.job)
        row.set_state("waiting", "Waiting")
        self.refresh()

    def track_chosen(self, row: Row, track: int) -> None:
        row.job.audio_track = track
        self.changed(row)

    def source_chosen(self, row: Row, choice: str) -> None:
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
                self.notice = f"{job.path.name} already started, so the change wasn't saved"
                self.refresh()
                return
            job.edits, job.trim = dialog.session.state
            row.show_edits()
            self.changed(row)

    def play(self, row: Row) -> None:
        if row.job.output and row.job.output.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(row.job.output)))

    # --- running ------------------------------------------------------------

    def start_or_cancel(self) -> None:
        self.notice = ""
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
            row.set_state("running", "Starting…")
            row.strip.show_progress(0)
            self.runner = Runner(row.job, copy.copy(self.settings()))
            self.runner.progressed.connect(self.on_progress)
            self.runner.done.connect(self.on_done)
            self.runner.start()
        self.refresh()

    def on_progress(self, job: Job, stage: str, fraction: float) -> None:
        if (row := self.row_for(job)) and row.state == "running":
            row.strip.show_progress(fraction)
            row.status.setText(f"{stage}, {int(fraction * 100)}%")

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
                row.strip.show_kept(job.keep, job.in_length)
                row.set_state("done", f"{format_time(before)} → {format_time(after)}")
                row.status.setToolTip(str(job.output))
        self.run_next()

    def refresh(self) -> None:
        self.stack.setCurrentIndex(1 if self.rows else 0)

        def count(*states: str) -> int:
            return sum(r.state in states for r in self.rows)

        retry = any(r.state == "failed" and r.job.info for r in self.rows)
        self.start.setText("Cancel" if self.runner else "Start")
        self.start.setEnabled(not self.stopping if self.runner else bool(count("waiting") or retry))
        self.clear_button.setEnabled(bool(count("done")))
        parts = [f"{len(self.rows)} file{'s' * (len(self.rows) != 1)}"] if self.rows else ["No files yet"]
        parts += [f"{n} {name}" for name, n in (("done", count("done")), ("failed", count("failed"))) if n]
        text = "Stopping…" if self.runner and self.stopping else self.notice or ", ".join(parts)
        self.message.setText(text)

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
