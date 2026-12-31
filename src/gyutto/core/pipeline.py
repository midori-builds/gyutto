"""One job, start to finish: find speech -> keep list -> (music removal) -> export."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from . import media, music, store, subs, vad
from .edits import Edits, Trim, apply, chapter_cuts
from .media import Cancelled, MediaError, MediaInfo, Source
from .ranges import Range, smooth

SUFFIX = " (condensed)"

# When removing music, speech is searched for twice: a loose pass on the original
# picks what to clean, then the real pass runs on the cleaned audio.
LOOSE_THRESHOLD = 0.1
LOOSE_PADDING = 1.0


@dataclass
class Settings:
    format: str = "MP3"
    output_dir: str = ""  # empty: next to the original
    padding: float = 0.25
    join_gap: float = 0.6
    pause: float = 0.3
    threshold: float = 0.5  # speech detection: lower finds more, but lets more noise in
    remove_music: bool = False


@dataclass
class Job:
    path: Path
    info: MediaInfo | None = None
    audio_track: int = 0
    # "speech", "track:N" (embedded subtitle N) or "file:/path/to/subs"
    source: str = "speech"
    edits: Edits = ()
    trim: Trim = Trim()
    keep: list[Range] = field(default_factory=list)
    output: Path | None = None
    in_length: float = 0.0
    out_length: float = 0.0
    # Detection is the slow part, so changing padding etc. shouldn't repeat it
    _probs: dict[int, tuple[np.ndarray, float]] = field(default_factory=dict, repr=False)
    _clean_probs: dict[int, np.ndarray] = field(default_factory=dict, repr=False)
    _cleaned: dict[int, music.CleanedAudio] = field(default_factory=dict, repr=False)

    def original(self) -> Source:
        return Source.of(self.path, self.info.audio[self.audio_track])

    def cleaned(self) -> music.CleanedAudio:
        if self.audio_track not in self._cleaned:
            self._cleaned[self.audio_track] = music.CleanedAudio(self.original().channels)
        return self._cleaned[self.audio_track]

    def forget_audio(self) -> None:
        """Delete the cleaned copies; they're large and can be made again."""
        for copy in self._cleaned.values():
            copy.close()
        self._cleaned.clear()

    def load(self) -> None:
        """Read the file, then restore any edits saved from last time."""
        self.info = media.probe(self.path)
        self.audio_track = self.info.default_audio
        self.edits = chapter_cuts(self.info.chapters)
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


def detect(source: Source, duration: float, progress, check) -> tuple[np.ndarray, float]:
    total = max(1.0, duration * vad.RATE)
    blocks = media.decode(source, vad.RATE, 1, check)
    return vad.speech_probabilities(blocks, lambda n: progress(min(1.0, n / total)))


def subtitle_ranges(job: Job) -> list[Range] | None:
    kind, _, value = job.source.partition(":")
    if kind == "track":
        return subs.from_track(job.path, int(value))
    if kind == "file":
        return subs.from_file(Path(value))
    return None


def preview(job: Job, settings: Settings, check=lambda: None) -> tuple[list[Range], bool]:
    """Detected speech for the edit window, and whether it's only an estimate.

    With music removal on, the real result comes from the cleaned audio, which
    only exists once the file has been processed.
    """
    duration, estimate = job.info.duration or float("inf"), False
    speech = subtitle_ranges(job)
    if speech is None:
        track = job.audio_track
        if track not in job._probs:
            job._probs[track] = detect(job.original(), job.info.duration, lambda f: None, check)
        probs, duration = job._probs[track]
        if settings.remove_music:
            estimate = track not in job._clean_probs
            probs = job._clean_probs.get(track, probs)
        speech = vad.probabilities_to_ranges(probs, settings.threshold)
    return smooth(speech, duration, settings.padding, settings.join_gap), estimate


def run(
    job: Job,
    settings: Settings,
    progress: Callable[[str, float], None] = lambda stage, fraction: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> None:
    def check() -> None:
        if cancelled():
            raise Cancelled

    def stage(name: str, start: float, end: float) -> Callable[[float], None]:
        """Map one stage's own 0-1 onto its share of the progress bar."""
        progress(name, start)
        return lambda f: progress(name, start + f * (end - start))

    def keep_list(speech: list[Range]) -> list[Range]:
        base = smooth(speech, duration, settings.padding, settings.join_gap)
        keep = [(s, min(e, duration)) for s, e in apply(base, job.edits, job.trim) if s < duration]
        if not keep:
            raise MediaError("Your edits cut all the speech" if base else "No speech found")
        return keep

    if job.info is None:
        job.load()
    check()
    original = job.original()
    duration = job.info.duration or float("inf")
    speech = subtitle_ranges(job)

    # Cleaning takes nearly all the time when it's on, so it gets most of the bar
    clean = settings.remove_music
    found, saving = (0.05, 0.93) if clean else (0.5, 0.5)
    if clean:
        model = music.ensure_model(stage("Downloading model (first time only)", 0, 1), check)

    if speech is None:
        if job.audio_track not in job._probs:
            job._probs[job.audio_track] = detect(
                original, job.info.duration, stage("Finding speech", 0, found), check
            )
        probs, duration = job._probs[job.audio_track]
        threshold = min(LOOSE_THRESHOLD, settings.threshold) if clean else settings.threshold
        found_speech = vad.probabilities_to_ranges(probs, threshold)
    else:
        found_speech = speech

    source = original
    if clean:
        copy = job.cleaned()

        progress("Preparing", found)
        separator = music.get_separator(model)
        check()

        def fill(ranges: list[Range], start: float, end: float) -> None:
            copy.fill(
                ranges,
                lambda: media.decode(original, music.RATE, original.channels, check),
                separator,
                stage(f"Removing music ({separator.device})", start, end),
                check,
            )

        if speech is None:
            loose = apply(smooth(found_speech, duration, LOOSE_PADDING, 0), job.edits, job.trim)
            if not loose:
                keep_list(found_speech)  # explains why
            fill(loose, found, 0.9)
            probs, _ = detect(copy.source, duration, stage("Finding speech", 0.9, 0.92), check)
            job._clean_probs[job.audio_track] = probs
            found_speech = vad.probabilities_to_ranges(probs, settings.threshold)
        keep = keep_list(found_speech)
        fill(keep, 0.92 if speech is None else found, saving)  # padding can reach past the first pass
        source = copy.source
    else:
        keep = keep_list(found_speech)

    out = output_path(job, settings)
    length = media.export(
        source, keep, settings.pause, settings.format, out, stage("Saving", saving, 1), check
    )
    job.keep, job.output, job.out_length = keep, out, length
    job.in_length = job.info.duration or duration
    store.save(job, asdict(settings))
