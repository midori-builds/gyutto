"""The user's changes, kept as a layer on top of whatever detection found.

Each edit forces a stretch to be cut or kept. Edits never overlap: a new one
replaces whatever it covers. Because detection itself is never modified, it can
be rerun with other settings without losing anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .ranges import MIN_PIECE, Range, normalize, subtract

CUT, KEEP = "cut", "keep"
TINY = 0.001


@dataclass(frozen=True)
class Edit:
    start: float
    end: float
    kind: str = CUT
    origin: str = "user"  # or "chapter"


Edits = tuple[Edit, ...]


def erase(edits: Edits, start: float, end: float) -> Edits:
    """Remove edits inside a stretch, trimming any that stick out of it."""
    out = []
    for e in edits:
        out += [replace(e, start=s, end=t) for s, t in subtract([(e.start, e.end)], [(start, end)])
                if t - s > TINY]
    return tuple(out)


def put(edits: Edits, new: Edit) -> Edits:
    """Add an edit on top, joining it with matching neighbours."""
    if new.end - new.start <= TINY:
        return edits
    out: list[Edit] = []
    for e in sorted((*erase(edits, new.start, new.end), new), key=lambda e: e.start):
        last = out[-1] if out else None
        if last and e.start - last.end <= TINY and (last.kind, last.origin) == (e.kind, e.origin):
            out[-1] = replace(last, end=e.end)
        else:
            out.append(e)
    return tuple(out)


def adjust(edits: Edits, base: list[Range], start: float, end: float, kind: str) -> Edits:
    """Like put, but adds nothing where detection already agrees. For dragged edges."""
    cleared = erase(edits, start, end)
    uncovered = sum(b - a for a, b in subtract([(start, end)], base))
    if uncovered <= TINY if kind == KEEP else (end - start) - uncovered <= TINY:
        return cleared
    return put(cleared, Edit(start, end, kind))


@dataclass(frozen=True)
class Trim:
    start: float = 0.0
    end: float | None = None  # None: the end of the file


def apply(base: list[Range], edits: Edits, trim: Trim = Trim()) -> list[Range]:
    kept = subtract(base, [(e.start, e.end) for e in edits if e.kind == CUT])
    kept = normalize(kept + [(e.start, e.end) for e in edits if e.kind == KEEP])
    end = float("inf") if trim.end is None else trim.end
    kept = [(max(s, trim.start), min(e, end)) for s, e in kept]
    return [(s, e) for s, e in kept if e - s >= MIN_PIECE]


# --- chapters -----------------------------------------------------------------

# "OP", "Opening 2", "ED - Song name", "Ending Theme"; not "Intro" or "Opening scene"
_SONG = re.compile(
    r"^\s*(nc)?(op|ed|opening|ending|オープニング|エンディング)\s*\d*\s*(theme|song|credits|テーマ)?\s*([-–—:：|(（「].*)?$",
    re.IGNORECASE,
)
LONGEST_SONG = 180.0  # a longer "ED" chapter probably has part of the episode in it


def chapter_cuts(chapters: list[tuple[float, float, str]]) -> Edits:
    edits: Edits = ()
    for start, end, title in chapters:
        if _SONG.match(title) and TINY < end - start <= LONGEST_SONG:
            edits = put(edits, Edit(max(0.0, start), end, CUT, "chapter"))
    return edits


# --- editing session ----------------------------------------------------------

class Session:
    """What the edit window works on: detection, edits, start/end, and undo."""

    def __init__(self, edits: Edits, trim: Trim):
        self.base: list[Range] = []
        self.state = self.saved = (edits, trim)
        self._undo: list[tuple[Edits, Trim]] = []
        self._redo: list[tuple[Edits, Trim]] = []

    edits = property(lambda self: self.state[0])
    trim = property(lambda self: self.state[1])
    can_undo = property(lambda self: bool(self._undo))
    can_redo = property(lambda self: bool(self._redo))
    changed = property(lambda self: self.state != self.saved)

    @property
    def keep(self) -> list[Range]:
        return apply(self.base, *self.state)

    def _set(self, edits: Edits | None = None, trim: Trim | None = None) -> None:
        new = (self.edits if edits is None else edits, trim or self.trim)
        if new != self.state:
            self._undo.append(self.state)
            self._redo.clear()
            self.state = new

    def mark(self, start: float, end: float, kind: str) -> None:
        self._set(put(self.edits, Edit(start, end, kind)))

    def clear(self, start: float, end: float) -> None:
        self._set(erase(self.edits, start, end))

    def change(self, old: Edit, start: float, end: float) -> None:
        rest = tuple(e for e in self.edits if e != old)
        self._set(put(rest, Edit(start, end, old.kind)))

    def move_edge(self, region: Range, side: str, to: float) -> None:
        a, b = region
        if side == "left":
            start, end, kind = (to, a, KEEP) if to < a else (a, to, CUT)
        else:
            start, end, kind = (b, to, KEEP) if to > b else (to, b, CUT)
        self._set(adjust(self.edits, self.base, start, end, kind))

    def set_trim(self, trim: Trim) -> None:
        self._set(trim=trim)

    def undo(self) -> None:
        if self._undo:
            self._redo.append(self.state)
            self.state = self._undo.pop()

    def redo(self) -> None:
        if self._redo:
            self._undo.append(self.state)
            self.state = self._redo.pop()
