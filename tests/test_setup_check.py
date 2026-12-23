from unittest.mock import MagicMock, patch
from core.config import SetupError
from workflows import setup_check
from workflows.setup_check import check, check_setup

def test_check_reports_setup_errors():
    def failing():
        raise SetupError("Docker is installed but not running.")

    assert check("Docker", failing) == {"name": "Docker", "ok": False, "detail": "Docker is installed but not running."}

def test_check_never_raises():
    def broken():
        raise KeyError("x")

    result = check("Broken", broken)

    assert result["ok"] is False
    assert "KeyError" in result["detail"]

def test_all_checks_pass(monkeypatch):
    for name in ("check_python", "check_data_dir", "check_token", "check_sonarqube", "check_ratings",
                 "check_scanner", "check_docker", "check_claude", "check_claude_sign_in"):
        monkeypatch.setattr(f"workflows.setup_check.{name}", lambda: "fine")

    result = check_setup()

    assert result["ready"] is True
    assert [item["name"] for item in result["checks"]] == [
        "Python", "Data folder", "Settings", "SonarQube token", "SonarQube server",
        "SonarQube ratings", "SonarScanner", "Docker", "Claude Code CLI", "Claude Code sign-in"
    ]

def test_missing_token_skips_server_and_sign_in_optional(monkeypatch):
    for name in ("check_python", "check_data_dir", "check_scanner", "check_docker", "check_claude"):
        monkeypatch.setattr(f"workflows.setup_check.{name}", lambda: "fine")

    def no_token():
        raise SetupError("SONAR_TOKEN is not configured.")

    monkeypatch.setattr("workflows.setup_check.check_token", no_token)
    sign_in = MagicMock()
    monkeypatch.setattr("workflows.setup_check.check_claude_sign_in", sign_in)

    result = check_setup(include_claude_sign_in=False)
    checks = {item["name"]: item for item in result["checks"]}

    assert result["ready"] is False
    assert checks["SonarQube server"]["detail"] == "Skipped until SONAR_TOKEN is set."
    sign_in.assert_not_called()

def test_sonarqube_check(monkeypatch):
    monkeypatch.setenv("SONAR_TOKEN", "token")
    responses = [MagicMock(json=lambda: {"status": "UP", "version": "26.1"}), MagicMock(json=lambda: {"valid": True})]

    with patch("workflows.setup_check.sonar_get", side_effect=responses):
        assert "token accepted" in setup_check.check_sonarqube()

def test_sonarqube_rejects_token(monkeypatch):
    monkeypatch.setenv("SONAR_TOKEN", "token")
    responses = [MagicMock(json=lambda: {"status": "UP"}), MagicMock(json=lambda: {"valid": False})]

    with patch("workflows.setup_check.sonar_get", side_effect=responses):
        result = check("SonarQube server", setup_check.check_sonarqube)

    assert result["ok"] is False
    assert "does not accept SONAR_TOKEN" in result["detail"]

def unreachable(*args, **kwargs):
    import requests

    try:
        raise requests.exceptions.ConnectionError("refused")
    except requests.exceptions.ConnectionError as cause:
        raise SetupError("SonarQube is not reachable at http://localhost:9000.") from cause

def docker_ps(stdout):
    return MagicMock(return_value=MagicMock(returncode=0, stdout=stdout))

def test_unreachable_with_running_container_says_still_starting(monkeypatch):
    monkeypatch.setattr("workflows.setup_check.subprocess.run", docker_ps("sonarqube\tsonarqube:community\trunning\n"))

    with patch("workflows.setup_check.sonar_get", side_effect=unreachable):
        result = check("SonarQube server", setup_check.check_sonarqube)

    assert "still starting" in result["detail"]

def test_unreachable_with_stopped_container_says_how_to_start(monkeypatch):
    monkeypatch.setattr("workflows.setup_check.subprocess.run", docker_ps("other\tpostgres:17\trunning\nshop-sonarqube-1\tsonarqube:community\texited\n"))

    with patch("workflows.setup_check.sonar_get", side_effect=unreachable):
        result = check("SonarQube server", setup_check.check_sonarqube)

    assert "docker start shop-sonarqube-1" in result["detail"]

def test_unreachable_without_container_points_to_quick_start(monkeypatch):
    monkeypatch.setattr("workflows.setup_check.subprocess.run", MagicMock(side_effect=FileNotFoundError))

    with patch("workflows.setup_check.sonar_get", side_effect=unreachable):
        result = check("SonarQube server", setup_check.check_sonarqube)

    assert "not reachable" in result["detail"]
    assert "quick start" in result["detail"]

def test_starting_status_says_still_starting():
    with patch("workflows.setup_check.sonar_get", return_value=MagicMock(json=lambda: {"status": "STARTING"})):
        result = check("SonarQube server", setup_check.check_sonarqube)

    assert "still starting" in result["detail"]


def test_invalid_settings_are_reported_not_raised(monkeypatch, data_dir):
    # BUG-11: a bad setting must leave check_setup usable.
    import json

    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "config.json").write_text(json.dumps({"threshold": 0}), encoding="utf-8")

    result = check("Settings", setup_check.check_settings)

    assert result["ok"] is False
    assert "threshold must be a whole number from 1 to 100" in result["detail"]

def ratings_answers(projects, measures_status):
    # The real sonar_get runs, so its handling of the status is tested too.
    def get(url, params=None, headers=None, timeout=None):
        if url.endswith("/api/components/search"):
            return MagicMock(status_code=200, ok=True, json=lambda: {"components": projects})

        assert params["component"] == projects[0]["key"]
        return MagicMock(status_code=measures_status, ok=measures_status == 200)

    return patch("services.sonar_api.requests.Session.get", side_effect=get)

def test_token_that_can_read_ratings():
    with ratings_answers([{"key": "shop"}], 200):
        assert check("SonarQube ratings", setup_check.check_ratings)["ok"] is True

def test_analysis_token_cannot_read_ratings():
    with ratings_answers([{"key": "shop"}], 403):
        result = check("SonarQube ratings", setup_check.check_ratings)

    assert result["ok"] is False
    assert "User Token" in result["detail"]

def test_ratings_are_not_known_before_the_first_analysis():
    with ratings_answers([], 200):
        result = check("SonarQube ratings", setup_check.check_ratings)

    assert result["ok"] is True
    assert "Not known yet" in result["detail"]

def test_missing_ratings_do_not_make_the_engine_unready(monkeypatch):
    for name in ("check_python", "check_data_dir", "check_token", "check_sonarqube",
                 "check_scanner", "check_docker", "check_claude"):
        monkeypatch.setattr(f"workflows.setup_check.{name}", lambda: "fine")

    with ratings_answers([{"key": "shop"}], 403):
        result = check_setup(include_claude_sign_in=False)

    failed = [item for item in result["checks"] if not item["ok"]]

    assert result["ready"] is True
    assert [(item["name"], item["optional"]) for item in failed] == [("SonarQube ratings", True)]

def test_docker_check_mentions_outdated_images(monkeypatch):
    monkeypatch.setattr("workflows.setup_check.ensure_docker", lambda: None)
    monkeypatch.setattr("workflows.setup_check.describe_outdated_images", lambda containers: "3 outdated images.")

    assert setup_check.check_docker().endswith("improvement run. 3 outdated images.")
