import json
import pytest

from pathlib import Path
from datetime import datetime
from unittest.mock import patch

from reporting import get_project_folder_name, save_report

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

def test_create_report(tmp_path):

    source = tmp_path / "example.py"
    source.write_text("x = 10", encoding="utf-8")

    report = {"score": 98, "passed": False}

    with patch("reporting.get_data_dir", return_value=tmp_path):

        report_path = Path(
            save_report(
                report,
                "project-a",
                str(tmp_path),
                str(source),
                "reports"
            )
        )

    assert report_path.exists()

    assert report_path.parent == (
        tmp_path / "reports" / "project-a" / "example.py"
    )

    assert report_path.name.startswith("score_98.")

    assert json.loads(
        report_path.read_text(encoding="utf-8")
    ) == report

def test_duplicate_report(tmp_path):

    source = tmp_path / "example.py"
    source.write_text("x = 10", encoding="utf-8")

    first_report = {"score": 98, "passed": False}
    second_report = {"passed": False, "score": 98}

    with patch("reporting.get_data_dir", return_value=tmp_path):

        first_path = save_report(
            first_report,
            "project-a",
            str(tmp_path),
            str(source),
            "reports"
        )

        second_path = save_report(
            second_report,
            "project-a",
            str(tmp_path),
            str(source),
            "reports"
        )

    # Every run gets its own report file, so the returned path always
    # belongs to this run.
    assert first_path != second_path

    reports = list(
        (tmp_path / "reports").rglob("*.json")
    )

    assert len(reports) == 2

def test_different_report_content(tmp_path):

    source = tmp_path / "example.py"
    source.write_text("x = 10", encoding="utf-8")

    first_report = {"score": 98, "passed": False}
    second_report = {"score": 100, "passed": True}

    with patch("reporting.get_data_dir", return_value=tmp_path):

        first_path = save_report(
            first_report,
            "project-a",
            str(tmp_path),
            str(source),
            "reports"
        )

        second_path = save_report(
            second_report,
            "project-a",
            str(tmp_path),
            str(source),
            "reports"
        )

    assert first_path != second_path

    reports = list(
        (tmp_path / "reports").rglob("*.json")
    )

    assert len(reports) == 2

def test_report_name_collision(tmp_path):

    source = tmp_path / "example.py"
    source.write_text("x = 10", encoding="utf-8")

    first_report = {"score": 98, "issues": ["Issue A"]}
    second_report = {"score": 98, "issues": ["Issue B"]}

    with patch("reporting.get_data_dir", return_value=tmp_path):

        with patch("reporting.datetime") as mock_datetime:

            mock_datetime.now.return_value = datetime(
                2026, 12, 2, 10, 30
            )

            first_path = Path(
                save_report(
                    first_report,
                    "project-a",
                    str(tmp_path),
                    str(source),
                    "reports"
                )
            )

            second_path = Path(
                save_report(
                    second_report,
                    "project-a",
                    str(tmp_path),
                    str(source),
                    "reports"
                )
            )

    assert first_path.name == "score_98.20261202_103000.json"

    assert second_path.name == "score_98.20261202_103000_1.json"

    assert first_path.exists()
    assert second_path.exists()

def test_nested_source_report(tmp_path):

    source_dir = tmp_path / "utils"
    source_dir.mkdir()

    source = source_dir / "helper.py"
    source.write_text("x = 10", encoding="utf-8")

    report = {"score": 98, "passed": False}

    with patch("reporting.get_data_dir", return_value=tmp_path):

        report_path = Path(
            save_report(
                report,
                "project-a",
                str(tmp_path),
                str(source),
                "reports"
            )
        )

    assert report_path.exists()

    assert report_path.parent == (
        tmp_path / "reports" / "project-a" / "utils" / "helper.py"
    )

def test_different_project_reports(tmp_path):

    first_project = tmp_path / "project-a"
    second_project = tmp_path / "project-b"

    first_project.mkdir()
    second_project.mkdir()

    first_source = first_project / "example.py"
    second_source = second_project / "example.py"

    first_source.write_text("x = 10", encoding="utf-8")
    second_source.write_text("x = 10", encoding="utf-8")

    report = {"score": 98, "passed": False}

    with patch("reporting.get_data_dir", return_value=tmp_path):

        first_path = Path(
            save_report(
                report,
                "project-a",
                str(first_project),
                str(first_source),
                "reports"
            )
        )

        second_path = Path(
            save_report(
                report,
                "project-b",
                str(second_project),
                str(second_source),
                "reports"
            )
        )

    assert first_path.exists()
    assert second_path.exists()

    assert first_path != second_path

    assert first_path.parent == (
        tmp_path / "reports" / "project-a" / "example.py"
    )

    assert second_path.parent == (
        tmp_path / "reports" / "project-b" / "example.py"
    )

    assert first_path.read_bytes() == second_path.read_bytes()

def test_same_filename_reports(tmp_path):

    frontend = tmp_path / "frontend"
    backend = tmp_path / "backend"

    frontend.mkdir()
    backend.mkdir()

    first_source = frontend / "utils.py"
    second_source = backend / "utils.py"

    first_source.write_text("x = 10", encoding="utf-8")
    second_source.write_text("x = 10", encoding="utf-8")

    report = {"score": 98, "passed": False}

    with patch("reporting.get_data_dir", return_value=tmp_path):

        first_path = Path(
            save_report(
                report,
                "project-a",
                str(tmp_path),
                str(first_source),
                "reports"
            )
        )

        second_path = Path(
            save_report(
                report,
                "project-a",
                str(tmp_path),
                str(second_source),
                "reports"
            )
        )

    assert first_path.exists()
    assert second_path.exists()

    assert first_path != second_path

    assert first_path.parent == (
        tmp_path / "reports" / "project-a" / "frontend" / "utils.py"
    )

    assert second_path.parent == (
        tmp_path / "reports" / "project-a" / "backend" / "utils.py"
    )

    assert first_path.read_bytes() == second_path.read_bytes()

    reports = list(
        (tmp_path / "reports").rglob("*.json")
    )

    assert len(reports) == 2

def test_source_outside_project_report(tmp_path):

    project_root = tmp_path / "project"
    project_root.mkdir()

    source = tmp_path / "outside.py"
    source.write_text("x = 10", encoding="utf-8")

    report = {"score": 98, "passed": False}

    with patch("reporting.get_data_dir", return_value=tmp_path):

        with pytest.raises(
            ValueError,
            match="Source file is outside the project directory."
        ):

            save_report(
                report,
                "project-a",
                str(project_root),
                str(source),
                "reports"
            )

    assert not (tmp_path / "reports").exists()