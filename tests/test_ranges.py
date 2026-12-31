import pytest

from gyutto.core.ranges import build_keep_list, format_time, normalize, parse_time, pauses, subtract


def test_normalize_sorts_joins_and_drops_empty():
    assert normalize([(5, 6), (1, 2), (1.5, 3), (4, 4)]) == [(1, 3), (5, 6)]
    assert normalize([(1, 2), (2.5, 3)], join_gap=0.5) == [(1, 3)]
    assert normalize([(1, 5), (2, 3)]) == [(1, 5)]


def test_subtract():
    assert subtract([(0, 10)], [(2, 3), (5, 6)]) == [(0, 2), (3, 5), (6, 10)]
    assert subtract([(0, 4), (6, 10)], [(3, 7)]) == [(0, 3), (7, 10)]
    assert subtract([(2, 3)], [(0, 10)]) == []


def test_padding_and_joining_never_leak_into_a_skip():
    keep = build_keep_list([(9.9, 10), (20, 21)], 30, [(10, 20)], padding=0.5, join_gap=100)
    assert keep == [(9.4, 10), (20, 21.5)]


def test_keep_list_stays_inside_the_file():
    assert build_keep_list([(0.1, 9.9)], 10, [], 0.5, 0) == [(0, 10)]


def test_pause_is_never_longer_than_the_real_gap():
    assert pauses([(0, 1), (1.1, 2), (9, 10)], 0.3) == pytest.approx([0.1, 0.3, 0])
    assert pauses([], 0.3) == []


@pytest.mark.parametrize("text,seconds", [
    ("90", 90), ("1:30", 90), ("1:02:03.5", 3723.5), (" 0:05 ", 5), ("90:00", 5400), ("１：３０", 90),
])
def test_parse_time(text, seconds):
    assert parse_time(text) == seconds


@pytest.mark.parametrize("text", ["", "abc", "1:75", "1:60:00", "-5", "1:", "1:2:3:4"])
def test_parse_time_rejects(text):
    with pytest.raises(ValueError):
        parse_time(text)


@pytest.mark.parametrize("seconds", [0, 5, 90, 59.999, 3600, 3723.5, 10.05])
def test_time_round_trip(seconds):
    assert parse_time(format_time(seconds)) == seconds
