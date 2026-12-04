from unittest.mock import MagicMock, patch
from config import SetupError
import setup_check
from setup_check import check, check_setup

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
    for name in ("check_python", "check_data_dir", "check_token", "check_sonarqube",
                 "check_scanner", "check_docker", "check_claude", "check_claude_sign_in"):
        monkeypatch.setattr(f"setup_check.{name}", lambda: "fine")

    result = check_setup()

    assert result["ready"] is True
    assert [item["name"] for item in result["checks"]] == [
        "Python", "Data folder", "SonarQube token", "SonarQube server",
        "SonarScanner", "Docker", "Claude Code CLI", "Claude Code sign-in"
    ]

def test_missing_token_skips_server_and_sign_in_optional(monkeypatch):
    for name in ("check_python", "check_data_dir", "check_scanner", "check_docker", "check_claude"):
        monkeypatch.setattr(f"setup_check.{name}", lambda: "fine")

    def no_token():
        raise SetupError("SONAR_TOKEN is not configured.")

    monkeypatch.setattr("setup_check.check_token", no_token)
    sign_in = MagicMock()
    monkeypatch.setattr("setup_check.check_claude_sign_in", sign_in)

    result = check_setup(include_claude_sign_in=False)
    checks = {item["name"]: item for item in result["checks"]}

    assert result["ready"] is False
    assert checks["SonarQube server"]["detail"] == "Skipped until SONAR_TOKEN is set."
    sign_in.assert_not_called()

def test_sonarqube_check(monkeypatch):
    monkeypatch.setenv("SONAR_TOKEN", "token")
    responses = [MagicMock(json=lambda: {"status": "UP", "version": "26.1"}), MagicMock(json=lambda: {"valid": True})]

    with patch("setup_check.sonar_get", side_effect=responses):
        assert "token accepted" in setup_check.check_sonarqube()

def test_sonarqube_rejects_token(monkeypatch):
    monkeypatch.setenv("SONAR_TOKEN", "token")
    responses = [MagicMock(json=lambda: {"status": "UP"}), MagicMock(json=lambda: {"valid": False})]

    with patch("setup_check.sonar_get", side_effect=responses):
        result = check("SonarQube server", setup_check.check_sonarqube)

    assert result["ok"] is False
    assert "does not accept SONAR_TOKEN" in result["detail"]
