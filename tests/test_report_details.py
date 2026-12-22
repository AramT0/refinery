import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from config import SetupError
from report_details import get_file_status, render_report
from sonar_details import get_sonar_details, html_to_text, parse_effort
from test_analysis import CONFIG, PROPERTIES, create_issue, create_shop_project

BASE_URL = "http://localhost:9000"

def measures(ratings, prefix="software_quality_", **others):
    names = ("reliability", "security", "maintainability")
    metrics = [f"{prefix}{name}_rating" for name in names]
    values = dict(zip(metrics, ratings)) | others

    return [{"metric": metric, "value": value} for metric, value in values.items()]

def sonar_answers(answers):
    """answers: {API path: content or exception}, as sonar_get would return them."""

    def get(url, headers, api_timeout, params=None):
        answer = answers[url.removeprefix(BASE_URL)]

        if callable(answer):
            answer = answer(params)

        if isinstance(answer, Exception):
            raise answer

        return MagicMock(json=lambda: answer)

    return patch("sonar_details.sonar_get", side_effect=get)

# As SonarQube 26.12 answered for a real project.
ANSWERS = {
    "/api/measures/component_tree": {
        "paging": {"pageIndex": 1, "pageSize": 500, "total": 2},
        "components": [
            {"path": "shop/pricing.py", "measures": measures(["3.0", "4.0", "1.0"], ncloc="16", complexity="5")},
            {"path": "shop/cart.py", "measures": measures(["1.0", "1.0", "1.0"], ncloc="1")}
        ]
    },
    "/api/measures/component": {
        "component": {"measures": measures(["3.0", "4.0", "1.0"], ncloc="17", duplicated_lines_density="2.5")}
    },
    "/api/qualitygates/project_status": {"projectStatus": {"status": "OK"}},
    "/api/rules/show": {"rule": {
        "name": "Unused local variables should be removed",
        "descriptionSections": [{"key": "root_cause", "content": "<p>Dead   code is\nconfusing.</p><h3>Example</h3><pre>x = 1</pre>"}]
    }}
}

def analyze_shop(tmp_path, issues, answers=ANSWERS, config=CONFIG):
    from analysis import run_project_analysis

    project_root = tmp_path / "project"
    create_shop_project(project_root)

    with (
        patch("analysis.run_sonar_scan", return_value="task-url"),
        patch("analysis.wait_for_analysis"),
        patch("analysis.get_sonar_issues", return_value=issues),
        patch("analysis.get_sonar_details", get_sonar_details),
        sonar_answers(answers)
    ):
        return run_project_analysis(str(project_root), "shop", PROPERTIES, config)

# ---------------------------------------------------------------------
# What SonarQube says
# ---------------------------------------------------------------------

def test_ratings_measures_and_rules_are_read():
    with sonar_answers(ANSWERS):
        details = get_sonar_details(BASE_URL, "shop", ["python:S1481", "python:S1481"], 10)

    assert details["files"]["shop/pricing.py"] == {
        "ratings": {"reliability": "C", "security": "D", "maintainability": "A"},
        "measures": {"lines_of_code": 16, "complexity": 5, "cognitive_complexity": 0, "duplicated_lines_percent": 0.0}
    }
    assert details["project"]["measures"]["duplicated_lines_percent"] == 2.5
    assert details["quality_gate"] == "OK"
    # The text stops before the example code.
    assert details["rules"] == {"python:S1481": {
        "name": "Unused local variables should be removed", "why": "Dead code is confusing."
    }}

def test_every_page_of_files_is_read():
    def page(params):
        first = (params["p"] - 1) * 500
        return {
            "paging": {"total": 501},
            "components": [
                {"path": f"f{index}.py", "measures": measures(["1.0"] * 3)}
                for index in range(first, min(first + 500, 501))
            ]
        }

    with sonar_answers({**ANSWERS, "/api/measures/component_tree": page}):
        assert len(get_sonar_details(BASE_URL, "shop", [], 10)["files"]) == 501

def test_older_server_without_the_new_ratings():
    def tree(params):
        if "software_quality" in params["metricKeys"]:
            return SetupError("HTTP 404")
        return {"paging": {"total": 1}, "components": [{"path": "a.py", "measures": [
            {"metric": "reliability_rating", "value": "2.0"},
            {"metric": "security_rating", "value": "1.0"},
            {"metric": "sqale_rating", "value": "5.0"}
        ]}]}

    with sonar_answers({**ANSWERS, "/api/measures/component_tree": tree}):
        details = get_sonar_details(BASE_URL, "shop", [], 10)

    assert details["files"]["a.py"]["ratings"] == {"reliability": "B", "security": "A", "maintainability": "E"}

