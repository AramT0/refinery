import json
import pytest
from workflows.analyze import run_project_analysis, group_issues_by_file
from project.scoring import calculate_project_score
from stand_ins import fake_sonar

CONFIG = {
    "threshold": 99,
    "max_wait_time": 60,
    "api_timeout": 10,
    "polling_interval": 2,
    "severity_weights": {"BLOCKER": 20, "HIGH": 10, "MEDIUM": 5, "LOW": 2, "INFO": 0},
    "report_dir": "reports",
    "max_project_files": 200
}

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

    sonar = fake_sonar(issues)
    report = run_project_analysis(str(project_root), "shop", sonar, CONFIG)

    return report, sonar.find_issues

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
    assert scan_args.args[2] == [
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

    assert first_report["report_path"] != second_report["report_path"]
    assert "_project" in first_report["report_path"]

    with open(first_report["report_path"], encoding="utf-8") as file:
        saved_report = json.load(file)

    assert "report_path" not in saved_report
    assert saved_report["project_score"] == first_report["project_score"]

def test_project_without_sources(tmp_path):
    (tmp_path / "test_only.py").write_text("def test_x():\n    pass\n", encoding="utf-8")

    with pytest.raises(ValueError, match="No Go, Java, JavaScript, Kotlin, PHP, Python or TypeScript source files found"):
        run_project_analysis(str(tmp_path), "shop", fake_sonar(), CONFIG)


# ---------------------------------------------------------------------
# Single file analysis: scope (BUG-05) and parse errors (BUG-02)
# ---------------------------------------------------------------------

def analyze_single(project_root, relative_path, config=CONFIG, issues=()):
    from workflows.analyze import run_analysis

    sonar = fake_sonar(issues)
    report = run_analysis(str(project_root / relative_path), "shop", str(project_root), sonar, config)

    return report, sonar.find_issues

@pytest.mark.parametrize("exclude, relative_path", [
    (["shop/pricing.py"], "shop/pricing.py"),
    (["shop"], "shop/pricing.py"),
    (["*/pricing.py"], "shop/pricing.py"),
    ([], ".hidden/tool.py"),
])
def test_single_file_out_of_scope_is_never_scanned(tmp_path, exclude, relative_path):
    project_root = tmp_path / "project"
    create_shop_project(project_root)
    (project_root / ".hidden").mkdir()
    (project_root / ".hidden" / "tool.py").write_text("x = 1\n", encoding="utf-8")

    with pytest.raises(ValueError, match="not analyzed"):
        analyze_single(project_root, relative_path, {**CONFIG, "exclude": exclude})

def test_single_file_exclude_does_not_cover_tests_or_other_files(tmp_path):
    project_root = tmp_path / "project"
    create_shop_project(project_root)
    config = {**CONFIG, "exclude": ["shop/cart.py", "tests"]}

    for relative_path in ("shop/pricing.py", "tests/test_pricing.py"):
        report, mock_scan = analyze_single(project_root, relative_path, config)

        assert mock_scan.called
        assert report["passed"] is True

def test_single_file_with_syntax_error_fails(tmp_path):
    project_root = tmp_path / "project"
    create_shop_project(project_root)

    report, _ = analyze_single(project_root, "broken.py")

    assert report["score"] == 100
    assert report["passed"] is False
    assert report["parse_error"] is True
    assert "line 1" in report["parse_error_reason"]

def test_single_file_that_cannot_be_decoded_fails(tmp_path):
    project_root = tmp_path / "project"
    create_shop_project(project_root)
    (project_root / "latin.py").write_bytes(b"x = '\x81'\n")

    report, _ = analyze_single(project_root, "latin.py")

    assert report["passed"] is False
    assert report["parse_error"] is True

@pytest.mark.parametrize("single_file", [True, False])
def test_results_are_read_before_another_run_can_replace_them(tmp_path, single_file):
    from contextlib import contextmanager
    from workflows.analyze import run_analysis

    project_root = tmp_path / "project"
    create_shop_project(project_root)
    sonar = fake_sonar()
    details = sonar.get_details.return_value
    kept = []
    calls = []

    @contextmanager
    def keep_results(project_key):
        kept.append(project_key)
        yield
        kept.clear()

    def record(name, result):
        return lambda *args, **kwargs: calls.append((name, list(kept))) or result

    sonar.keep_results.side_effect = keep_results
    sonar.find_issues.side_effect = record("issues", [])
    sonar.get_details.side_effect = record("details", details)

    if single_file:
        run_analysis(str(project_root / "shop/cart.py"), "shop", str(project_root), sonar, CONFIG)
    else:
        run_project_analysis(str(project_root), "shop", sonar, CONFIG)

    assert calls == [("issues", ["shop"]), ("details", ["shop"])]
