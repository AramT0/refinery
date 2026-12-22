import json
import pytest

from pathlib import Path
from datetime import datetime
from unittest.mock import patch

from core.paths import get_project_folder_name
from workflows.reporting import save_report

@pytest.mark.parametrize(
    "project_key, expected",
    [
        ("project-a", "project-a"),
        ("company:backend", "company%3Abackend"),
        ("company_backend", "company_backend"),
        ("Project-A", "%50roject-%41"),
        ("CON", "%43%4F%4E"),
        ("con", "%63on"),
        ("..", "%2E%2E"),
        ("com1", "%63om1")
    ]
)
def test_project_folder_name(project_key, expected):

    assert get_project_folder_name(project_key) == expected

@pytest.mark.parametrize(
    "project_key",
    [
        "",
        "a" * 256
    ]
)
def test_invalid_project_folder_length(project_key):

    with pytest.raises(
        ValueError,
        match="Invalid project folder name length."
    ):
        get_project_folder_name(project_key)

def write_source(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x = 10", encoding="utf-8")
    return path

def reports_of(project_root):
    return project_root.resolve() / ".refinery" / "reports"

def test_create_report(tmp_path):
    source = write_source(tmp_path / "example.py")
    report = {"score": 98, "passed": False}

    report_path = Path(save_report(report, str(tmp_path), str(source), "reports"))

    assert report_path.parent == reports_of(tmp_path) / "example.py"
    assert report_path.name.startswith("score_98.")
    assert json.loads(report_path.read_text(encoding="utf-8")) == report

def test_every_run_gets_its_own_report(tmp_path):
    source = write_source(tmp_path / "example.py")

    first_path = save_report({"score": 98}, str(tmp_path), str(source), "reports")
    second_path = save_report({"score": 98}, str(tmp_path), str(source), "reports")

    # The returned path always belongs to this run.
    assert first_path != second_path
    assert len(list(reports_of(tmp_path).rglob("*.json"))) == 2

def test_report_name_collision(tmp_path):
    source = write_source(tmp_path / "example.py")

    with patch("workflows.reporting.datetime") as mock_datetime:
        mock_datetime.now.return_value = datetime(2026, 12, 2, 10, 30)

        first_path = Path(save_report({"score": 98, "issues": ["A"]}, str(tmp_path), str(source), "reports"))
        second_path = Path(save_report({"score": 98, "issues": ["B"]}, str(tmp_path), str(source), "reports"))

    assert first_path.name == "score_98.20261202_103000.json"
    assert second_path.name == "score_98.20261202_103000_1.json"

def test_same_filename_in_two_folders(tmp_path):
    frontend = write_source(tmp_path / "frontend" / "utils.py")
    backend = write_source(tmp_path / "backend" / "utils.py")

    first_path = Path(save_report({"score": 98}, str(tmp_path), str(frontend), "reports"))
    second_path = Path(save_report({"score": 98}, str(tmp_path), str(backend), "reports"))

    assert first_path.parent == reports_of(tmp_path) / "frontend" / "utils.py"
    assert second_path.parent == reports_of(tmp_path) / "backend" / "utils.py"

def test_each_project_keeps_its_own_reports(tmp_path):
    first_source = write_source(tmp_path / "project-a" / "example.py")
    second_source = write_source(tmp_path / "project-b" / "example.py")

    first_path = Path(save_report({"score": 98}, str(tmp_path / "project-a"), str(first_source), "reports"))
    second_path = Path(save_report({"score": 98}, str(tmp_path / "project-b"), str(second_source), "reports"))

    assert first_path.parent == reports_of(tmp_path / "project-a") / "example.py"
    assert second_path.parent == reports_of(tmp_path / "project-b") / "example.py"

def test_source_outside_project_report(tmp_path):
    project_root = tmp_path / "project"
    project_root.mkdir()
    source = write_source(tmp_path / "outside.py")

    with pytest.raises(ValueError, match="Source file is outside the project directory."):
        save_report({"score": 98}, str(project_root), str(source), "reports")

    assert not (project_root / ".refinery").exists()
