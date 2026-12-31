import wave

import numpy as np
import pytest

from gyutto.core import media, pipeline, vad
from gyutto.core.edits import Edit, Trim
from gyutto.core.pipeline import Job, Settings

RATE = 48000


@pytest.fixture
def episode(tmp_path):
    """20 s where each second has its own loudness, plus subtitles for two lines."""
    t = np.arange(RATE) / RATE
    tone = np.sin(2 * np.pi * 440 * t)
    audio = np.concatenate([tone * (i + 1) / 25 for i in range(20)])
    path = tmp_path / "第1話 100%d.wav"
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes((audio * 32767).astype("<i2").tobytes())
    subs = tmp_path / "subs.srt"
    subs.write_text("1\n00:00:02,000 --> 00:00:04,000\nあ\n\n2\n00:00:10,000 --> 00:00:12,000\nい\n", "utf-8")
    return Job(path, source=f"file:{subs}")


def load(job):
    source = job.source
    job.load()
    job.source = source
    return job


def read(path):
    return np.concatenate(list(media.decode(media.Source(path, 0, RATE, 1), RATE, 1)))[:, 0]


def test_cut_is_exact_whatever_the_block_size():
    audio = np.random.default_rng(0).normal(size=(5000, 2)).astype(np.float32)
    keep = [(0.1, 0.5), (0.55, 1.2), (3, 4)]

    def cut(size):
        blocks = (audio[i:i + size] for i in range(0, len(audio), size))
        return np.concatenate(list(media.cut_blocks(blocks, keep, 0.3, 1000)))

    whole = cut(5000)
    assert len(whole) == 400 + 50 + 650 + 300 + 1000
    assert np.array_equal(whole[10:390], audio[110:490])
    assert not whole[400:450].any()
    for size in (1, 7, 499, 500, 1024):
        assert np.array_equal(cut(size), whole)


@pytest.mark.parametrize("fmt", list(media.FORMATS))
def test_every_format(episode, fmt):
    job = load(episode)
    pipeline.run(job, Settings(format=fmt, padding=0, pause=0.5))
    assert job.output.suffix == media.FORMATS[fmt][0]
    assert job.out_length == pytest.approx(4.5, abs=0.001)
    assert media.probe(job.output).duration == pytest.approx(4.5, abs=0.1)
    assert not list(job.path.parent.glob(".gyutto-*"))


def test_right_audio_is_kept_and_skips_are_cut(episode):
    job = load(episode)
    job.edits = (Edit(3, 11),)
    pipeline.run(job, Settings(format="WAV", padding=0, pause=0))
    out = read(job.output)
    assert len(out) == 2 * RATE  # 2-3 s and 11-12 s
    assert abs(out[:RATE]).max() == pytest.approx(3 / 25, abs=0.002)
    assert abs(out[RATE:]).max() == pytest.approx(12 / 25, abs=0.002)


def test_reruns_replace_own_output_but_nothing_else(episode):
    job = load(episode)
    other = job.path.with_name(job.path.stem + " (condensed).wav")
    other.write_text("mine")
    pipeline.run(job, Settings(format="WAV"))
    first = job.output
    again = load(Job(job.path, source=job.source))  # as after restarting the app
    pipeline.run(again, Settings(format="WAV", padding=0))
    assert other.read_text() == "mine"
    assert again.output == first != other


def test_edits_are_remembered(episode):
    job = load(episode)
    job.edits = (Edit(3, 11),)
    pipeline.run(job, Settings())
    again = Job(job.path)
    again.load()
    assert again.edits == (Edit(3, 11),) and again.source == job.source


def test_cancel_leaves_nothing_behind(episode):
    job = load(episode)
    calls = iter([False] * 2)
    with pytest.raises(media.Cancelled):
        pipeline.run(job, Settings(), cancelled=lambda: next(calls, True))
    assert not list(job.path.parent.glob("*condensed*")) + list(job.path.parent.glob(".gyutto-*"))


def test_clear_errors(episode, tmp_path):
    job = load(episode)
    job.edits = (Edit(0, 20),)
    with pytest.raises(media.MediaError, match="cut all"):
        pipeline.run(job, Settings())
    broken = tmp_path / "broken.mkv"
    broken.write_bytes(b"nope")
    with pytest.raises(media.MediaError, match="Can't read"):
        media.probe(broken)


def test_silence_has_no_speech():
    probs, length = vad.speech_probabilities([np.zeros((16000 * 3, 1), np.float32)])
    assert length == 3 and vad.probabilities_to_ranges(probs) == []


def test_speech_ranges_from_probabilities():
    probs = np.array([0] * 10 + [0.9] * 20 + [0.4] * 5 + [0.9] * 5 + [0] * 10 + [0.9] + [0] * 5)
    assert vad.probabilities_to_ranges(probs) == [pytest.approx((10 * 0.032, 40 * 0.032))]


def test_folders_skip_our_own_output(tmp_path):
    for name in ("b.mkv", "a.MP4", "a (condensed).mp3", "a (condensed) 2.mp3", "notes.txt", "._b.mkv"):
        (tmp_path / name).touch()
    assert [p.name for p in pipeline.collect([tmp_path, tmp_path / "b.mkv"])] == ["a.MP4", "b.mkv"]


def test_keep_edits_and_trim(episode):
    job = load(episode)
    job.edits, job.trim = (Edit(6, 7, "keep"),), Trim(3, 11)
    pipeline.run(job, Settings(format="WAV", padding=0, pause=0))
    assert job.keep == [(3, 4), (6, 7), (10, 11)]
    again = Job(job.path)
    again.load()
    assert (again.edits, again.trim) == (job.edits, job.trim)


def test_skips_from_the_first_version_still_load(episode):
    import json
    from gyutto.core import store

    job = load(episode)
    store.save(job)
    f = store._file(job.path)
    data = json.loads(f.read_text("utf-8"))
    del data["edits"], data["trim"]
    f.write_text(json.dumps({**data, "skips": [[3, 11]]}), "utf-8")
    again = Job(job.path)
    again.load()
    assert again.edits == (Edit(3, 11),)
