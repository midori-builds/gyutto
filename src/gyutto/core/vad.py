"""Speech detection with Silero VAD, run directly on ONNX Runtime (no PyTorch)."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from functools import lru_cache
from importlib.resources import files

import numpy as np

from .ranges import Range

RATE = 16000
WINDOW = 512  # samples per prediction: 32 ms
CONTEXT = 64  # samples of the previous window the model expects in front


@lru_cache(maxsize=1)
def _session():
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.inter_op_num_threads = opts.intra_op_num_threads = 1
    model = files("gyutto").joinpath("data/silero_vad.onnx").read_bytes()
    return ort.InferenceSession(model, opts, providers=["CPUExecutionProvider"])


def speech_probabilities(
    blocks: Iterable[np.ndarray], progress: Callable[[int], None] = lambda n: None
) -> tuple[np.ndarray, float]:
    """Take 16 kHz mono blocks; return one probability per window, and the duration."""
    session = _session()
    state = np.zeros((2, 1, 128), np.float32)
    context = np.zeros(CONTEXT, np.float32)
    rate = np.array(RATE, np.int64)
    rest = np.zeros(0, np.float32)
    probs: list[float] = []
    total = 0

    def run(audio: np.ndarray) -> None:
        nonlocal state, context
        for i in range(0, len(audio), WINDOW):
            window = audio[i : i + WINDOW]
            x = np.concatenate([context, window])[None]
            out, state = session.run(None, {"input": x, "state": state, "sr": rate})
            probs.append(float(out[0, 0]))
            context = window[-CONTEXT:]

    for block in blocks:
        total += len(block)
        audio = np.concatenate([rest, block.reshape(-1)])
        usable = len(audio) - len(audio) % WINDOW
        run(audio[:usable])
        rest = audio[usable:]
        progress(total)
    if len(rest):
        run(np.pad(rest, (0, WINDOW - len(rest))))
    return np.array(probs, np.float32), total / RATE


def probabilities_to_ranges(
    probs: np.ndarray, threshold: float = 0.5, min_speech: float = 0.09, min_silence: float = 0.1
) -> list[Range]:
    """Speech starts above the threshold and ends once it stays well below it."""
    step = WINDOW / RATE
    low = max(threshold - 0.15, 0.01)
    out: list[Range] = []
    start = quiet = None
    for i, p in enumerate(probs):
        if start is None:
            if p >= threshold:
                start, quiet = i, None
        elif p >= low:
            quiet = None
        else:
            if quiet is None:
                quiet = i
            if (i + 1 - quiet) * step >= min_silence:
                out.append((start * step, quiet * step))
                start = None
    if start is not None:
        out.append((start * step, (len(probs) if quiet is None else quiet) * step))
    return [(s, e) for s, e in out if e - s >= min_speech]
