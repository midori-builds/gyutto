import pytest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from gyutto.ui.edit_dialog import EditDialog


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def save_enabled(d):
    return d.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()


def test_skip_editor(app):
    d = EditDialog("ep", 1420, [(90, 180)])
    row = d.add_row()
    row.start.setText("21:00")
    assert not save_enabled(d)
    row.fill_end()
    assert row.end.text() == "22:30" and save_enabled(d)
    row.end.setText("20:00")
    assert not save_enabled(d)
    row.end.setText("22:00")
    assert d.skips() == [(90, 180), (1260, 1320)]
    d.remove_row(d.rows[0])
    assert d.skips() == [(1260, 1320)]


def test_empty_editor_saves_no_skips(app):
    d = EditDialog("ep", 1420, [])
    assert save_enabled(d) and d.skips() == []