@pytest.mark.parametrize("answer", [SetupError("HTTP 403"), [], {}, {"components": "x"}, {"rule": None}])
def test_missing_details_never_fail_the_analysis(tmp_path, answer):
    report = analyze_shop(tmp_path, [create_issue("shop/cart.py")], dict.fromkeys(ANSWERS, answer))

    assert report["total_issues"] == 1
    assert report["sonar_quality_gate"] is None
    assert report["files"]["shop/cart.py"]["issues"][0]["rule"] == "python:S1481"
    assert Path(report["readable_report_path"]).is_file()

def test_report_says_when_the_token_cannot_read_ratings(tmp_path):
    from sonar import PermissionDenied

    requests = []

    def denied(params):
        requests.append(params)
        return PermissionDenied("HTTP 403")

    report = analyze_shop(tmp_path, [create_issue("shop/cart.py")], {**ANSWERS, "/api/measures/component_tree": denied})
    text = Path(report["readable_report_path"]).read_text(encoding="utf-8")

    assert report["sonar_ratings"] is None
    assert "User Token" in report["sonar_ratings_problem"]
    assert "**No SonarQube ratings:** The SonarQube token is not allowed" in text
    # Asking for the older ratings would be refused as well.
    assert len(requests) == 1
    # The other details are still there.
    assert report["sonar_quality_gate"] == "OK"

def test_report_with_ratings_has_no_warning(tmp_path):
    report = analyze_shop(tmp_path, [])

    assert report["sonar_ratings_problem"] is None
    assert "No SonarQube ratings" not in Path(report["readable_report_path"]).read_text(encoding="utf-8")

@pytest.mark.parametrize("effort, minutes", [
    ("2min", 2), ("1h30min", 90), ("1h", 60), ("1d2h", 600), ("", None), (None, None), ("soon", None)
])
def test_parse_effort(effort, minutes):
    assert parse_effort(effort) == minutes

def test_long_rule_text_is_cut_at_a_word():
    text = html_to_text("<p>" + "word " * 200 + "</p>")

    assert len(text) <= 401
    assert text.endswith("word…")

# ---------------------------------------------------------------------
# Status of a file
# ---------------------------------------------------------------------

ALL_A = dict.fromkeys(("reliability", "security", "maintainability"), "A")

def file_report(score=100, parse_error=False, **severities):
    counts = dict.fromkeys(("BLOCKER", "HIGH", "MEDIUM", "LOW", "INFO"), 0) | severities
    return {"path": "a.py", "score": score, "severity_counts": counts, "parse_error": parse_error}

@pytest.mark.parametrize("report, ratings, expected", [
    (file_report(), ALL_A, "clean"),
    (file_report(score=95, MEDIUM=1), ALL_A, "can_improve"),
    (file_report(score=98, LOW=1), {**ALL_A, "reliability": "B"}, "needs_attention"),
    # SonarQube rated a real file with a BLOCKER maintainability issue A / A / A.
    (file_report(score=80, BLOCKER=1), ALL_A, "needs_attention"),
    (file_report(parse_error=True), ALL_A, "needs_attention"),
    # Without ratings the issues still count.
    (file_report(score=90, HIGH=1), None, "needs_attention"),
    (file_report(), None, "clean")
])
def test_file_status(report, ratings, expected):
    status, reasons = get_file_status(report, ratings, 96)

    assert status == expected
    assert bool(reasons) == (expected != "clean")

# ---------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------

def test_project_report_has_the_details(tmp_path):
    issue = {**create_issue("shop/pricing.py", "HIGH", line=2), "key": "k-1", "effort": "1h5min"}
    report = analyze_shop(tmp_path, [issue])
    pricing = report["files"]["shop/pricing.py"]

    assert report["sonar_ratings"] == {"reliability": "C", "security": "D", "maintainability": "A"}
    assert report["status"] == "needs_attention"
    assert pricing["status_reasons"] == ["reliability is rated C", "security is rated D", "1 HIGH issue"]
    assert pricing["effort_minutes"] == report["effort_minutes"] == 65
    assert pricing["issues"][0]["code"] == "return price * (1 - rate)"
    assert pricing["issues"][0]["severity"] == "HIGH"
    assert pricing["issues"][0]["rule_name"] == "Unused local variables should be removed"
    assert pricing["issues"][0]["url"] == f"{BASE_URL}/project/issues?id=shop&issues=k-1&open=k-1"
    # The score still works as before.
    assert pricing["score"] == 90

    # SonarQube finds nothing in a file it cannot parse: no rating is shown.
    assert report["files"]["broken.py"]["sonar_ratings"] is None
    assert report["files"]["broken.py"]["status"] == "needs_attention"

