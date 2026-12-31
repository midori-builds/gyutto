"""Audio for the edit window: waveform peaks, and playback that can skip cuts."""

from __future__ import annotations

import os
import tempfile
import weakref
from collections.abc import Callable
from pathlib import Path

import numpy as np

from . import media
from .ranges import Range, pauses

RATE = 44100
BIN = 441  # samples per stored peak: 10 ms


class Preview:
    """One audio track as 16-bit mono in a temporary file, with its peaks."""

    def __init__(self, source: media.Source, check: Callable[[], None] = lambda: None):
        fd, name = tempfile.mkstemp(prefix="gyutto-", suffix=".pcm")
        self.path = Path(name)
        self._close = weakref.finalize(self, _delete, self.path)
        lows, highs, rest = [], [], np.zeros(0, np.int16)
        with os.fdopen(fd, "wb") as f:
            for block in media.decode(source, RATE, 1, check):
                pcm = (np.clip(block[:, 0], -1, 1) * 32767).astype(np.int16)
                f.write(pcm.tobytes())
                rest = np.concatenate([rest, pcm])
                bins = rest[: len(rest) // BIN * BIN].reshape(-1, BIN)
                lows.append(bins.min(axis=1))
                highs.append(bins.max(axis=1))
                rest = rest[bins.size:]
        if len(rest):
            lows.append(rest.min(keepdims=True))
            highs.append(rest.max(keepdims=True))
        if not lows:
            raise media.MediaError("There's no audio in this track")
        self.lows, self.highs = np.concatenate(lows), np.concatenate(highs)
        self.pcm = np.memmap(self.path, np.int16, "r")
        self.duration = len(self.pcm) / RATE
        self.peak = max(1, int(self.highs.max()), -int(self.lows.min()))

    def close(self) -> None:
        self.pcm = None  # Windows can't delete a file that's still mapped
        self._close()

    def columns(self, start: float, span: float, width: int) -> tuple[np.ndarray, np.ndarray]:
        """Lowest and highest sample for each pixel column, as fractions of the peak."""
        if span / width < BIN / RATE * 2:
            lows = highs = self.pcm
            rate = RATE
        else:
            lows, highs, rate = self.lows, self.highs, RATE / BIN
        edges = np.linspace(start * rate, (start + span) * rate, width + 1).astype(np.int64)
        edges = np.clip(edges, 0, len(lows) - 1)
        first, stop = edges[0], edges[-1] + 1
        at = edges[:-1] - first
        return (np.minimum.reduceat(np.asarray(lows[first:stop]), at) / self.peak,
                np.maximum.reduceat(np.asarray(highs[first:stop]), at) / self.peak)


def _delete(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # the system clears its temporary folder eventually


class Cursor:
    """Hands out audio from a position, jumping over cuts if asked to."""

    def __init__(self, pcm: np.ndarray):
        self.pcm = pcm
        self.position = 0
        self.only_kept = True
        self.ended = False
        self._gap = 0
        self._ranges: list[tuple[int, int, int]] = []

    def set_keep(self, keep: list[Range], pause: float) -> None:
        self._ranges = [(round(s * RATE), min(round(e * RATE), len(self.pcm)), round(p * RATE))
                        for (s, e), p in zip(keep, pauses(keep, pause))]

    def seek(self, seconds: float) -> None:
        self.position = min(max(0, round(seconds * RATE)), len(self.pcm))
        self._gap, self.ended = 0, False

    def rewind_if_finished(self) -> None:
        stops = [e for _, e, _ in self._ranges] if self.only_kept else [len(self.pcm)]
        if not stops or self.position >= stops[-1]:
            self.seek(0)

    def read(self, count: int) -> np.ndarray:
        out, done = np.zeros(count, np.int16), 0
        ranges, only_kept = self._ranges, self.only_kept
        while done < count:
            if self._gap:
                step = min(self._gap, count - done)
                self._gap -= step
                done += step
                continue
            limit, gap = len(self.pcm), 0
            if only_kept:
                current = next((r for r in ranges if r[1] > self.position), None)
                if current is None:
                    self.ended = True
                    break
                start, limit, gap = current
                self.position = max(self.position, start)
            if self.position >= limit:
                self.ended = True
                break
            step = min(limit - self.position, count - done)
            out[done:done + step] = self.pcm[self.position:self.position + step]
            self.position += step
            done += step
            if self.position == limit:
                self._gap = gap
        return out


class Player:
    def __init__(self, preview: Preview):
        self.cursor = Cursor(preview.pcm)
        self._stream = None

    @property
    def playing(self) -> bool:
        return self._stream is not None and not self.cursor.ended

    def play(self) -> None:
        import sounddevice as sd  # raises OSError if the system has no audio support

        self.stop()
        self.cursor.rewind_if_finished()

        def fill(out, frames, _time, _status):
            out[:, 0] = self.cursor.read(frames)

        try:
            stream = sd.OutputStream(samplerate=RATE, channels=1, dtype="int16", callback=fill)
            stream.start()
        except sd.PortAudioError as e:
            raise OSError(str(e)) from e
        self._stream = stream

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream:
            stream.close()
