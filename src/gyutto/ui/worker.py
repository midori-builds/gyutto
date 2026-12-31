"""Background threads, so the window never freezes."""

from __future__ import annotations

import queue
import threading

from PySide6.QtCore import QThread, Signal

from ..core import media, pipeline


def explain(error: Exception) -> str:
    if isinstance(error, media.MediaError):
        return str(error)
    if isinstance(error, PermissionError):
        return "No permission to read or save here"
    if isinstance(error, FileNotFoundError):
        return "File not found"
    return f"{type(error).__name__}: {error}"


class Loader(QThread):
    """Reads newly added files one after another."""

    loaded = Signal(object, str)  # job, error message or ""

    def __init__(self):
        super().__init__()
        self.jobs: queue.Queue = queue.Queue()

    def run(self) -> None:
        while (job := self.jobs.get()) is not None:
            try:
                job.load()
                self.loaded.emit(job, "")
            except Exception as e:
                self.loaded.emit(job, explain(e))

    def stop(self) -> None:
        while not self.jobs.empty():
            try:
                self.jobs.get_nowait()
            except queue.Empty:
                break
        self.jobs.put(None)
        self.wait()


class Runner(QThread):
    """Processes one job. The window starts the next when this finishes."""

    progressed = Signal(object, str, float)
    done = Signal(object, str)  # job, "" on success, "cancelled", or an error message

    def __init__(self, job: pipeline.Job, settings: pipeline.Settings):
        super().__init__()
        self.job, self.settings = job, settings
        self._stop = threading.Event()

    def cancel(self) -> None:
        self._stop.set()

    def run(self) -> None:
        last = [-1]

        def progress(stage: str, fraction: float) -> None:
            if (percent := int(fraction * 100)) != last[0]:
                last[0] = percent
                self.progressed.emit(self.job, stage, fraction)

        try:
            pipeline.run(self.job, self.settings, progress, self._stop.is_set)
            result = ""
        except media.Cancelled:
            result = "cancelled"
        except Exception as e:
            result = explain(e)
        self.done.emit(self.job, result)
