"""Music removal with an MDX-Net vocal model, run directly on ONNX Runtime.

The model works on fixed windows of about 6 seconds, so the file is treated as a
grid of chunks and only the chunks that contain something worth keeping are
cleaned. Results go to a temporary raw file with the same timeline as the
original, so changing a setting or a skip only cleans what's new.
"""

from __future__ import annotations

import hashlib
import json
import os
import ssl
import tempfile
import time
import urllib.request
import weakref
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import numpy as np

from .media import MediaError, Source
from .ranges import Range

MODEL_NAME = "UVR-MDX-NET-Voc_FT.onnx"
MODEL_URL = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/" + MODEL_NAME
MODEL_SHA256 = "534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111"

# Fixed by how this model was trained
RATE = 44100
N_FFT = 7680
HOP = 1024
FRAMES = 256
BINS = 3072
GAIN = 1.021
WINDOW = HOP * (FRAMES - 1)  # samples the model sees at once
MARGIN = N_FFT // 2 + 8 * HOP  # context on each side; its output is thrown away
CHUNK = WINDOW - 2 * MARGIN  # samples of finished audio per run, about 5.4 s

_HANN = np.hanning(N_FFT + 1)[:-1].astype(np.float32)


# --- model file ---------------------------------------------------------------

def model_path() -> Path:
    from .store import data_dir

    return data_dir() / "models" / MODEL_NAME


def ensure_model(
    progress: Callable[[float], None] = lambda f: None, check: Callable[[], None] = lambda: None
) -> Path:
    """Download the model the first time it's needed."""
    target = model_path()
    if target.exists():
        return target
    import certifi

    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".part", dir=target.parent)
    try:
        digest, got = hashlib.sha256(), 0
        with os.fdopen(fd, "wb") as f:
            try:
                with urllib.request.urlopen(MODEL_URL, timeout=30, context=context) as r:
                    size = int(r.headers.get("Content-Length") or 0)
                    while block := r.read(1 << 18):
                        check()
                        f.write(block)
                        digest.update(block)
                        got += len(block)
                        if size:
                            progress(got / size)
            except OSError as e:  # URLError, timeouts and dropped connections
                raise MediaError("Couldn't download the music removal model") from e
        if digest.hexdigest() != MODEL_SHA256:
            raise MediaError("The music removal model didn't download correctly")
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return target


# --- running it ---------------------------------------------------------------

