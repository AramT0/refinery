import json
from unittest.mock import patch
import pytest
from project_workflow import run_project_analysis, group_issues_by_file
from scoring import calculate_project_score

CONFIG = {
    "threshold": 99,
    "max_wait_time": 60,
    "api_timeout": 10,
    "polling_interval": 2,
    "severity_weights": {"BLOCKER": 20, "HIGH": 10, "MEDIUM": 5, "LOW": 2, "INFO": 0},
    "report_dir": "reports",
    "max_project_files": 200
}

PROPERTIES = {"sonar.host.url": "http://localhost:9000"}

def create_issue(path, severity="LOW", line=3, project_key="shop"):
    return {
        "component": f"{project_key}:{path}",
        "rule": "python:S1481",
        "message": "Remove the unused local variable.",
        "line": line,
        "status": "OPEN",
        "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": severity}]
    }

def create_shop_project(root):
    files = {
        "shop/__init__.py": "",
        "shop/pricing.py": "def apply_discount(price, rate):\n    return price * (1 - rate)\n",
        "shop/cart.py": "from shop.pricing import apply_discount\n",
        "broken.py": "def broken(:\n",
        "tests/test_pricing.py": "from shop.pricing import apply_discount\n"
    }

    for relative_path, content in files.items():
        file_path = root / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")

def run_with_issues(tmp_path, issues):
    project_root = tmp_path / "project"
    create_shop_project(project_root)

    with (
        patch("project_workflow.run_sonar_scan") as mock_scan,
        patch("project_workflow.get_task_url", return_value="task-url"),
        patch("project_workflow.wait_for_analysis"),
        patch("project_workflow.get_sonar_issues", return_value=issues),
        patch("reporting.ENGINE_ROOT", tmp_path / "engine")
    ):
        report = run_project_analysis(str(project_root), "shop", PROPERTIES, CONFIG)

    return report, mock_scan

def test_group_issues_by_file():
    issues = [
        create_issue("shop/cart.py"),
        create_issue("shop/cart.py", line=5),
        create_issue("tests/test_cart.py")
    ]

    issues_by_file, unscored_issue_count = group_issues_by_file(
        issues, "shop", ["shop/cart.py", "shop/pricing.py"]
    )

    assert len(issues_by_file["shop/cart.py"]) == 2
    assert issues_by_file["shop/pricing.py"] == []
    assert unscored_issue_count == 1

@pytest.mark.parametrize("scores, expected", [
    ([100, 100], (100, True)),
    ([100, 98], (99, False)),
    ([99, 100, 100], (99, True)),
    ([100, 100, 100, 98], (99, False))
])
def test_project_score(scores, expected):
    file_reports = {
        f"file_{index}.py": {"score": score, "passed": score >= 99}
        for index, score in enumerate(scores)
    }

    assert calculate_project_score(file_reports) == expected

def test_project_analysis_report(tmp_path):
    issues = [
        create_issue("shop/cart.py", "LOW"),
        create_issue("shop/pricing.py", "HIGH"),
        create_issue("tests/test_pricing.py", "LOW")
    ]

    report, mock_scan = run_with_issues(tmp_path, issues)

    # One scan with all source files and test files passed separately
    scan_args = mock_scan.call_args
    assert scan_args.args[0] == [
        "broken.py",
        "shop/__init__.py",
        "shop/cart.py",
        "shop/pricing.py"
    ]
    assert scan_args.kwargs["tests"] == ["tests/test_pricing.py"]

    assert report["files"]["shop/cart.py"]["score"] == 98
    assert report["files"]["shop/pricing.py"]["score"] == 90
    assert report["files"]["shop/__init__.py"]["score"] == 100
    assert report["unscored_issue_count"] == 1

    # (100 + 100 + 98 + 90) / 4 = 97
    assert report["project_score"] == 97
    assert report["passed"] is False
    assert report["total_penalty"] == 12

    cart = report["files"]["shop/cart.py"]
    assert cart["module"] == "shop.cart"
    assert cart["imports"] == ["shop/pricing.py"]

    pricing = report["files"]["shop/pricing.py"]
    assert pricing["imported_by"] == ["shop/cart.py"]
    assert pricing["tests"] == ["tests/test_pricing.py"]

def test_parse_error_file_fails(tmp_path):
    report, _ = run_with_issues(tmp_path, [])

    broken = report["files"]["broken.py"]

    assert broken["parse_error"] is True
    assert broken["score"] == 100
    assert broken["passed"] is False
    assert report["failed_files"] == ["broken.py"]
    assert report["dependency_graph"]["parse_errors"] == ["broken.py"]

def test_project_report_saved_and_reused(tmp_path):
    first_report, _ = run_with_issues(tmp_path, [])
    second_report, _ = run_with_issues(tmp_path, [])

    assert first_report["report_path"] == second_report["report_path"]
    assert "_project" in first_report["report_path"]

    with open(first_report["report_path"], encoding="utf-8") as file:
        saved_report = json.load(file)

    assert "report_path" not in saved_report
    assert saved_report["project_score"] == first_report["project_score"]

def test_project_without_sources(tmp_path):
    (tmp_path / "test_only.py").write_text("def test_x():\n    pass\n", encoding="utf-8")

    with pytest.raises(ValueError, match="No Python source files found"):
        run_project_analysis(str(tmp_path), "shop", PROPERTIES, CONFIG)
