"""Several languages in one analysis."""

from pathlib import Path
from unittest.mock import patch
import pytest
from analysis import run_analysis, run_project_analysis
from languages import get_language
from languages.javascript.files import is_script_test_file, why_script_is_skipped
from project_files import find_files, scan_python
from sonar import PermissionDenied
from sonar_details import get_sonar_details
from test_analysis import CONFIG, PROPERTIES, create_issue
from test_report_details import ANSWERS, measures, sonar_answers
from validation import validate_file_path

def create(root, *paths, content="x = 1;\n"):
    for path in paths:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(content, encoding="utf-8")

def analyzed(*paths):
    """SonarQube's answers when it analyzed exactly these files."""

    return {**ANSWERS, "/api/measures/component_tree": {
        "paging": {"total": len(paths)},
        "components": [
            {"path": path, "measures": measures(["1.0", "1.0", "1.0"], ncloc="1")} for path in paths
        ]
    }}

def analyze(root, answers, issues=(), config=CONFIG, file=None):
    with (
        patch("analysis.run_sonar_scan", return_value="task-url") as scan,
        patch("analysis.wait_for_analysis"),
        patch("analysis.get_sonar_issues", return_value=list(issues)),
        patch("analysis.get_sonar_details", get_sonar_details),
        sonar_answers(answers)
    ):
        if file:
            report = run_analysis(str(root / file), "shop", str(root), PROPERTIES, config)
        else:
            report = run_project_analysis(str(root), "shop", PROPERTIES, config)

    return report, Path(report["readable_report_path"]).read_text(encoding="utf-8"), scan

# ---------------------------------------------------------------------
# Finding files
# ---------------------------------------------------------------------

@pytest.mark.parametrize("path, language", [
    ("a.py", "python"), ("a.js", "javascript"), ("a.jsx", "javascript"), ("a.mjs", "javascript"),
    ("a.cjs", "javascript"), ("a.ts", "typescript"), ("a.tsx", "typescript"), ("a.mts", "typescript"),
    ("a.json", None), ("a.vue", None), ("a.JS", None)
])
def test_language_by_extension(path, language):
    assert get_language(path) == language

@pytest.mark.parametrize("path, expected", [
    ("src/cart.test.ts", True), ("src/cart.spec.jsx", True), ("e2e/cart.cy.js", True), ("src/a.test.mts", True),
    ("src/__tests__/cart.js", True), ("test/cart.js", True),
    ("src/cart.ts", False), ("src/latest.js", False), ("src/contest.ts", False), ("src/test.ts", False)
])
def test_script_test_files(path, expected):
    assert is_script_test_file(path) is expected

def test_files_are_found_by_role(tmp_path):
    create(
        tmp_path, "web/app.ts", "web/app.test.ts", "web/index.js", "old/legacy.js", "app.py",
        "node_modules/pkg/index.js", "dist/app.js", "build/app.js", ".next/app.js",
        "out/app.js", "coverage/prettify.js", "web/types.d.ts", "web/jquery.min.js"
    )

    found = find_files(tmp_path, exclude=["old"])
    scripts = found.by_language["javascript_typescript"]

    assert scripts.source_files == ["web/app.ts", "web/index.js"]
    assert scripts.test_files == ["web/app.test.ts"]
    assert scripts.excluded_files == ["old/legacy.js"]
    assert found.skipped_files == ["coverage/prettify.js", "out/app.js", "web/jquery.min.js", "web/types.d.ts"]
    assert found.not_analyzed == {}

def test_ts_files_that_are_not_typescript(tmp_path):
    (tmp_path / "video.ts").write_bytes(b"\x47\x40\x00\x10\x00" * 100)
    create(tmp_path, "german.ts", content='<?xml version="1.0"?>\n<!DOCTYPE TS>\n')
    create(tmp_path, "view.tsx", content="<div/>;\n")

    assert "does not contain source code" in why_script_is_skipped(tmp_path, "video.ts")
    assert find_files(tmp_path).collect("source_files") == ["view.tsx"]

def test_python_discovery_is_unchanged(tmp_path):
    create(tmp_path, "app.py", "web/app.ts")

    project_files, _ = scan_python(tmp_path)

    assert project_files.all_files == ["app.py"]

# ---------------------------------------------------------------------
# The project report
# ---------------------------------------------------------------------

def test_mixed_project_has_a_score_per_language(tmp_path):
    create(tmp_path, "app.py", "web/a.ts", "web/b.ts", "web/c.js", "web/a.test.ts")
    issues = [create_issue("web/a.ts", "HIGH", line=1), create_issue("web/a.test.ts")]

    report, text, scan = analyze(tmp_path, analyzed("app.py", "web/a.ts", "web/b.ts", "web/c.js"), issues)

    assert {name: item["score"] for name, item in report["languages"].items()} == {
        "python": 100, "javascript": 100, "typescript": 95
    }
    # (100 + 90 + 100 + 100) / 4: per file, not the average of the languages.
    assert report["project_score"] == 97
    assert report["complete"] is True
    assert report["unscored_issue_count"] == 1
    assert report["files"]["web/a.ts"]["language"] == "typescript"
    assert report["files"]["web/a.ts"]["imported_by"] == []
    assert report["files"]["web/a.ts"]["issues"][0]["code"] == "x = 1;"
    assert scan.call_args.args[0] == ["app.py", "web/a.ts", "web/b.ts", "web/c.js"]
    assert scan.call_args.kwargs["tests"] == ["web/a.test.ts"]
    assert "| TypeScript | 2 | 1 | 95 / 100 | Needs attention |" in text

