import json
import time
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from core.config import SetupError
from workflows.report_details import get_file_status
from workflows.report_page import render_report
from services.sonar_data import parse_effort
from services.sonar_details import describe_condition, get_sonar_details, html_to_text
from stand_ins import fake_sonar
from test_analysis import CONFIG, create_issue, create_shop_project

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

    return patch("services.sonar_details.sonar_get", side_effect=get)

def real_details(issues=()):
    """A SonarQube stand-in whose details come from its (replaced) web API."""

    sonar = fake_sonar(issues)
    sonar.get_details.side_effect = lambda key, rules: get_sonar_details(BASE_URL, key, rules, 10)

    return sonar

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
    from workflows.analyze import run_project_analysis

    project_root = tmp_path / "project"
    create_shop_project(project_root)

    with sonar_answers(answers):
        return run_project_analysis(str(project_root), "shop", real_details(issues), config)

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
    assert details["quality_gate_problems"] == []
    # The text stops before the example code.
    assert details["rules"] == {"python:S1481": {
        "name": "Unused local variables should be removed", "why": "Dead code is confusing."
    }}

def gate_condition(metric, comparator, limit, actual, status="ERROR"):
    condition = {"status": status, "metricKey": metric, "comparator": comparator, "errorThreshold": limit}

    return condition if actual is None else {**condition, "actualValue": actual}

@pytest.mark.parametrize("condition, problem", [
    (("new_violations", "GT", "0", "3"), "Issues on new code: 3 (at most 0 allowed)."),
    (("new_duplicated_lines_density", "GT", "3", "4.5"), "Duplicated lines on new code: 4.5% (at most 3% allowed)."),
    (("security_hotspots_reviewed", "LT", "100", "0.0"), "Reviewed security hotspots: 0.0% (at least 100% required)."),
    (("security_rating", "GT", "1", "4"), "Security rating: D (A or better required)."),
    (("ncloc", "GT", "1000", None), "Ncloc: unknown (at most 1000 allowed).")
])
def test_failed_gate_conditions_are_described(condition, problem):
    assert describe_condition(gate_condition(*condition)) == problem

def test_report_says_why_the_quality_gate_failed(tmp_path):
    # As SonarQube answered for Refinery itself.
    gate = {"projectStatus": {"status": "ERROR", "conditions": [
        gate_condition("new_coverage", "LT", "80", "0.0"),
        gate_condition("new_violations", "GT", "0", "0", status="OK")
    ]}}
    report = analyze_shop(tmp_path, [], {**ANSWERS, "/api/qualitygates/project_status": gate})
    problem = "Coverage on new code: 0.0% (at least 80% required)."

    assert report["sonar_quality_gate"] == "ERROR"
    assert report["sonar_quality_gate_problems"] == [problem]
    text = Path(report["readable_report_path"]).read_text(encoding="utf-8")
    assert f"  - {problem}\n- **Test coverage:** Refinery sent no test coverage to SonarQube" in text

def test_report_says_which_coverage_was_sent(tmp_path):
    project_root = tmp_path / "project"
    project_root.mkdir()
    (project_root / "coverage.xml").write_text(
        f'<coverage timestamp="{int(time.time() + 60)}"><class filename="shop/pricing.py">'
        '<lines><line number="1" hits="1"/></lines></class></coverage>', encoding="utf-8"
    )
    report = analyze_shop(tmp_path, [], config={**CONFIG, "coverage_report": "coverage.xml"})

    assert report["test_coverage"] == {"report": "coverage.xml", "file_count": 1, "problem": None}
    assert "Sent to SonarQube from coverage.xml (1 file(s))." in Path(report["readable_report_path"]).read_text(encoding="utf-8")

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
    from services.sonar_api import PermissionDenied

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
    ("2min", 2), ("1h30min", 90), ("1h", 60), ("1d2h", 600),
    ("1d 2h 5min", 605), (" 1h ", 60), ("", None), (None, None), ("soon", None)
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
    from workflows.analyze import run_analysis

    project_root = tmp_path / "project"
    create_shop_project(project_root)

    sonar = real_details([create_issue("shop/pricing.py", "MEDIUM", line=1)])

    with sonar_answers(ANSWERS):
        report = run_analysis(str(project_root / "shop/pricing.py"), "shop", str(project_root), sonar, CONFIG)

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
    from workflows.results import compare_issues

    def report(*keys):
        return {"files": {"a.py": {"issues": [{"key": key} for key in keys]}}}

    assert compare_issues(report("1", "2", "3"), report("3", "4")) == {"fixed": 2, "remaining": 1, "new": 1}

def test_claude_gets_only_what_it_needs_to_fix_an_issue():
    from workflows.candidates import get_prompt_issues

    issue = {"rule": "r", "message": "m", "line": 1, "status": "OPEN", "impacts": [], "url": "http://x", "effort_minutes": 5}

    assert get_prompt_issues([issue]) == [{"rule": "r", "message": "m", "line": 1, "status": "OPEN", "impacts": []}]

# Older Python files have a form feed (a page break) between their parts.
# Editors, Python and SonarQube do not count it as a new line.
FORM_FEED = "import os\n\f\n# def a():\n#     pass\n\x85x = 1\r\ny = 2\n"

@pytest.mark.parametrize("line, code", [(1, "import os"), (3, "# def a():"), (6, "y = 2"), (7, None)])
def test_code_line_after_a_form_feed(tmp_path, line, code):
    from workflows.report_details import get_code_line, read_lines

    (tmp_path / "a.py").write_bytes(FORM_FEED.encode("utf-8"))

    assert get_code_line(read_lines(tmp_path, "a.py"), line) == code

@pytest.mark.parametrize("path, code", [
    ("a.py", FORM_FEED), ("a.js", "const a = '\u2028';\nf();\n// old();\n// old2();\nlet b = 1;\n")
])
def test_comment_block_after_an_unusual_character(path, code):
    from languages import find_language

    checker = find_language(path).fix_checker

    assert checker.get_comment_block(code, 3, path) == {3, 4}
    assert checker.get_comment_block(code, 5, path) == set()

def test_only_files_with_something_to_say_go_into_the_answer():
    from workflows.report_details import leave_out_clean_files

    files = {
        "clean.py": {"status": "clean", "issues": []},
        "small.py": {"status": "clean", "issues": [{"rule": "r"}]},
        "bad.py": {"status": "needs_attention", "issues": []}
    }
    report = {"project_score": 99, "files": files}
    answer = leave_out_clean_files(report)

    assert answer == {
        "project_score": 99, "files": {"small.py": files["small.py"], "bad.py": files["bad.py"]}, "clean_files_left_out": 1
    }
    assert len(report["files"]) == 3
