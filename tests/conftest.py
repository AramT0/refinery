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
    # Workflow tests never build Docker images; sandbox_image has its own tests.
    for module in ("improvement", "approval"):
        monkeypatch.setattr(f"{module}.prepare_sandbox", lambda project_root, config: config, raising=False)

    # The Claude CLI does not have to be installed to run the unit tests.
    monkeypatch.setattr("improvement.find_claude", lambda: "claude")
    monkeypatch.setattr("llm.find_claude", lambda: "claude")

@pytest.fixture(autouse=True)
def no_sonar_details(monkeypatch):
    # Analyses in unit tests never ask a real SonarQube for its ratings;
    # test_report_details.py sets its own answers.
    monkeypatch.setattr("analysis.get_sonar_details", lambda *args: {
        "project": None, "files": {}, "quality_gate": None, "rules": {}, "ratings_problem": None
    })
