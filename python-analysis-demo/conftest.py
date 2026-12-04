import pytest

@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    # Every test writes backups, reports and scanner files into its own
    # temporary data folder, never into the user's real data folder.
    path = tmp_path / "data"
    monkeypatch.setenv("CODE_QUALITY_HOME", str(path))
    return path

@pytest.fixture(autouse=True)
def no_sandbox_build(monkeypatch):
    # Workflow tests never build Docker images; sandbox_image has its own tests.
    for module in ("improvement", "approval"):
        monkeypatch.setattr(f"{module}.prepare_sandbox", lambda project_root, config: config, raising=False)
