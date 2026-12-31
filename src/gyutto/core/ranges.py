"""Time ranges, in seconds. Everything that decides what to cut ends up here.

A "keep list" is a sorted list of non-overlapping (start, end) tuples. Export
reads it today; the waveform editor and retimed subtitles will read it later.
"""

from __future__ import annotations

import math
import re

Range = tuple[float, float]

MIN_PIECE = 0.05  # leftovers shorter than this are clicks, not speech


def normalize(ranges: list[Range], join_gap: float = 0.0) -> list[Range]:
    """Sort, drop empty ranges, and join any closer together than join_gap."""
    out: list[Range] = []
    for start, end in sorted(r for r in ranges if r[1] > r[0]):
        if out and start - out[-1][1] <= join_gap:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def subtract(ranges: list[Range], remove: list[Range]) -> list[Range]:
    out: list[Range] = []
    remove = normalize(remove)
    for start, end in normalize(ranges):
        for r_start, r_end in remove:
            if r_end <= start:
                continue
            if r_start >= end:
                break
            if r_start > start:
                out.append((start, r_start))
            start = max(start, r_end)
        if start < end:
            out.append((start, end))
    return out


def build_keep_list(
    speech: list[Range],
    duration: float,
    skips: list[Range],
    padding: float,
    join_gap: float,
) -> list[Range]:
    """Skips are applied last, so padding can never leak back into one."""
    padded = [(max(0.0, s - padding), min(duration, e + padding)) for s, e in speech]
    kept = subtract(normalize(padded, join_gap), skips)
    return [(s, e) for s, e in kept if e - s >= MIN_PIECE]


def pauses(keep: list[Range], pause: float) -> list[float]:
    """Silence to insert after each range; never longer than the real gap."""
    return [min(pause, b[0] - a[1]) for a, b in zip(keep, keep[1:])] + [0.0] * bool(keep)


_TIME = re.compile(r"^(?:(?:(\d+):)?(\d+):)?(\d+(?:\.\d*)?)$")


def parse_time(text: str) -> float:
    """'90', '1:30', '1:02:03.5' -> seconds. Raises ValueError otherwise."""
    # Japanese IMEs produce full-width digits and colons
    text = text.strip().translate({0xFF1A: ":", 0xFF0E: "."})
    match = _TIME.match(text)
    if not match:
        raise ValueError(f"Not a time: {text!r}")
    hours, minutes, seconds = match.groups()
    if minutes is not None and float(seconds) >= 60:
        raise ValueError("Seconds must be under 60")
    if hours is not None and int(minutes) >= 60:
        raise ValueError("Minutes must be under 60")
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(seconds)


def format_time(seconds: float) -> str:
    """90 -> '1:30', 3723.5 -> '1:02:03.5'. Keeps milliseconds if there are any."""
    if not math.isfinite(seconds):
        return "?"
    ms = round(seconds * 1000)
    s, ms = divmod(ms, 1000)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    text = f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"
    return text + (f".{ms:03}".rstrip("0") if ms else "")
