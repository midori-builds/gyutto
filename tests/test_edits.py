import numpy as np
import pytest

from gyutto.core.edits import CUT, KEEP, Edit, Session, Trim, apply, chapter_cuts, put
from gyutto.core.playback import RATE, Cursor

BASE = [(1, 3), (5, 8), (10, 12)]


def session():
    s = Session((), Trim())
    s.base = BASE
    return s


def test_newer_edits_win_and_neighbours_join():
    edits = put((), Edit(0, 10))
    edits = put(edits, Edit(4, 5, KEEP))
    assert edits == (Edit(0, 4), Edit(4, 5, KEEP), Edit(5, 10))
    assert put(edits, Edit(4, 5)) == (Edit(0, 10),)


def test_apply():
    assert apply(BASE, (Edit(2, 6), Edit(8.5, 9, KEEP)), Trim(1.5, 11)) == [(1.5, 2), (6, 8), (8.5, 9), (10, 11)]


def test_dragging_edges_and_back_leaves_no_trace():
    s = session()
    s.move_edge((5, 8), "right", 9)
    assert s.edits == (Edit(8, 9, KEEP),) and (5, 9) in s.keep
    s.move_edge((5, 9), "right", 8)
    assert s.edits == () and s.keep == BASE
    s.move_edge((5, 8), "left", 6)
    assert s.edits == (Edit(5, 6),)
    s.move_edge((6, 8), "left", 5)
    assert s.edits == () and s.keep == BASE


def test_undo_and_redo():
    s = session()
    s.mark(0, 4, CUT)
    s.set_trim(Trim(6))
    assert s.keep == [(6, 8), (10, 12)]
    s.undo(), s.undo()
    assert s.keep == BASE and not s.can_undo and not s.changed
    s.redo()
    assert s.keep == BASE[1:]


@pytest.mark.parametrize("title,cut", [
    ("OP", True), ("Opening", True), ("ED - Some Song", True), ("Ending Theme", True), ("オープニング", True),
    ("Opening 2", True), ("Intro", False), ("Opening scene", False), ("Episode", False), ("Preview", False), ("Edge", False),
])
def test_chapter_names(title, cut):
    assert bool(chapter_cuts([(0, 90, title)])) is cut


def test_long_song_chapters_are_left_alone():
    assert chapter_cuts([(0, 600, "ED")]) == ()


@pytest.mark.parametrize("size", [100, 4410, 10**6])
def test_playback_matches_the_result(size):
    pcm = np.repeat(np.arange(1, 13, dtype=np.int16), RATE)
    c = Cursor(pcm)
    c.set_keep([(1, 2), (5, 6)], 0.5)
    out = []
    while not c.ended:
        out.append(c.read(size))
    out = np.concatenate(out)
    assert (out[:RATE] == 2).all() and not out[RATE:RATE * 3 // 2].any()
    assert (out[RATE * 3 // 2:RATE * 5 // 2] == 6).all() and not out[RATE * 5 // 2:].any()
