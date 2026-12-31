"""Checks that a packaged copy has everything it needs. Run by packaging/check.py."""

from __future__ import annotations

import sys
import tempfile
import traceback
import wave
from pathlib import Path


def run(report: Path) -> int:
    lines, failed = [], False

    def step(name, action) -> None:
        nonlocal failed
        try:
            action()
            lines.append(f"ok      {name}")
        except Exception:
            failed = True
            lines.append(f"FAILED  {name}\n{traceback.format_exc()}")

    with tempfile.TemporaryDirectory() as folder:
        sound = Path(folder) / "test.wav"
        with wave.open(str(sound), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(16000)
            f.writeframes(bytes(16000 * 2 * 3))

        def export():
            from gyutto.core import media

            source = media.Source.of(sound, media.probe(sound).audio[0])
            media.export(source, [(0.5, 1.5)], 0, "MP3", Path(folder) / "out.mp3")

        def speech():
            from gyutto.core import media, vad

            source = media.Source.of(sound, media.probe(sound).audio[0])
            vad.speech_probabilities(media.decode(source, vad.RATE, 1))

        def music():
            import certifi
            import onnx  # noqa: F401

            if not Path(certifi.where()).exists():
                raise FileNotFoundError("certificates")

        def playback():
            try:
                import sounddevice  # noqa: F401
            except OSError:
                if sys.platform != "linux":  # Linux uses the system's own library
                    raise

        def window():
            from PySide6.QtWidgets import QApplication

            from gyutto.ui.main_window import MainWindow

            app = QApplication.instance() or QApplication([])
            w = MainWindow()
            w.show()
            app.processEvents()
            w.close()

        for name, action in (("read and save audio", export), ("speech detection", speech),
                             ("music removal parts", music), ("playback", playback), ("window", window)):
            step(name, action)
    report.write_text("\n".join(lines), encoding="utf-8")
    return int(failed)
