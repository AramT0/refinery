"""The improvement flow on JavaScript and TypeScript, with Docker, SonarQube and Claude replaced."""

import json
from pathlib import Path
from unittest.mock import patch
import pytest
from approval import apply_approved_changes
from file_manager import create_manifest
from improvement import check_candidate, find_regression, find_removed_comments, improve_project
from languages.javascript.files import KEY as SCRIPTS
from sandbox import TestRun as Run
from languages.javascript.node_runner import HIDDEN_CONFIG_FILES, run_from_node_output
from project.test_runs import run_project_baseline, run_project_tests_with_output
from sandbox import copy_project
from project.scanner import scan_files
from project_files import scan_scripts

LIMITS = {"image": "img", "memory": "2g", "cpus": "2", "pids_limit": 256, "tmpfs_size": "512m", "cleanup_timeout": 10}
CONFIG = {
    "threshold": 96, "max_attempts": 2, "max_files_per_run": 10, "max_context_chars": 8000,
    "max_project_files": 200, "llm_timeout": 120, "test_generation_max_attempts": 2,
    "project_test_timeout": 120, "report_dir": "reports", "max_wait_time": 1, "api_timeout": 1,
    "polling_interval": 1,
    "severity_weights": {"BLOCKER": 20, "HIGH": 10, "MEDIUM": 5, "LOW": 2, "INFO": 0},
    "sandbox": {"language": "javascript_typescript", "test_command": ["node"], "type_configs": ["tsconfig.json"], **LIMITS}
}
FILES = {
    "package.json": "{}",
    "src/price.ts": "// License: MIT\nexport function price(a: number): number {\n    var b = a;\n    return b;\n}\n",
    "src/plain.ts": "var x = 1;\nexport const plain = x;\n",
    "test/price.test.ts": 'import { price } from "../src/price";\n'
}
FIX = "<edit>\n<search>\n    var b = a;\n</search>\n<replace>\n    const b = a;\n</replace>\n</edit>\n"
PASSED = frozenset({"test/price.test.ts::price"})

def create(root, files=FILES):
    for path, content in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(content, encoding="utf-8", newline="")

    return root

class Server:
    """Every "var" is an issue; remembers what the last scan covered."""

    def __init__(self, root, unanalyzed=()):
        self.root, self.unanalyzed, self.sources = root, unanalyzed, []

    def scan(self, sources, *args, **kwargs):
        self.sources = [path for path in sources if path not in self.unanalyzed]
        return "task"

    def issues(self, base_url, project_key, timeout):
        return [
            {
                "rule": "typescript:S3504", "message": "No var.", "line": number, "status": "OPEN",
                "key": f"{path}:{number}", "component": f"{project_key}:{path}",
                "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]
            }
            for path in self.sources
            for number, line in enumerate((self.root / path).read_text(encoding="utf-8").splitlines(), 1)
            if line.strip().startswith("var ")
        ]

    def details(self, *args):
        files = {path: {"sonar_ratings": None, "measures": {"lines_of_code": 1}} for path in self.sources}
        return {"project": None, "files": files, "quality_gate": None, "rules": {}, "ratings_problem": None}

def good_run(**changes):
    return Run(**{
        "exit_code": 0, "report_complete": True, "passed_tests": PASSED, "passed_count": 1, "type_errors": [], **changes
    })

@pytest.fixture
def flow(tmp_path):
    root = create(tmp_path / "project")
    server = Server(root)

    with (
        patch("improvement.get_config", return_value=CONFIG),
        patch("approval.get_config", return_value=CONFIG),
        patch("analysis.run_sonar_scan", side_effect=server.scan),
        patch("analysis.wait_for_analysis"),
        patch("analysis.get_sonar_issues", side_effect=server.issues),
        patch("analysis.get_sonar_details", side_effect=server.details),
        patch("languages.javascript.node_runner.execute_container", side_effect=lambda *args: good_run()) as container,
        patch("improvement.call_llm", return_value=FIX) as claude
    ):
        yield root, server, container, claude

def read(root, path="src/price.ts"):
    return (root / path).read_text(encoding="utf-8")

def test_change_waits_for_approval_and_is_applied(flow):
    root, _, _, claude = flow
    result = improve_project(str(root), "key")

    assert result["status"] == "review_required"
    assert result["review_reason"] == "javascript_typescript"
    assert result["known_type_errors"] == 0
    assert [change["path"] for change in result["changes"]] == ["src/price.ts"]
    assert read(root) == FILES["src/price.ts"]
    assert "JavaScript and TypeScript code editor" in claude.call_args.args[3]
    assert "eslint-disable" in claude.call_args.args[0]

    skipped = {file["path"]: file["skipped_reason"] for file in result["files"]}
    assert skipped == {"src/price.ts": None, "src/plain.ts": "no_tests"}

    applied = apply_approved_changes(str(root), result["review_id"])

    assert applied["status"] == "completed", applied
    assert applied["issue_changes"] == {"fixed": 1, "remaining": 1, "new": 0}
    assert "const b" in read(root)
    assert Path(applied["backup_path"]).is_dir()

