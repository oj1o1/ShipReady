import shutil
from pathlib import Path

import pytest

SAMPLES = Path(__file__).resolve().parents[1] / "samples" / "apps"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIPREADY_HOME", str(tmp_path / ".shipready"))
    for var in ("SHIPREADY_ALLOWED_GROUPS", "SHIPREADY_IDP_PUBKEY", "SHIPREADY_APP"):
        monkeypatch.delenv(var, raising=False)
    yield tmp_path


@pytest.fixture
def sample(tmp_path):
    def copy(name: str) -> Path:
        dest = tmp_path / "apps" / name
        shutil.copytree(SAMPLES / name, dest)
        return dest
    return copy
