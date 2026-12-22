import pytest

@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    # Every test writes backups, reports and scanner files into its own
    # temporary data folder, never into the user's real data folder.
    path = tmp_path / "data"
    monkeypatch.setenv("REFINERY_HOME", str(path))
    # Tests never need the user's real token.
    monkeypatch.setenv("SONAR_TOKEN", "test-token")
    # Score settings from a developer's own plugin settings never leak in.
    for name in ("REFINERY_THRESHOLD", "REFINERY_WEIGHT_BLOCKER", "REFINERY_WEIGHT_HIGH",
                 "REFINERY_WEIGHT_MEDIUM", "REFINERY_WEIGHT_LOW", "REFINERY_WEIGHT_INFO"):
        monkeypatch.delenv(name, raising=False)
    return path

@pytest.fixture(autouse=True)
def no_sandbox_build(monkeypatch):
    # Workflow tests never build Docker images; test_sandbox_image.py does.
    for module in ("workflows.improve", "workflows.approve"):
        monkeypatch.setattr(f"{module}.prepare_sandbox", lambda project_root, config, containers: config)

    # The Claude CLI does not have to be installed to run the unit tests.
    monkeypatch.setattr("services.claude.find_claude", lambda: "claude")