def test_new_type_error_is_rejected_and_explained(flow):
    root, _, container, claude = flow
    container.side_effect = [good_run()] + [good_run(type_errors=["src/price.ts: TS1 Bad."])] * 2
    result = improve_project(str(root), "key")

    assert result["status"] == "max_attempts_reached"
    assert [item["reason"] for item in result["rejected_candidates"]] == ["tests_failed"] * 2
    assert "TS1 Bad." in claude.call_args.args[0]
    assert read(root) == FILES["src/price.ts"]

def test_file_that_lost_its_test_is_not_applied(flow):
    root, _, _, _ = flow
    result = improve_project(str(root), "key")
    (root / "test/price.test.ts").write_text("", encoding="utf-8")
    applied = apply_approved_changes(str(root), result["review_id"])

    assert applied["status"] == "invalid_payload"
    assert "No project test" in applied["reason"]
    assert read(root) == FILES["src/price.ts"]

def test_worse_result_is_undone(flow):
    root, server, _, _ = flow
    result = improve_project(str(root), "key")
    scans = []

    def scan(sources, *args, **kwargs):
        scans.append(sources)
        # The scan after the change can no longer read the changed file.
        server.unanalyzed = ("src/price.ts",) if len(scans) == 2 else ()
        return server.scan(sources)

    with patch("analysis.run_sonar_scan", side_effect=scan):
        applied = apply_approved_changes(str(root), result["review_id"])

    assert applied["status"] == "rolled_back"
    assert read(root) == FILES["src/price.ts"]

def test_single_file(flow):
    root, server, _, _ = flow
    result = improve_project(str(root), "key", only=["src/plain.ts"])

    assert result["status"] == "no_eligible_files"

    server.unanalyzed = ("src/price.ts",)
    with pytest.raises(ValueError, match="src/price.ts cannot be improved"):
        improve_project(str(root), "key", only=["src/price.ts"])

def test_run_scans_once_before_the_first_change(flow):
    root, _, _, _ = flow

    with patch("improvement.scan_files", wraps=scan_files) as first, patch("analysis.scan_files", wraps=scan_files) as again:
        improve_project(str(root), "key")

    assert first.call_count == 1
    again.assert_not_called()

def test_file_of_a_nested_package_is_refused(flow):
    root, _, _, _ = flow
    create(root, {"tools/package.json": "{}", "tools/a.ts": ""})

    with pytest.raises(ValueError, match="a project of its own"):
        improve_project(str(root), "key", only=["tools/a.ts"])

def test_unconfirmed_analysis_stops_the_run(flow):
    root, server, _, claude = flow

    with (
        patch("analysis.get_sonar_details", return_value={**server.details(), "files": {}, "ratings_problem": "Use a User Token."}),
        pytest.raises(ValueError, match="Use a User Token")
    ):
        improve_project(str(root), "key")

    claude.assert_not_called()

def test_mixed_project_takes_python_unless_asked(flow):
    root, server, _, _ = flow
    create(root, {"app.py": "x = 1\n"})

    result = improve_project(str(root), "key", language=SCRIPTS)
    assert result["status"] == "review_required"
    assert result["other_language_files"] == 1

    with patch("improvement.run_project_baseline", return_value={"ok": False, "failed_tests": [], "output": ""}):
        result = improve_project(str(root), "key")

    assert result["other_language_files"] == 2

    with pytest.raises(ValueError, match="separate runs"):
        improve_project(str(root), "key", only=["app.py", "src/price.ts"])

# ---------------------------------------------------------------------
# Checks on one candidate
# ---------------------------------------------------------------------

@pytest.mark.parametrize("candidate, reason", [
    ("export function price(", "invalid_syntax"),
    (FILES["src/price.ts"], "unchanged"),
    (FILES["src/price.ts"].replace("price(a", "cost(a"), "api_break: price was removed"),
    (FILES["src/price.ts"].replace("var b = a;", "var b = a; // NOSONAR"), "suppression_added: // NOSONAR"),
    (FILES["src/price.ts"].replace("var", "const"), None)
])
def test_check_candidate(tmp_path, candidate, reason):
    _, graph = scan_scripts(str(create(tmp_path)), 10)

    assert check_candidate(FILES["src/price.ts"], candidate, "src/price.ts", graph)[1] == reason

