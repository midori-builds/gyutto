import time
import wave

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from gyutto.core.edits import CUT, Edit
from gyutto.core.pipeline import Job, Settings
from gyutto.ui.edit_dialog import EditDialog


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialog(app, tmp_path):
    path = tmp_path / "ep.wav"
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes((np.random.default_rng(0).normal(0, 3000, 16000 * 200)).astype("<i2").tobytes())
    subs = tmp_path / "ep.srt"
    subs.write_text("1\n00:00:20,000 --> 00:00:40,000\nhi\n\n2\n00:01:40,000 --> 00:02:00,000\nyo\n", "utf-8")
    job = Job(path)
    job.load()
    job.source = f"file:{subs}"
    d = EditDialog(job, Settings(padding=0))
    d.show()
    limit = time.time() + 10
    while not d.detected and time.time() < limit:
        app.processEvents()
    assert d.detected
    yield d
    d.session.saved = d.session.state
    d.reject()
    assert not d.preview.path.exists()


def drag(d, start, end):
    y = d.wave.height() // 2
    a, b = (QPoint(round(d.wave.x_at(t)), y) for t in (start, end))
    QTest.mousePress(d.wave, Qt.MouseButton.LeftButton, pos=a)
    QTest.mouseMove(d.wave, (a + b) / 2)
    QTest.mouseMove(d.wave, b)
    QTest.mouseRelease(d.wave, Qt.MouseButton.LeftButton, pos=b)


def test_mouse_editing(dialog):
    d = dialog
    assert d.session.keep == [(20, 40), (100, 120)]
    drag(d, 10, 30)
    QTest.keyClick(d.wave, Qt.Key.Key_C)
    assert d.session.keep[0] == (pytest.approx(30, abs=0.3), 40)
    assert len(d.rows) == 1
    drag(d, 120, 130)  # an edge, so this grows the region instead of selecting
    assert d.session.keep[-1] == (100, pytest.approx(130, abs=0.3))
    QTest.mouseClick(d.wave, Qt.MouseButton.LeftButton, pos=QPoint(round(d.wave.x_at(110)), 100))
    QTest.keyClick(d.wave, Qt.Key.Key_Delete)
    assert len(d.session.keep) == 1
    for _ in range(3):
        d.undo()
    assert d.session.keep == [(20, 40), (100, 120)] and not d.rows


def test_typed_editing(dialog):
    d = dialog
    d.new_start.setText("0:30")
    assert d.add_typed()
    assert d.session.edits == (Edit(30, 120, CUT),)
    d.rows[0].end.setText("1:45")
    d.rows[0].commit()
    assert d.session.edits == (Edit(30, 105, CUT),)
    d.rows[0].end.setText("nope")
    d.rows[0].commit()
    assert d.rows[0].end.text() == "1:45"
    d.trim_end.setText("1:50")
    d.commit_trim()
    assert d.session.keep == [(20, 30), (105, 110)]
