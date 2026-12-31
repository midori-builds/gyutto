import numpy as np
import pytest

from gyutto.core import media, music, pipeline
from gyutto.core.music import CHUNK, RATE, CleanedAudio, _from_model, _to_model
from tests.test_pipeline import episode, load  # noqa: F401  (fixture)


class Passthrough:
    """Stands in for the model: returns the audio unchanged and counts its runs."""

    runs = 0
    device = "test"

    def clean(self, audio):
        self.runs += 1
        return _from_model(_to_model(audio))


def blocks(audio, size=65536):
    return lambda: (audio[i:i + size] for i in range(0, len(audio), size))


def read(copy):
    return np.fromfile(copy.path, "<i2").reshape(-1, copy.channels) / 32767


@pytest.mark.parametrize("channels", [1, 2])
@pytest.mark.parametrize("size", [1000, 65536, 10**7])
def test_chunks_join_up_exactly(channels, size):
    t = np.arange(int(RATE * 13.3)) / RATE
    audio = np.stack([0.4 * np.sin(2 * np.pi * f * t) for f in (440, 660)[:channels]], 1).astype(np.float32)
    copy = CleanedAudio(channels)
    copy.fill([(0, 13.3)], blocks(audio, size), Passthrough())
    out = read(copy)
    assert out.shape == audio.shape
    middle = slice(5000, -5000)
    assert abs(out[middle] - audio[middle]).max() < 0.002


def test_only_new_chunks_are_cleaned():
    audio = np.zeros((CHUNK * 6, 2), np.float32)
    model, copy = Passthrough(), CleanedAudio(2)
    second = CHUNK / RATE
    copy.fill([(1.2 * second, 1.8 * second)], blocks(audio), model)
    assert copy.done == {1} and model.runs == 1
    copy.fill([(1.2 * second, 3.5 * second)], blocks(audio), model)
    assert copy.done == {1, 2, 3} and model.runs == 3
    path = copy.path
    copy.close()
    assert not path.exists()


def test_pipeline_with_music_removal(episode, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(music, "ensure_model", lambda *a: tmp_path)
    monkeypatch.setattr(music, "get_separator", lambda model: Passthrough())
    job = load(episode)
    pipeline.run(job, pipeline.Settings(format="WAV", padding=0, pause=0.5, remove_music=True))
    assert job.out_length == pytest.approx(4.5, abs=0.001)
    assert media.probe(job.output).audio[0].channels == 1


def test_bad_download_is_rejected(monkeypatch, tmp_path):
    bad = tmp_path / "bad.onnx"
    bad.write_bytes(b"not a model")
    monkeypatch.setattr(music, "MODEL_URL", bad.as_uri())
    with pytest.raises(media.MediaError, match="correctly"):
        music.ensure_model()
    assert not list(music.model_path().parent.iterdir())


def test_simplified_model_gives_the_same_output(tmp_path):
    import onnxruntime as ort
    from onnx import TensorProto, helper, numpy_helper, save

    rng = np.random.default_rng(0)
    weights = [rng.uniform(0.5, 2, 4).astype(np.float32) for _ in range(4)]
    shape = ["batch_size", 4, 8, 8]
    graph = helper.make_graph(
        [helper.make_node("BatchNormalization", ["input", "s", "b", "m", "v"], ["output"], epsilon=1e-3)], "g",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, shape)],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT, shape)],
        [numpy_helper.from_array(w, n) for w, n in zip(weights, "sbmv")])
    path = tmp_path / "m.onnx"
    save(helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], ir_version=8), str(path))
    x = {"input": rng.normal(size=(1, 4, 8, 8)).astype(np.float32)}
    a, b = (ort.InferenceSession(str(p)).run(None, x)[0] for p in (path, music.simplify(path)))
    assert np.allclose(a, b, atol=1e-5)