def test_file_sonarqube_did_not_analyze_leaves_no_project_score(tmp_path):
    create(tmp_path, "app.py", "web/a.ts", "web/broken.ts")
    # Indexed, but without lines of code.
    answers = analyzed("app.py", "web/a.ts")
    answers["/api/measures/component_tree"]["components"].append({"path": "web/broken.ts", "measures": []})

    report, text, _ = analyze(tmp_path, answers)

    assert report["project_score"] is None
    assert report["passed"] is False
    assert report["status"] == "incomplete"
    assert "web/broken.ts" not in report["files"]
    assert report["languages"]["typescript"]["not_analyzed"][0]["files"] == ["web/broken.ts"]
    assert report["languages"]["python"] == {
        "display_name": "Python", "score": 100, "status": "clean", "complete": True,
        "file_count": 1, "total_issues": 0, "not_analyzed": [], "excluded_files": [], "skipped_file_count": 0
    }
    assert "## Not analyzed" in text and "web/broken.ts" in text
    assert "None" not in text
    assert "score_unknown." in report["report_path"]

def test_empty_script_is_not_missing(tmp_path):
    create(tmp_path, "web/a.ts")
    create(tmp_path, "web/empty.ts", content="\n")

    report, _, _ = analyze(tmp_path, analyzed("web/a.ts"))

    assert report["project_score"] == 100

def test_unknown_coverage_leaves_no_project_score(tmp_path):
    create(tmp_path, "app.py", "web/a.ts")
    denied = {**ANSWERS, "/api/measures/component_tree": PermissionDenied("HTTP 403")}

    report, text, _ = analyze(tmp_path, denied, [create_issue("web/a.ts", line=1)])

    assert report["project_score"] is None
    assert report["languages"]["python"]["score"] == 100
    assert report["languages"]["typescript"]["score"] is None
    # What SonarQube found is still shown.
    assert report["files"]["web/a.ts"]["total_issues"] == 1
    assert "User Token" in report["coverage_problem"]
    assert "**Not confirmed:**" in text

def test_too_many_scripts_do_not_stop_the_python_analysis(tmp_path):
    create(tmp_path, "app.py", "web/a.ts", "web/b.ts", "web/c.ts", "web/d.js", "web/a.test.ts")

    report, _, scan = analyze(tmp_path, analyzed("app.py", "web/d.js"), config={**CONFIG, "max_project_files": 3})

    assert scan.call_args.args[0] == ["app.py", "web/d.js"]
    assert scan.call_args.kwargs["tests"] == []
    assert report["project_score"] is None
    [group] = report["languages"]["typescript"]["not_analyzed"]
    assert group["file_count"] == 3
    assert "4 TypeScript files and the limit is 3" in group["reason"]

def test_script_with_a_comma_in_its_path(tmp_path):
    create(tmp_path, "app.py", "web/a,b.ts")

    report, _, scan = analyze(tmp_path, analyzed("app.py"))

    assert scan.call_args.args[0] == ["app.py"]
    assert "comma" in report["languages"]["typescript"]["not_analyzed"][0]["reason"]

def test_project_without_python(tmp_path):
    create(tmp_path, "a.ts")

    report, _, _ = analyze(tmp_path, analyzed("a.ts"))

    assert report["project_score"] == 100
    assert list(report["languages"]) == ["typescript"]

def test_project_without_source_files(tmp_path):
    create(tmp_path, "a.d.ts")

    with pytest.raises(ValueError, match="No JavaScript, Python or TypeScript source files"):
        analyze(tmp_path, ANSWERS)

def test_only_scripts_and_too_many_of_them(tmp_path):
    create(tmp_path, "a.ts", "b.ts")

    with pytest.raises(ValueError, match="limit is 1"):
        analyze(tmp_path, ANSWERS, config={**CONFIG, "max_project_files": 1})

# ---------------------------------------------------------------------
# One file
# ---------------------------------------------------------------------

def test_single_script(tmp_path):
    create(tmp_path, "web/a.ts")

    report, _, _ = analyze(tmp_path, analyzed("web/a.ts"), [create_issue("web/a.ts", "MEDIUM", line=1)], file="web/a.ts")

    assert report["score"] == 95
    assert report["parse_error"] is False

def test_single_script_sonarqube_did_not_analyze(tmp_path):
    create(tmp_path, "web/a.ts")

    report, text, _ = analyze(tmp_path, analyzed("web/other.ts"), file="web/a.ts")

    assert report["parse_error"] is True
    assert report["passed"] is False
    assert report["status"] == "needs_attention"
    assert "SonarQube did not analyze it" in text and "Python" not in text

def test_single_generated_script_is_refused(tmp_path):
    create(tmp_path, "types.d.ts")

    with pytest.raises(ValueError, match="generated"):
        analyze(tmp_path, ANSWERS, file="types.d.ts")

# ---------------------------------------------------------------------
# A run on Python leaves the others alone
# ---------------------------------------------------------------------

def test_scripts_are_accepted_but_are_no_python_project(tmp_path):
    create(tmp_path, "a.ts")

    assert validate_file_path(str(tmp_path / "a.ts"), tmp_path.resolve()).name == "a.ts"

    with pytest.raises(ValueError, match="No Python source files"):
        scan_python(tmp_path)

def test_analysis_during_an_improvement_leaves_scripts_out(tmp_path):
    create(tmp_path, "app.py", "web/a.ts")

    with (
        patch("analysis.run_sonar_scan", return_value="task-url") as scan,
        patch("analysis.wait_for_analysis"),
        patch("analysis.get_sonar_issues", return_value=[])
    ):
        report = run_project_analysis(
            str(tmp_path), "shop", PROPERTIES, {**CONFIG, "target": "python"}, *scan_python(tmp_path)
        )

    assert scan.call_args.args[0] == ["app.py"]
    assert report["project_score"] == 100
    assert list(report["languages"]) == ["python"]
