import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def private_data(tmp_path_factory, monkeypatch):
    """Never touch the real per-user data while testing."""
    monkeypatch.setenv("GYUTTO_DATA_DIR", str(tmp_path_factory.mktemp("data")))
