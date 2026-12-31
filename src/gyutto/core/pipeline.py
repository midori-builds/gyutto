"""One job, start to finish: find speech -> keep list -> (music removal) -> export."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from . import media, store, subs, vad
from .media import Cancelled, MediaError, MediaInfo
from .ranges import Range, build_keep_list

SUFFIX = " (condensed)"


@dataclass
class Settings:
    format: str = "MP3"
    output_dir: str = ""  # empty: next to the original
    padding: float = 0.25
    join_gap: float = 0.6
    pause: float = 0.3
    threshold: float = 0.5  # speech detection: lower finds more, but lets more noise in


@dataclass
class Job:
    path: Path
    info: MediaInfo | None = None
    audio_track: int = 0
    # "speech", "track:N" (embedded subtitle N) or "file:/path/to/subs"
    source: str = "speech"
    skips: list[Range] = field(default_factory=list)
    keep: list[Range] = field(default_factory=list)
    output: Path | None = None
    in_length: float = 0.0
    out_length: float = 0.0
    # Detection is the slow part, so changing padding etc. shouldn't repeat it
    _probs: dict[int, tuple[np.ndarray, float]] = field(default_factory=dict, repr=False)

    def load(self) -> None:
        """Read the file, then restore any edits saved from last time."""
        self.info = media.probe(self.path)
        self.audio_track = self.info.default_audio
        store.restore(self)


def collect(paths: list[Path]) -> list[Path]:
    """Expand folders into media files, leaving out our own output."""
    found: list[Path] = []
    for p in paths:
        if p.is_dir():
            found += sorted(
                f for f in p.rglob("*")
                if f.suffix.lower() in media.MEDIA_EXTS and f.is_file()
                and not f.name.startswith(".") and SUFFIX not in f.stem
            )
        elif p.suffix.lower() in media.MEDIA_EXTS and p.is_file():
            found.append(p)
    return list(dict.fromkeys(f.resolve() for f in found))


def output_path(job: Job, settings: Settings) -> Path:
    """Reuse this job's own earlier output, but never overwrite another file."""
    folder = Path(settings.output_dir) if settings.output_dir else job.path.parent
    ext = media.FORMATS[settings.format][0]
    n = 1
    while True:
        tail = f" {n}" if n > 1 else ""
        out = folder / f"{job.path.stem}{SUFFIX}{tail}{ext}"
        if out == job.output or not out.exists():
            return out
        n += 1


def find_speech(job: Job, settings: Settings, progress, check) -> tuple[list[Range], float]:
    duration = job.info.duration
    if job.source.startswith("track:"):
        return subs.from_track(job.path, int(job.source[6:])), duration or float("inf")
    if job.source.startswith("file:"):
        return subs.from_file(Path(job.source[5:])), duration or float("inf")

    if job.audio_track not in job._probs:
        blocks = media.decode(job.path, job.audio_track, vad.RATE, 1, check)
        total = max(1.0, duration * vad.RATE)
        job._probs[job.audio_track] = vad.speech_probabilities(
            blocks, lambda n: progress(min(1.0, n / total))
        )
    probs, length = job._probs[job.audio_track]
    return vad.probabilities_to_ranges(probs, settings.threshold), length


def run(
    job: Job,
    settings: Settings,
    progress: Callable[[str, float], None] = lambda stage, fraction: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> None:
    def check() -> None:
        if cancelled():
            raise Cancelled

    if job.info is None:
        job.load()
    check()
    progress("Finding speech", 0.0)
    speech, duration = find_speech(
        job, settings, lambda f: progress("Finding speech", f * 0.5), check
    )
    if not speech:
        raise MediaError("No speech found")
    keep = build_keep_list(speech, duration, job.skips, settings.padding, settings.join_gap)
    if not keep:
        raise MediaError("The skipped sections cover all the speech")

    # Step 2, music removal, goes here: it gets `keep` and hands cleaned audio to export.

    progress("Saving", 0.5)
    out = output_path(job, settings)
    length = media.export(
        job.path, job.info.audio[job.audio_track], keep, settings.pause, settings.format, out,
        lambda f: progress("Saving", 0.5 + f * 0.5), check,
    )
    job.keep, job.output, job.out_length = keep, out, length
    job.in_length = job.info.duration or duration
    store.save(job, asdict(settings))