def _to_model(audio: np.ndarray) -> np.ndarray:
    """(WINDOW, 2) samples -> (1, 4, BINS, FRAMES): left re/im, right re/im."""
    padded = np.pad(audio.T, ((0, 0), (N_FFT // 2, N_FFT // 2)), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT, axis=1)[:, ::HOP]
    spec = np.fft.rfft(frames * _HANN, axis=-1)[..., :BINS].transpose(0, 2, 1)
    x = np.stack([spec.real, spec.imag], axis=1).reshape(1, 4, BINS, FRAMES)
    x[:, :, :3] = 0  # as in training: no rumble
    return x.astype(np.float32)


def _from_model(y: np.ndarray) -> np.ndarray:
    parts = y.reshape(2, 2, BINS, FRAMES)
    spec = np.zeros((2, FRAMES, N_FFT // 2 + 1), np.complex64)
    spec[:, :, :BINS] = (parts[:, 0] + 1j * parts[:, 1]).transpose(0, 2, 1)
    frames = np.fft.irfft(spec, N_FFT, axis=-1) * _HANN
    out = np.zeros((2, WINDOW + N_FFT), np.float32)
    weight = np.zeros(WINDOW + N_FFT, np.float32)
    for i in range(FRAMES):
        s = slice(i * HOP, i * HOP + N_FFT)
        out[:, s] += frames[:, i]
        weight[s] += _HANN**2
    middle = slice(N_FFT // 2, N_FFT // 2 + WINDOW)
    return (out[:, middle] / weight[middle]).T


def simplify(model: Path) -> Path:
    """Make a copy Core ML can run whole on the GPU, with identical output.

    Core ML's current format has no BatchNormalization in ONNX Runtime, so the
    original gets split up and bounces between CPU and GPU. In a finished model
    that step is just a multiply and an add, so write it that way.
    """
    target = model.with_name(model.stem + ".simple1.onnx")
    if target.exists():
        return target
    import onnx
    from onnx import helper, numpy_helper

    net = onnx.load(str(model))
    graph = net.graph
    values = {t.name: t for t in graph.initializer}
    nodes = []
    for i, node in enumerate(graph.node):
        if node.op_type != "BatchNormalization":
            nodes.append(node)
            continue
        epsilon = next((a.f for a in node.attribute if a.name == "epsilon"), 1e-5)
        scale, bias, mean, var = (numpy_helper.to_array(values[n]).astype(np.float64) for n in node.input[1:5])
        factor = scale / np.sqrt(var + epsilon)
        for name, value in (("mul", factor), ("add", bias - mean * factor)):
            tensor = numpy_helper.from_array(value.astype(np.float32).reshape(1, -1, 1, 1), f"bn{i}_{name}")
            graph.initializer.append(tensor)
        nodes.append(helper.make_node("Mul", [node.input[0], f"bn{i}_mul"], [f"bn{i}_out"]))
        nodes.append(helper.make_node("Add", [f"bn{i}_out", f"bn{i}_add"], [node.output[0]]))
    del graph.node[:]
    graph.node.extend(nodes)
    used = {name for node in nodes for name in node.input}
    kept = [t for t in graph.initializer if t.name in used]
    del graph.initializer[:]
    graph.initializer.extend(kept)
    for value in (*graph.input, *graph.output):  # always one window at a time
        value.type.tensor_type.shape.dim[0].dim_value = 1
    fd, tmp = tempfile.mkstemp(suffix=".part", dir=target.parent)
    os.close(fd)
    try:
        onnx.save(net, tmp)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return target


def _backends(cache: Path) -> dict[str, list]:
    """Every way this machine might run the model, by the name shown to the user."""
    import onnxruntime as ort

    available = ort.get_available_providers()
    found: dict[str, list] = {"CPU": []}
    if "CUDAExecutionProvider" in available:
        found["GPU"] = ["CUDAExecutionProvider"]
    if "DmlExecutionProvider" in available:
        found["GPU (DirectML)"] = ["DmlExecutionProvider"]
    if "CoreMLExecutionProvider" in available:
        for label, units in (("GPU", "CPUAndGPU"), ("GPU + Neural Engine", "ALL")):
            folder = cache / f"coreml-{units}"
            folder.mkdir(parents=True, exist_ok=True)
            found[label] = [("CoreMLExecutionProvider", {
                "ModelFormat": "MLProgram", "MLComputeUnits": units,
                "RequireStaticInputShapes": "1", "ModelCacheDirectory": str(folder),
            })]
    return found


def _open(model: Path, providers: list):
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.log_severity_level = 4
    if "DmlExecutionProvider" in providers:  # required by DirectML
        opts.enable_mem_pattern = False
    return ort.InferenceSession(str(model), opts, providers=[*providers, "CPUExecutionProvider"])


def benchmark(model: Path) -> dict[str, tuple[float, float]]:
    """Seconds per window and error against the CPU, for each backend that works."""
    noise = np.random.default_rng(0).normal(0, 0.1, (WINDOW, 2)).astype(np.float32)
    feed = {"input": _to_model(noise)}
    results: dict[str, tuple[float, float]] = {}
    expected = None
    for name, providers in _backends(model.parent).items():  # the CPU comes first
        try:
            session = _open(model, providers)
            if providers:
                session.run(None, feed)  # the first run includes one-off setup
            start = time.perf_counter()
            output = session.run(None, feed)[0]
            seconds = time.perf_counter() - start
        except Exception:  # drivers fail in many ways; the CPU always works
            continue
        if expected is None:
            expected = output
        error = float(np.sqrt(np.mean((output - expected) ** 2) / np.mean(expected**2)))
        results[name] = (seconds, error if np.isfinite(error) else 1.0)
    return results


class Separator:
    """Runs the model the fastest correct way, measured once and remembered."""

    MAX_ERROR = 0.01  # differences this small are 40 dB below the voice

    def __init__(self, original: Path):
        import onnxruntime as ort

        model = simplify(original)
        memo = model.with_suffix(".json")
        backends = _backends(model.parent)
        key = [ort.__version__, *backends]
        try:
            saved = json.loads(memo.read_text(encoding="utf-8"))
            name = saved["use"] if saved["key"] == key else None
        except (OSError, ValueError, KeyError, TypeError):
            name = None
        if name not in backends:
            results = benchmark(model)
            name = min((n for n, (_, e) in results.items() if e <= self.MAX_ERROR),
                       key=lambda n: results[n][0])
            memo.write_text(json.dumps({"key": key, "use": name}), encoding="utf-8")
        try:
            self.session, self.device = _open(model, backends[name]), name
        except Exception:
            self.session, self.device = _open(model, []), "CPU"

    def clean(self, audio: np.ndarray) -> np.ndarray:
        """One window of stereo samples in, the same window without music out."""
        return _from_model(self.session.run(None, {"input": _to_model(audio)})[0]) * GAIN


_separator: Separator | None = None


def get_separator(model: Path) -> Separator:
    """Loading takes a few seconds, so keep it for the rest of the queue."""
    global _separator
    if _separator is None:
        _separator = Separator(model)
    return _separator


# --- cleaned copy of a file ---------------------------------------------------

def chunks_for(ranges: list[Range]) -> set[int]:
    found: set[int] = set()
    for start, end in ranges:
        found.update(range(int(start * RATE) // CHUNK, (max(int(end * RATE) - 1, 0)) // CHUNK + 1))
    return found


def windows(blocks: Iterable[np.ndarray], wanted: set[int]) -> Iterator[tuple[int, np.ndarray, int]]:
    """Cut a stream into (chunk number, window with context, real samples in it)."""
    if not wanted:
        return
    last, number = max(wanted), 0
    held = None
    blocks = iter(blocks)
    ended = False
    while number <= last:
        while not ended and (held is None or len(held) < WINDOW):
            parts, size = ([] if held is None else [held]), 0 if held is None else len(held)
            while size < WINDOW + CHUNK:  # gather a few, so we don't re-copy per block
                block = next(blocks, None)
                if block is None:
                    ended = True
                    break
                if held is None and not parts:
                    parts.append(np.zeros((MARGIN, block.shape[1]), np.float32))
                    size += MARGIN
                parts.append(block)
                size += len(block)
            if not parts:
                return
            held = np.concatenate(parts)
        real = min(CHUNK, len(held) - MARGIN)
        if real <= 0:
            return
        if number in wanted:
            window = held[:WINDOW]
            yield number, np.pad(window, ((0, WINDOW - len(window)), (0, 0))), real
        held = held[CHUNK:]
        number += 1


class CleanedAudio:
    """A music-free copy of one audio track, filled in as needed."""

    def __init__(self, channels: int):
        self.channels = channels
        self.done: set[int] = set()
        fd, name = tempfile.mkstemp(prefix="gyutto-", suffix=".raw")
        os.close(fd)
        self.path = Path(name)
        self.close = weakref.finalize(self, self.path.unlink, missing_ok=True)

    @property
    def source(self) -> Source:
        args = ("-f", "s16le", "-ar", str(RATE), "-ac", str(self.channels))
        return Source(self.path, 0, RATE, self.channels, args)

    def fill(
        self,
        ranges: list[Range],
        blocks: Callable[[], Iterable[np.ndarray]],
        separator: Separator,
        progress: Callable[[float], None] = lambda f: None,
        check: Callable[[], None] = lambda: None,
    ) -> None:
        """Clean every chunk that touches `ranges` and isn't cleaned yet."""
        missing = chunks_for(ranges) - self.done
        if not missing:
            return
        with open(self.path, "r+b") as f:
            for n, (number, window, real) in enumerate(windows(blocks(), missing), 1):
                check()
                stereo = window if self.channels == 2 else np.repeat(window, 2, axis=1)
                out = separator.clean(stereo)[MARGIN : MARGIN + real]
                if self.channels == 1:
                    out = out.mean(axis=1, keepdims=True)
                f.seek(number * CHUNK * self.channels * 2)
                f.write((np.clip(out, -1, 1) * 32767).astype("<i2").tobytes())
                self.done.add(number)
                progress(n / len(missing))