def test_readable_report_is_saved_next_to_the_json(tmp_path):
    issue = {**create_issue("shop/pricing.py", "HIGH", line=2), "key": "k-1", "effort": "5min"}
    report = analyze_shop(tmp_path, [issue])
    path = Path(report["readable_report_path"])
    text = path.read_text(encoding="utf-8")

    assert path.with_suffix(".json") == Path(report["report_path"])
    assert "| **Overall** | C | D | A |" in text
    assert "| shop/pricing.py | C | D | A | 90 | 1 | Needs attention |" in text
    assert "` return price * (1 - rate) `" in text
    assert "Dead code is confusing." in text
    # Most urgent file first.
    assert text.index("| shop/pricing.py") < text.index("| shop/cart.py")

    saved = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert saved["files"]["shop/pricing.py"]["issues"][0]["key"] == "k-1"

def test_text_from_the_project_cannot_break_the_page(tmp_path):
    issue = {**create_issue("shop/pricing.py", line=1), "message": "a | b <img src=x>\n# title [x](http://evil)"}
    report = analyze_shop(tmp_path, [issue])
    report["files"]["shop/pricing.py"]["issues"][0]["code"] = "x = `y` | ``z``"
    text = render_report("shop", report, CONFIG["severity_weights"])

    assert r"a \| b \<img src=x\> \# title \[x\](http://evil)" in text
    assert "``` x = `y` | ``z`` ```" in text

def test_single_file_report_has_the_details(tmp_path):
    from analysis import run_analysis

    project_root = tmp_path / "project"
    create_shop_project(project_root)

    with (
        patch("analysis.run_sonar_scan", return_value="task-url"),
        patch("analysis.wait_for_analysis"),
        patch("analysis.get_sonar_issues", return_value=[create_issue("shop/pricing.py", "MEDIUM", line=1)]),
        patch("analysis.get_sonar_details", get_sonar_details),
        sonar_answers(ANSWERS)
    ):
        report = run_analysis(str(project_root / "shop/pricing.py"), "shop", str(project_root), PROPERTIES, CONFIG)

    assert report["sonar_ratings"]["security"] == "D"
    assert report["issues"][0]["code"].startswith("def apply_discount")

    text = Path(report["readable_report_path"]).read_text(encoding="utf-8")
    assert "# Code quality report: shop/pricing.py" in text
    assert "Whole project" not in text
    assert "loses 5 point(s), but never goes below 0: **95**" in text

def test_whole_project_scoring_is_at_the_bottom(tmp_path):
    issues = [create_issue("shop/pricing.py", "BLOCKER"), create_issue("shop/cart.py", "MEDIUM"),
              create_issue("shop/cart.py", "MEDIUM")]
    report = analyze_shop(tmp_path, issues)
    text = Path(report["readable_report_path"]).read_text(encoding="utf-8")
    files, closing = text.split("## Whole project")

    # Scores 80, 90, 100 and 100: the average is 92.5.
    assert "| **Whole project** | **C** | **D** | **A** | **92** | **3** | **Needs attention** |" in files
    assert "| C | D | A | **92 / 100** | Needs attention |" in closing
    assert "| BLOCKER | 1 | 20 | 20 |" in closing
    assert "| MEDIUM | 2 | 5 | 10 |" in closing
    assert "| **Total** | **3** |  | **30** |" in closing
    assert "average of its 4 file score(s), rounded down: **92**" in closing
    # Nothing comes after it.
    assert "## " not in closing

# ---------------------------------------------------------------------
# Improvement runs
# ---------------------------------------------------------------------

def test_issues_are_compared_by_their_sonarqube_key():
    from improvement import compare_issues

    def report(*keys):
        return {"files": {"a.py": {"issues": [{"key": key} for key in keys]}}}

    assert compare_issues(report("1", "2", "3"), report("3", "4")) == {"fixed": 2, "remaining": 1, "new": 1}

def test_claude_gets_only_what_it_needs_to_fix_an_issue():
    from improvement import get_prompt_issues

    issue = {"rule": "r", "message": "m", "line": 1, "status": "OPEN", "impacts": [], "url": "http://x", "effort_minutes": 5}

    assert get_prompt_issues([issue]) == [{"rule": "r", "message": "m", "line": 1, "status": "OPEN", "impacts": []}]
