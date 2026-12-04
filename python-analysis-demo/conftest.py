import pytest

@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    # Every test writes backups, reports and scanner files into its own
    # temporary data folder, never into the user's real data folder.
    path = tmp_path / "data"
    monkeypatch.setenv("CODE_QUALITY_HOME", str(path))
    return path