def test_removed_comments():
    code = "// License\n\n// old();\n// more();\nf(); // why\n"
    issue = {"rule": "typescript:S125", "line": 3}

    assert find_removed_comments(code, "// License\n\nf(); // why\n", [issue], "a.ts") == []
    assert find_removed_comments(code, "f();\n", [issue], "a.ts") == ["// License", "// why"]

def test_file_without_a_report_is_a_regression():
    old = {"files": {"a.ts": {}, "b.ts": {}}, "total_penalty": 5, "project_score": 90, "failed_files": []}

    assert "b.ts" in find_regression(old, {**old, "files": {"a.ts": {}}})
    assert find_regression(old, {**old, "project_score": None}) is None

# ---------------------------------------------------------------------
# Sandbox
# ---------------------------------------------------------------------

def run_tests(root, container_run, **sandbox):
    project_files, _ = scan_scripts(str(root), 10)

    with patch("languages.javascript.node_runner.execute_container", return_value=container_run) as container:
        result = run_project_tests_with_output(str(root), project_files, {}, 10, {**CONFIG["sandbox"], **sandbox})

    return result, container.call_args.args[0]

def test_container_is_locked_down(tmp_path):
    (ok, _), command = run_tests(create(tmp_path), good_run())
    text = " ".join(command)

    assert ok
    for option in ("--network none", "--read-only", "--cap-drop ALL", "no-new-privileges", "target=/src,readonly"):
        assert option in text
    assert "SONAR" not in text

@pytest.mark.parametrize("changes, sandbox, ok", [
    ({"exit_code": 1, "failed_tests": frozenset({"t::a"})}, {}, False),
    ({"exit_code": 1, "failed_tests": frozenset({"t::a"})}, {"known_failures": ["t::a"]}, True),
    ({"exit_code": 2, "collect_errors": frozenset({"t"}), "failed_tests": frozenset({"t"})}, {"known_failures": ["t"]}, False),
    ({"passed_tests": frozenset()}, {"baseline_passed": sorted(PASSED)}, False),
    ({"type_errors": ["a: TS1 x"]}, {"known_type_errors": ["a: TS1 x"]}, True),
    ({"type_errors": ["a: TS1 x"]}, {"known_type_errors": []}, False),
    ({"type_errors": None}, {"known_type_errors": []}, False),
    ({"exit_code": None, "report_complete": False}, {}, False)
])
def test_verdicts(tmp_path, changes, sandbox, ok):
    assert run_tests(create(tmp_path), good_run(**changes), **sandbox)[0][0] is ok

def test_baseline_remembers_type_errors(tmp_path):
    project_files, _ = scan_scripts(str(create(tmp_path)), 10)

    with patch("languages.javascript.node_runner.execute_container", return_value=good_run(type_errors=["a: TS1 x"])):
        baseline = run_project_baseline(str(tmp_path), project_files, {}, 10, CONFIG["sandbox"], True)

    assert baseline["ok"] and baseline["type_errors"] == ["a: TS1 x"]
    assert baseline["passed_tests"] == sorted(PASSED)

@pytest.mark.parametrize("exit_code, statuses, expected", [
    (0, ["passed"], 0), (1, ["passed", "failed"], 1),
    # An error outside of any test, e.g. an unhandled rejection.
    (1, ["passed"], 2)
])
def test_exit_codes(exit_code, statuses, expected):
    tests = [{"fullName": str(number), "status": status} for number, status in enumerate(statuses)]
    report = {"testResults": [{"name": "/app/a.test.ts", "status": "x", "assertionResults": tests}]}

    assert run_from_node_output(0, f"T@exit {exit_code}\nT@report {json.dumps(report)}", "T@").exit_code == expected

def test_missing_report_is_a_failure():
    assert run_from_node_output(0, "T@exit 0", "T@").exit_code == 2

def test_copy_keeps_the_change_and_no_secrets(tmp_path):
    root = create(tmp_path / "project", {**FILES, ".env": "KEY=1", ".npmrc": "token", ".babelrc": "{}", "data.json": "{}"})
    project_files, _ = scan_scripts(str(root), 10)
    target = tmp_path / "copy"
    target.mkdir()
    copy_project(str(root), project_files, {"src/price.ts": "changed"}, target, HIDDEN_CONFIG_FILES)

    assert (target / "src/price.ts").read_text(encoding="utf-8") == "changed"
    assert (target / ".babelrc").exists() and (target / "data.json").exists()
    assert not (target / ".env").exists() and not (target / ".npmrc").exists()

def test_manifest_covers_scripts(tmp_path):
    assert set(create_manifest(str(create(tmp_path)), ["src/price.ts"])) == {"src/price.ts"}
