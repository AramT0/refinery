from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from workflows.analyze import scan_project
from core.graph import DependencyGraph
from core.services import AssistantError
from services.file_manager import create_manifest
from workflows.apply_changes import apply_project_changes
from workflows.candidates import build_file_context, create_candidate, select_passing_candidates
from workflows.feedback import describe_rejection
from workflows.fix_checks import find_removed_comments
from workflows.improve import improve_project
from workflows.targets import select_target_files, prepare_attempt_targets
from stand_ins import fake_claude, fake_docker, fake_services, fake_sonar

def as_edits(responses):
    """
    Claude's answers for tests written with whole-file answers: each
    answer becomes one edit that replaces the whole source in the prompt
    (NO_CHANGES when it equals the source). Exceptions are raised.
    """

    answers = iter(responses)

    def answer(prompt, *args):
        response = next(answers)

        if isinstance(response, BaseException):
            raise response

        source = prompt.split("<source_code>\n", 1)[1].split("\n</source_code>", 1)[0]

        if response == source:
            return "NO_CHANGES\n"

        return f"<edit>\n<search>\n{source}</search>\n<replace>\n{response}</replace>\n</edit>\n"

    return answer

CONFIG = {
    "threshold": 96,
    "max_attempts": 2,
    "max_files_per_run": 10,
    "max_context_chars": 8000,
    "max_project_files": 200,
    "target": "python",
    "llm_timeout": 120,
    "test_generation_max_attempts": 2,
    "project_test_timeout": 120,
    "sandbox": {},
    "report_dir": "reports"
}

PRICING = (
    "RATE = 0.1\n\n"
    "def apply_discount(price, rate):\n"
    "    unused = 1\n"
    "    return price * (1 - rate)\n"
)

PRICING_FIXED = (
    "RATE = 0.1\n\n"
    "def apply_discount(price, rate):\n"
    "    return price * (1 - rate)\n"
)

CART = (
    "from shop.pricing import apply_discount\n\n"
    "def total(prices):\n"
    "    count = len(prices)\n"
    "    return sum(apply_discount(p, 0.1) for p in prices)\n"
)

CART_FIXED = (
    "from shop.pricing import apply_discount\n\n"
    "def total(prices):\n"
    "    return sum(apply_discount(p, 0.1) for p in prices)\n"
)

PROJECT_FILES = {
    "shop/__init__.py": "",
    "shop/pricing.py": PRICING,
    "shop/cart.py": CART,
    "shop/report.py": "def summary():\n    unused = 1\n    return 'ok'\n",
    "tests/test_cart.py": "from shop.cart import total\n\ndef test_total():\n    assert total([10]) == 9\n",
    "tests/test_pricing.py": "from shop.pricing import apply_discount\n"
}

def create_project(root):
    for relative_path, content in PROJECT_FILES.items():
        file_path = root / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8", newline="")

    return scan_project(root, CONFIG)

def create_report(scores, penalty=None):
    files = {
        path: {
            "score": score,
            "passed": score >= 96,
            "issues": [{"rule": "python:S1481", "line": 4}] if score < 100 else []
        }
        for path, score in scores.items()
    }

    return {
        "project_score": min(scores.values()),
        "passed": all(file["passed"] for file in files.values()),
        "total_penalty": penalty if penalty is not None else sum(100 - s for s in scores.values()),
        "failed_files": sorted(path for path, file in files.items() if not file["passed"]),
        "files": files,
        "report_path": "report.json"
    }

INITIAL_SCORES = {
    "shop/__init__.py": 100,
    "shop/pricing.py": 90,
    "shop/cart.py": 80,
    "shop/report.py": 90
}

FIXED_SCORES = {
    "shop/__init__.py": 100,
    "shop/pricing.py": 100,
    "shop/cart.py": 100,
    "shop/report.py": 90
}

# ---------------------------------------------------------------------
# Target selection and context
# ---------------------------------------------------------------------

def test_targets_sorted_by_score(tmp_path):
    _, graph = create_project(tmp_path)

    targets, skipped = select_target_files(create_report(INITIAL_SCORES), graph, CONFIG)

    assert targets == ["shop/cart.py", "shop/pricing.py", "shop/report.py"]
    assert skipped == {}

def test_file_with_only_issues_claude_left_is_not_chosen_again(tmp_path):
    _, graph = create_project(tmp_path)
    # pricing.py was changed in an earlier attempt and kept the same issue.
    attempted = {"shop/pricing.py": [{"rule": "python:S1481", "line": 9}]}

    targets, skipped = select_target_files(create_report(INITIAL_SCORES), graph, CONFIG, attempted_issues=attempted)

    assert "shop/pricing.py" not in targets
    assert skipped["shop/pricing.py"] == "left_unfixed"

def test_file_with_a_new_issue_is_retried(tmp_path):
    _, graph = create_project(tmp_path)
    report = create_report(INITIAL_SCORES)
    attempted = {"shop/pricing.py": [{"rule": "python:S1244", "line": 6}]}

    targets, skipped = select_target_files(report, graph, CONFIG, attempted_issues=attempted)

    assert "shop/pricing.py" in targets
    assert "shop/pricing.py" not in skipped

def test_max_files_per_run(tmp_path):
    _, graph = create_project(tmp_path)

    targets, skipped = select_target_files(
        create_report(INITIAL_SCORES),
        graph,
        {**CONFIG, "max_files_per_run": 1}
    )

    assert targets == ["shop/cart.py"]
    assert skipped["shop/pricing.py"] == "max_files_per_run"

def test_file_context(tmp_path):
    _, graph = create_project(tmp_path)

    cart_context = build_file_context(tmp_path, "shop/cart.py", graph, 8000)
    pricing_context = build_file_context(tmp_path, "shop/pricing.py", graph, 8000)

    assert "shop/pricing.py: RATE; apply_discount(price, rate)" in cart_context
    assert "Names used by other files (keep them and their signatures): total" in cart_context
    assert "Files that use this file: shop/cart.py, tests/test_pricing.py" in pricing_context
    assert "apply_discount" in pricing_context

def test_context_truncated(tmp_path):
    _, graph = create_project(tmp_path)

    context = build_file_context(tmp_path, "shop/cart.py", graph, 20)

    assert context.endswith("[context truncated]")

# ---------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------

@pytest.mark.parametrize("llm_response, expected_reason", [
    (PRICING_FIXED, None),
    (PRICING, "unchanged"),
    ("def apply_discount(price, rate)\n", "invalid_syntax"),
    ("RATE = 0.1\n\ndef discount(price, rate):\n    return price\n", "api_break: removed: apply_discount"),
])
def test_candidate_checks(tmp_path, llm_response, expected_reason):
    _, graph = create_project(tmp_path)

    claude = fake_claude(as_edits([llm_response]))
    candidate, reason = create_candidate(
        tmp_path, "shop/pricing.py", create_report(INITIAL_SCORES), graph, CONFIG, claude
    )

    assert reason == expected_reason
    assert (candidate is None) == (expected_reason is not None)

HEADER = "# Copyright (C) the authors\n# Released under the BSD License\n\n"

@pytest.mark.parametrize("llm_response, expected_reason", [
    # The header is not near the issue on line 4 (6 with the header).
    (PRICING_FIXED, "comments_removed: # Copyright (C) the authors; # Released under the BSD License"),
    (HEADER + PRICING_FIXED, None),
])
def test_candidate_must_keep_comments(tmp_path, llm_response, expected_reason):
    _, graph = create_project(tmp_path)
    (tmp_path / "shop/pricing.py").write_text(HEADER + PRICING, encoding="utf-8")
    report = create_report(INITIAL_SCORES)
    report["files"]["shop/pricing.py"]["issues"] = [{"rule": "python:S1481", "line": 6}]

    claude = fake_claude(as_edits([llm_response]))
    _, reason = create_candidate(tmp_path, "shop/pricing.py", report, graph, CONFIG, claude)

    assert reason == expected_reason

def test_comment_next_to_an_issue_may_go():
    source = "x = 1\n# TODO: remove\ny = 2\n"
    issues = [{"rule": "python:S1135", "line": 2}]

    assert find_removed_comments(source, "x = 1\ny = 2\n", issues, "a.py") == []
    assert find_removed_comments(source, "x = 1\ny = 2\n", [], "a.py") == ["# TODO: remove"]

@pytest.mark.parametrize("answer, expected_reason", [
    ("RATE = 0.1\n", "invalid_edits"),
    ("<search>\n  unused = 1\n</search>\n<replace>\n</replace>\n", "edit_not_found: unused = 1"),
    ("<search>\n    unused = 1\n</search>\n<replace>\n</replace>\n", None),
])
def test_candidate_from_edits(tmp_path, answer, expected_reason):
    _, graph = create_project(tmp_path)

    claude = fake_claude(answer)
    candidate, reason = create_candidate(
        tmp_path, "shop/pricing.py", create_report(INITIAL_SCORES), graph, CONFIG, claude
    )

    assert reason == expected_reason
    assert candidate == (PRICING_FIXED if expected_reason is None else None)

def test_rejected_answer_logged(tmp_path, caplog):
    _, graph = create_project(tmp_path)
    answer = "I could not fix this safely.\n" + "x" * 1000

    with caplog.at_level("WARNING"):
        create_candidate(tmp_path, "shop/pricing.py", create_report(INITIAL_SCORES), graph, CONFIG, fake_claude(answer))

    assert "invalid_edits" in caplog.text
    assert "I could not fix this safely." in caplog.text
    assert "x" * 1000 not in caplog.text

@pytest.mark.parametrize("reason, expected", [
    ("invalid_edits", "edit format"),
    ("edit_not_found: unused = 1", "unused = 1"),
    ("edit_ambiguous: return 0", "more than one place"),
])
def test_edit_rejections_explained(reason, expected):
    assert expected in describe_rejection(reason)

def test_rejection_for_removed_comments_explained():
    feedback = describe_rejection("comments_removed: # Copyright")

    assert "# Copyright" in feedback and "license" in feedback

def test_candidate_llm_failure(tmp_path):
    _, graph = create_project(tmp_path)

    claude = fake_claude(as_edits([AssistantError("Timed out.")]))
    candidate, reason = create_candidate(
        tmp_path, "shop/pricing.py", create_report(INITIAL_SCORES), graph, CONFIG, claude
    )

    assert candidate is None
    assert reason == "llm_failed"

def test_all_candidates_pass_together(tmp_path):
    project_files, _ = create_project(tmp_path)
    candidates = {"shop/cart.py": CART_FIXED, "shop/pricing.py": PRICING_FIXED}
    rejected = []

    with patch("workflows.candidates.run_project_tests_with_output", return_value=(True, "")) as mock_tests:
        passing = select_passing_candidates(tmp_path, project_files, candidates, CONFIG, fake_docker(), rejected)

    assert passing == candidates
    assert mock_tests.call_count == 1
    assert rejected == []

def test_failing_candidate_dropped(tmp_path):
    project_files, _ = create_project(tmp_path)
    candidates = {"shop/cart.py": CART_FIXED, "shop/pricing.py": "broken"}
    rejected = []

    def tests_pass(project_root, files, overrides, timeout, sandbox, containers):
        return overrides.get("shop/pricing.py") != "broken", "E   assert 0 == 1"

    with patch("workflows.candidates.run_project_tests_with_output", side_effect=tests_pass):
        passing = select_passing_candidates(tmp_path, project_files, candidates, CONFIG, fake_docker(), rejected)

    assert passing == {"shop/cart.py": CART_FIXED}
    assert rejected == [{"path": "shop/pricing.py", "reason": "tests_failed"}]

def test_candidates_failing_only_in_combination(tmp_path):
    project_files, _ = create_project(tmp_path)
    candidates = {"shop/cart.py": CART_FIXED, "shop/pricing.py": PRICING_FIXED}
    rejected = []

    def tests_pass(project_root, files, overrides, timeout, sandbox, containers):
        return len(overrides) == 1, ""

    with patch("workflows.candidates.run_project_tests_with_output", side_effect=tests_pass):
        passing = select_passing_candidates(tmp_path, project_files, candidates, CONFIG, fake_docker(), rejected)

    assert passing == {}
    assert {item["reason"] for item in rejected} == {"tests_failed_in_combination"}

# ---------------------------------------------------------------------
# Applying changes
# ---------------------------------------------------------------------

def apply(tmp_path, candidates, manifest, analysis_results):
    with patch("workflows.apply_changes.run_project_analysis", side_effect=analysis_results) as mock_analysis:
        result = apply_project_changes(
            tmp_path / "project",
            "shop",
            candidates,
            manifest,
            create_report(INITIAL_SCORES),
            fake_sonar(),
            CONFIG
        )

    return result, mock_analysis

def test_changes_applied_together(tmp_path):
    project_root = tmp_path / "project"
    create_project(project_root)
    candidates = {"shop/cart.py": CART_FIXED, "shop/pricing.py": PRICING_FIXED}
    manifest = create_manifest(project_root, candidates)

    (status, report, backup_path), _ = apply(
        tmp_path, candidates, manifest, [create_report(FIXED_SCORES)]
    )

    assert status == "completed"
    assert report["files"]["shop/cart.py"]["score"] == 100
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART_FIXED
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING_FIXED
    assert "score_80." in backup_path

def test_all_changes_rolled_back_when_penalty_increases(tmp_path):
    project_root = tmp_path / "project"
    create_project(project_root)
    candidates = {"shop/cart.py": CART_FIXED, "shop/pricing.py": PRICING_FIXED}
    manifest = create_manifest(project_root, candidates)

    worse_report = create_report(FIXED_SCORES, penalty=999)
    restored_report = create_report(INITIAL_SCORES)

    (status, report, _), mock_analysis = apply(
        tmp_path, candidates, manifest, [worse_report, restored_report]
    )

    assert status == "rolled_back"
    assert report == restored_report
    assert mock_analysis.call_count == 2
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING

def test_all_changes_rolled_back_on_error(tmp_path):
    project_root = tmp_path / "project"
    create_project(project_root)
    candidates = {"shop/cart.py": CART_FIXED, "shop/pricing.py": PRICING_FIXED}
    manifest = create_manifest(project_root, candidates)

    with pytest.raises(RuntimeError, match="Sonar down"):
        apply(tmp_path, candidates, manifest, RuntimeError("Sonar down"))

    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING

def test_nothing_applied_when_one_source_changed(tmp_path):
    project_root = tmp_path / "project"
    create_project(project_root)
    candidates = {"shop/cart.py": CART_FIXED, "shop/pricing.py": PRICING_FIXED}
    manifest = create_manifest(project_root, candidates)

    (project_root / "shop/pricing.py").write_text("# edited by the user\n", encoding="utf-8")

    (status, _, backup_path), mock_analysis = apply(tmp_path, candidates, manifest, [])

    assert status == "source_changed"
    assert backup_path is None
    mock_analysis.assert_not_called()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

# ---------------------------------------------------------------------
# Whole workflow
# ---------------------------------------------------------------------

REPORT_FIXED = "def summary():\n    return 'ok'\n"

REPORT_TESTS = (
    "from shop.report import summary\n\n"
    "def test_summary():\n"
    "    assert summary() == 'ok'\n"
)

# The files of the improvement workflow that use each function.
USERS = {
    "run_project_tests_with_output": ("candidates", "generated_tests"),
    "run_project_analysis": ("improve", "apply_changes")
}

@contextmanager
def patch_everywhere(name, side_effect):
    """Replaces a function in every file of the workflow with one and the same mock."""

    mock = MagicMock(side_effect=side_effect)
    first, second = USERS[name]

    with patch(f"workflows.{first}.{name}", mock), patch(f"workflows.{second}.{name}", mock):
        yield mock

def run_improve_project(
    tmp_path,
    llm_responses,
    analysis_results,
    tests_pass=True,
    generated_tests=None,
    only=None,
    config=CONFIG
):
    project_root = tmp_path / "project"
    create_project(project_root)

    # tests_pass: one result for every run, or a list with one per run.
    mock_tests = MagicMock(
        **({"side_effect": tests_pass} if isinstance(tests_pass, list) else {"return_value": tests_pass})
    )

    claude = fake_claude(as_edits(llm_responses))

    with (
        patch("workflows.improve.get_config", return_value=config),
        patch_everywhere("run_project_tests_with_output", lambda *args: (mock_tests(*args), "1 failed")),
        patch_everywhere("run_project_analysis", analysis_results),
        patch("workflows.generated_tests.generate_tests", side_effect=generated_tests or []) as mock_generate
    ):
        with baseline_through("workflows.improve", mock_tests):
            result = improve_project(str(project_root), "shop", fake_services(claude=claude), only)

    return result, claude.ask, mock_generate, mock_tests, project_root

def test_review_required_for_untested_file(tmp_path):
    result, mock_llm, mock_generate, mock_tests, project_root = run_improve_project(
        tmp_path,
        [CART_FIXED, PRICING_FIXED, REPORT_FIXED],
        [create_report(INITIAL_SCORES)],
        generated_tests=[REPORT_TESTS]
    )

    assert result["status"] == "review_required"
    assert mock_generate.call_count == 1
    assert mock_generate.call_args.args[1] == "shop.report"

    # Nothing is written before the user approves.
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART
    assert result["backup_paths"] == []

    assert [change["path"] for change in result["changes"]] == [
        "shop/cart.py", "shop/pricing.py", "shop/report.py"
    ]
    # The conversation gets the changed lines, not the whole files.
    assert result["changes"][0] == {
        "path": "shop/cart.py",
        "diff": (
            "@@ -1,5 +1,4 @@\n"
            " from shop.pricing import apply_discount\n"
            " \n"
            " def total(prices):\n"
            "-    count = len(prices)\n"
            "     return sum(apply_discount(p, 0.1) for p in prices)"
        )
    }
    assert result["generated_tests"] == [
        {"path": "tests_generated/test_shop_report.py", "source": "shop/report.py", "code": REPORT_TESTS}
    ]
    assert result["project_key"] == "shop"

    # The change set is kept under its review id for apply_approved_changes.
    from services.pending_reviews import load_review

    saved = load_review(result["review_id"], project_root)
    assert [change["proposed_code"] for change in saved["changes"]] == [CART_FIXED, PRICING_FIXED, REPORT_FIXED]
    assert all(change["original_hash"] for change in saved["changes"])
    assert saved["generated_tests"] == result["generated_tests"]
    assert saved["project_key"] == "shop"

    files = {file["path"]: file for file in result["files"]}
    assert files["shop/report.py"]["test_origin"] == "generated"
    assert files["shop/cart.py"]["test_origin"] == "existing"

    # The generated tests are part of every candidate test run.
    candidate_overrides = mock_tests.call_args_list[-1].args[2]
    assert "tests_generated/test_shop_report.py" in candidate_overrides

def test_failed_test_generation_skips_file(tmp_path):
    # Generated tests never import the module, so they are rejected.
    invalid_tests = "def test_x():\n    assert True\n"

    result, mock_llm, mock_generate, _, project_root = run_improve_project(
        tmp_path,
        [CART_FIXED, PRICING_FIXED],
        [create_report(INITIAL_SCORES), create_report(FIXED_SCORES)],
        generated_tests=[invalid_tests, invalid_tests]
    )

    # cart and pricing are applied automatically; report.py stays failing
    # and test generation is not repeated in the second loop.
    assert result["status"] == "no_eligible_files"
    assert mock_generate.call_count == 2
    assert mock_llm.call_count == 2

    # The retry is told why the first tests were rejected.
    feedbacks = [call.args[4] for call in mock_generate.call_args_list]
    assert feedbacks[0] is None
    assert "import the shop.report module" in feedbacks[1]

    files = {file["path"]: file for file in result["files"]}
    assert files["shop/cart.py"]["changed"] is True
    assert files["shop/report.py"]["skipped_reason"] == "test_generation_failed"
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART_FIXED

TESTED_INITIAL_SCORES = {**INITIAL_SCORES, "shop/report.py": 100}

def test_improve_project_completed(tmp_path):
    passing_scores = {path: 100 for path in INITIAL_SCORES}

    result, mock_llm, mock_generate, _, project_root = run_improve_project(
        tmp_path,
        [CART_FIXED, PRICING_FIXED],
        [create_report(TESTED_INITIAL_SCORES), create_report(passing_scores)]
    )

    assert result["status"] == "completed"
    assert result["passed"] is True
    assert result["initial_project_score"] == 80
    assert result["final_project_score"] == 100
    assert len(result["backup_paths"]) == 1
    mock_generate.assert_not_called()
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING_FIXED

def test_review_all_changes_reviews_files_with_tests(tmp_path):
    result, _, mock_generate, _, project_root = run_improve_project(
        tmp_path,
        [CART_FIXED, PRICING_FIXED],
        [create_report(TESTED_INITIAL_SCORES)],
        config={**CONFIG, "review_all_changes": True}
    )

    assert result["status"] == "review_required"
    assert [change["path"] for change in result["changes"]] == ["shop/cart.py", "shop/pricing.py"]
    assert result["generated_tests"] == []
    mock_generate.assert_not_called()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_issue_left_after_a_change_is_not_asked_about_again(tmp_path):
    # cart.py is fixed; pricing.py is changed but keeps its issue. In tests on
    # real projects a second request about such an issue never fixed it.
    after = {**TESTED_INITIAL_SCORES, "shop/cart.py": 100}

    result, mock_llm, _, _, _ = run_improve_project(
        tmp_path,
        [CART_FIXED, PRICING_FIXED],
        [create_report(TESTED_INITIAL_SCORES), create_report(after)],
        config={**CONFIG, "max_attempts": 3}
    )

    assert result["status"] == "no_eligible_files"
    assert result["attempts"] == 1
    assert mock_llm.call_count == 2

    files = {file["path"]: file for file in result["files"]}
    assert files["shop/pricing.py"]["changed"] is True
    assert files["shop/pricing.py"]["skipped_reason"] == "left_unfixed"

def test_failed_request_is_tried_again(tmp_path):
    result, mock_llm, _, _, _ = run_improve_project(
        tmp_path,
        [CART_FIXED, AssistantError("Timed out."), PRICING_FIXED],
        [
            create_report(TESTED_INITIAL_SCORES),
            create_report({**TESTED_INITIAL_SCORES, "shop/cart.py": 100}),
            create_report({**TESTED_INITIAL_SCORES, "shop/cart.py": 100, "shop/pricing.py": 100})
        ],
        config={**CONFIG, "max_attempts": 3}
    )

    assert result["status"] == "completed"
    assert mock_llm.call_count == 3

def test_rolled_back_change_retried_with_reason(tmp_path):
    initial = create_report(TESTED_INITIAL_SCORES)
    worse = create_report(TESTED_INITIAL_SCORES, penalty=999)

    result, mock_llm, _, _, _ = run_improve_project(
        tmp_path,
        [CART_FIXED, PRICING_FIXED] * 2,
        [initial, worse, initial, worse, initial]
    )

    assert result["rollbacks"] == 2
    assert {item["reason"] for item in result["rejected_candidates"]} == {"score_worse"}

    prompts = [call.args[0] for call in mock_llm.call_args_list]
    assert ["made the quality report worse" in prompt for prompt in prompts] == [False, False, True, True]

def test_improve_project_already_passed(tmp_path):
    passing_scores = {path: 100 for path in INITIAL_SCORES}

    result, mock_llm, _, _, _ = run_improve_project(tmp_path, [], [create_report(passing_scores)])

    assert result["status"] == "already_passed"
    mock_llm.assert_not_called()

def test_improve_project_baseline_failed(tmp_path):
    result, mock_llm, _, _, _ = run_improve_project(tmp_path, [], [], tests_pass=False)

    assert result["status"] == "baseline_failed"
    assert result["files"] == []
    mock_llm.assert_not_called()

def test_improve_project_max_attempts(tmp_path):
    # The LLM keeps returning invalid code, so nothing is applied.
    broken = "def broken(\n"

    result, mock_llm, _, _, project_root = run_improve_project(
        tmp_path,
        [broken] * 4,
        [create_report(TESTED_INITIAL_SCORES)]
    )

    assert result["status"] == "max_attempts_reached"
    assert result["attempts"] == 2
    assert mock_llm.call_count == 4
    assert {item["reason"] for item in result["rejected_candidates"]} == {"invalid_syntax"}
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

    # Only the second attempt's prompts say why the first was rejected.
    prompts = [call.args[0] for call in mock_llm.call_args_list]
    assert ["<previous_attempt>" in prompt for prompt in prompts] == [False, False, True, True]
    assert all("not valid code" in prompt for prompt in prompts[2:])

def test_unchanged_file_is_not_asked_again(tmp_path):
    # Claude keeps both files as they are: no retry presses for a change.
    result, mock_llm, _, _, project_root = run_improve_project(
        tmp_path,
        [CART, PRICING],
        [create_report(TESTED_INITIAL_SCORES)]
    )

    assert result["status"] == "no_eligible_files"
    assert result["attempts"] == 1
    assert mock_llm.call_count == 2

    files = {file["path"]: file for file in result["files"]}
    assert files["shop/cart.py"]["skipped_reason"] == "left_unfixed"
    assert files["shop/pricing.py"]["skipped_reason"] == "left_unfixed"
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_generated_tests_failing_on_original_code_are_retried_with_output(tmp_path):
    failing_tests = REPORT_TESTS.replace("'ok'", "'wrong'")

    result, _, mock_generate, _, _ = run_improve_project(
        tmp_path,
        [CART_FIXED, PRICING_FIXED, REPORT_FIXED],
        [create_report(INITIAL_SCORES)],
        tests_pass=[True, False, True, True],
        generated_tests=[failing_tests, REPORT_TESTS]
    )

    assert result["status"] == "review_required"
    feedback = mock_generate.call_args_list[1].args[4]
    assert "failed when run against the original code" in feedback
    assert "1 failed" in feedback

def test_generated_test_paths_unique_within_a_run(tmp_path):
    # "shop.checkout" and "shop_checkout" both map to test_shop_checkout.py.
    for relative_path in ("shop/__init__.py", "shop/checkout.py", "shop_checkout.py"):
        (tmp_path / relative_path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative_path).write_text("def f():\n    return 1\n", encoding="utf-8")

    project_files, graph = scan_project(tmp_path, CONFIG)
    targets = ["shop/checkout.py", "shop_checkout.py"]
    details = {"test_origins": {}, "skipped": {}}
    generated_tests = {}

    with patch(
        "workflows.targets.generate_project_tests",
        side_effect=lambda root, files, path, graph, config, services, test_path: (test_path, "")
    ):
        ready = prepare_attempt_targets(tmp_path, project_files, graph, targets, CONFIG, fake_services(), details, generated_tests)

    assert ready == targets
    assert len({test[0] for test in generated_tests.values()}) == 2


# ---------------------------------------------------------------------
# One file (improve_code)
# ---------------------------------------------------------------------

def test_only_the_named_file_is_improved(tmp_path):
    # cart.py still fails, but only pricing.py was asked for.
    after = {**TESTED_INITIAL_SCORES, "shop/pricing.py": 100}

    result, mock_llm, _, _, project_root = run_improve_project(
        tmp_path,
        [PRICING_FIXED],
        [create_report(TESTED_INITIAL_SCORES), create_report(after)],
        only=["shop/pricing.py"]
    )

    assert result["status"] == "completed"
    assert result["passed"] is True
    assert mock_llm.call_count == 1
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING_FIXED
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_failing_fix_retried_with_test_output(tmp_path):
    # The first fix fails the tests: it is tested once, not again alone,
    # and the retry prompt carries the end of the test output.
    after = {**TESTED_INITIAL_SCORES, "shop/pricing.py": 100}

    result, mock_llm, _, mock_tests, _ = run_improve_project(
        tmp_path,
        [PRICING_FIXED, PRICING_FIXED],
        [create_report(TESTED_INITIAL_SCORES), create_report(after)],
        tests_pass=[True, False, True],
        only=["shop/pricing.py"]
    )

    assert result["status"] == "completed"
    assert mock_tests.call_count == 3
    assert "The end of the test output:\n1 failed" in mock_llm.call_args_list[1].args[0]

def test_named_file_already_passing(tmp_path):
    # Other files fail, but the named one passes: nothing to do. The
    # file limit does not apply to a run on named files.
    result, mock_llm, _, _, _ = run_improve_project(
        tmp_path,
        [],
        [create_report(TESTED_INITIAL_SCORES)],
        only=["shop/report.py"],
        config={**CONFIG, "max_project_files": 1}
    )

    assert result["status"] == "already_passed"
    assert result["passed"] is True
    mock_llm.assert_not_called()

@pytest.mark.parametrize("path", ["tests/test_cart.py", "shop/missing.py"])
def test_named_file_must_be_a_source_file(tmp_path, path):
    with pytest.raises(ValueError, match="Not a source file"):
        run_improve_project(tmp_path, [], [], only=[path])

def test_large_file_skipped(tmp_path):
    project_root = tmp_path
    _, graph = create_project(project_root)

    (project_root / "shop/cart.py").write_text("x = 1\n" * 400, encoding="utf-8")

    targets, skipped = select_target_files(
        create_report(INITIAL_SCORES),
        graph,
        {**CONFIG, "max_file_size_kb": 1},
        project_root
    )

    assert skipped["shop/cart.py"] == "file_too_large"
    assert "shop/cart.py" not in targets


def baseline_through(module, mock_tests):
    """
    Routes the baseline through the run_project_tests mock, so the tests
    control it the same way and see it in call_args_list.
    """

    def baseline(root, files, overrides, timeout, sandbox, allow_known_failures, containers, passed_tests=None):
        # By default one test of every project test file ran and passed.
        if passed_tests is None:
            passed_tests = [f"{path}::test" for path in files.test_files]

        return {
            "ok": bool(mock_tests(root, files, overrides, timeout, sandbox, containers)),
            "known_failures": [],
            "passed_tests": passed_tests,
            "failed_tests": [],
            "output": ""
        }

    return patch(f"{module}.run_project_baseline", side_effect=baseline)


# ---------------------------------------------------------------------
# Comment protection with commented-out code (BUG-06)
# ---------------------------------------------------------------------

S125_SOURCE = (
    "# Copyright example\n"
    "import os\n"
    "\n"
    "x = 1\n"
    "\n"
    "# y = 2\n"
    "# y = y + 1\n"
    "z = 3\n"
    "# why z is 3\n"
)

def test_s125_allows_only_its_own_comment_block():
    issues = [{"rule": "python:S125", "line": 6}]
    without_code = "# Copyright example\nimport os\n\nx = 1\n\nz = 3\n# why z is 3\n"
    without_header = "import os\n\nx = 1\n\nz = 3\n# why z is 3\n"
    without_reason = "# Copyright example\nimport os\n\nx = 1\n\nz = 3\n"

    assert find_removed_comments(S125_SOURCE, without_code, issues, "a.py") == []
    assert find_removed_comments(S125_SOURCE, without_header, issues, "a.py") == ["# Copyright example"]
    assert find_removed_comments(S125_SOURCE, without_reason, issues, "a.py") == ["# why z is 3"]

def test_header_is_kept_next_to_an_issue():
    source = "#!/usr/bin/env python\n# Shop tools\nimport os\n"
    issues = [{"rule": "python:S1128", "line": 3}]

    assert find_removed_comments(source, "#!/usr/bin/env python\n", issues, "a.py") == ["# Shop tools"]

def test_header_todo_named_by_its_issue_may_go():
    source = "# TODO: rename\nimport os\n"
    issues = [{"rule": "python:S1135", "line": 1}]

    assert find_removed_comments(source, "import os\n", issues, "a.py") == []

def test_license_note_is_never_removed():
    source = "x = 1\n# SPDX-License-Identifier: MIT\n# old = 1\n"
    issues = [{"rule": "python:S125", "line": 2}, {"rule": "python:S1135", "line": 2}]

    assert find_removed_comments(source, "x = 1\n", issues, "a.py") == ["# SPDX-License-Identifier: MIT"]

def test_protected_comments_checked_without_issues():
    from workflows.fix_checks import find_removed_protected_comments

    assert find_removed_protected_comments(S125_SOURCE, "import os\n\nx = 1\n\nz = 3\n", "a.py") == ["# Copyright example"]
    assert find_removed_protected_comments(
        S125_SOURCE, "# Copyright example\nimport os\n\nx = 1\n\nz = 3\n", "a.py"
    ) == []


def test_failed_test_generation_frees_its_place(tmp_path):
    # TX-08: report.py comes first (lowest score) and fills the only
    # place of the attempt; its tests cannot be generated, so the next
    # failing file takes the place instead of the run ending.
    invalid_tests = "def test_x():\n    assert True\n"
    scores = {**INITIAL_SCORES, "shop/report.py": 70}

    result, mock_llm, mock_generate, _, project_root = run_improve_project(
        tmp_path,
        [CART_FIXED, PRICING_FIXED],
        [create_report(scores), create_report({**FIXED_SCORES, "shop/report.py": 70})],
        generated_tests=[invalid_tests, invalid_tests],
        config={**CONFIG, "max_files_per_run": 1}
    )

    files = {file["path"]: file for file in result["files"]}

    assert mock_generate.call_count == 2
    assert mock_llm.call_count >= 1
    assert files["shop/report.py"]["skipped_reason"] == "test_generation_failed"
    assert files["shop/cart.py"]["changed"] is True
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART_FIXED

def test_target_refill_is_bounded(tmp_path):
    # Every file needs generated tests and none can be generated: test
    # generation stops once more than max_files_per_run files failed.
    from workflows.targets import choose_attempt_targets, select_target_files

    report = create_report({"a.py": 50, "b.py": 60, "c.py": 70, "d.py": 80})
    graph = MagicMock()
    graph.parse_errors = []
    graph.files = set(report["files"])
    details = {"test_origins": {}, "skipped": {}}
    generated_tests = {}

    def prepare(root, files, graph, targets, config, services, details, generated):
        for path in targets:
            generated[path] = None
            details["skipped"][path] = "test_generation_failed"
        return []

    with patch("workflows.targets.prepare_attempt_targets", side_effect=prepare) as mock_prepare:
        targets = choose_attempt_targets(
            None, None, report, graph, {**CONFIG, "max_files_per_run": 2},
            fake_services(), details, generated_tests, None, {}
        )

    assert targets == []
    assert mock_prepare.call_count == 2
    assert sorted(generated_tests) == ["a.py", "b.py", "c.py", "d.py"]
    assert all(details["skipped"][path] == "test_generation_failed" for path in generated_tests)


# ---------------------------------------------------------------------
# An import is no evidence of tests (TX-05)
# ---------------------------------------------------------------------

def test_test_origin_needs_a_passing_test(tmp_path):
    from workflows.targets import get_test_origin

    _, graph = create_project(tmp_path)
    test_files = sorted(graph.tests_for["shop/pricing.py"])
    assert test_files

    passing = [f"{test_files[0]}::test_discount"]

    assert get_test_origin("shop/pricing.py", graph, passing) == "existing"
    # The test file imports the module, but none of its tests passed.
    assert get_test_origin("shop/pricing.py", graph, ["tests/test_other.py::test_x"]) == "generated"
    assert get_test_origin("shop/pricing.py", graph, []) == "generated"
    assert get_test_origin("shop/pricing.py", graph, None) == "generated"

def test_import_only_tests_lead_to_review(tmp_path):
    # The project's test files import every module but no test passed on
    # the original code, so nothing may be written automatically.
    project_root = tmp_path / "project"
    create_project(project_root)
    mock_tests = MagicMock(return_value=True)

    def no_passing(root, files, overrides, timeout, sandbox, allow_known_failures, containers):
        mock_tests(root, files, overrides, timeout, sandbox, containers)
        return {"ok": True, "known_failures": [], "passed_tests": [], "failed_tests": [], "output": ""}

    with (
        patch("workflows.improve.get_config", return_value=CONFIG),
        patch_everywhere("run_project_tests_with_output", lambda *args: (mock_tests(*args), "")),
        patch_everywhere("run_project_analysis", [create_report(INITIAL_SCORES)]),
        patch("workflows.generated_tests.generate_tests", side_effect=[REPORT_TESTS] * 6),
        patch("workflows.improve.run_project_baseline", side_effect=no_passing)
    ):
        claude = fake_claude(as_edits([REPORT_FIXED]))
        result = improve_project(str(project_root), "shop", fake_services(claude=claude))

    assert result["status"] in ("review_required", "no_eligible_files")
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING


# ---------------------------------------------------------------------
# A lower total penalty alone is not an improvement (BUG-04)
# ---------------------------------------------------------------------

def test_regressions_found_with_real_scores():
    from project.scoring import find_regression
    from project.scoring import score_file
    from workflows.reporting import create_project_report

    weights = {"BLOCKER": 20, "HIGH": 10, "MEDIUM": 5, "LOW": 2, "INFO": 0}

    def high(count):
        return [
            {"rule": "python:S1", "message": "m", "status": "OPEN", "line": n,
             "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]}
            for n in range(count)
        ]

    def project(a_issues, b_issues):
        return create_project_report(
            {"a.py": score_file(a_issues, weights, 96), "b.py": score_file(b_issues, weights, 96)},
            DependencyGraph(), 96, 0
        )

    # The report's example: 15 and 0 HIGH (0/100) become 9 and 5 (10/50).
    before = project(high(15), [])
    after = project(high(9), high(5))

    assert after["total_penalty"] < before["total_penalty"]
    assert "score fell" in find_regression(before, after)

def test_newly_failing_file_and_new_blocker_are_regressions():
    from project.scoring import find_regression

    before = create_report({"a.py": 50, "b.py": 100}, penalty=50)
    after = create_report({"a.py": 100, "b.py": 90}, penalty=10)

    assert find_regression(before, after) == "Files that passed now fail: ['b.py']."

    before = create_report({"a.py": 80}, penalty=20)
    after = create_report({"a.py": 80}, penalty=20)
    before["files"]["a.py"]["severity_counts"] = {"MEDIUM": 4}
    after["files"]["a.py"]["severity_counts"] = {"BLOCKER": 1}

    assert find_regression(before, after) == "The change added a BLOCKER issue."

def test_real_improvement_is_no_regression():
    from project.scoring import find_regression

    assert find_regression(create_report(INITIAL_SCORES), create_report(FIXED_SCORES)) is None

def test_score_drop_rolls_back(tmp_path):
    # The penalty falls, but the project score falls too: rolled back.
    worse = create_report({**INITIAL_SCORES, "shop/cart.py": 100, "shop/report.py": 70}, penalty=1)

    result, _, _, _, project_root = run_improve_project(
        tmp_path,
        [CART_FIXED, PRICING_FIXED, CART_FIXED, PRICING_FIXED],
        [create_report(INITIAL_SCORES), worse, create_report(INITIAL_SCORES), worse, create_report(INITIAL_SCORES)],
        generated_tests=[REPORT_TESTS] * 4,
        only=["shop/cart.py", "shop/pricing.py"]
    )

    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART
    assert result["status"] != "completed"


def test_unreadable_neighbor_does_not_stop_a_named_file(tmp_path, monkeypatch):
    # BUG-09: z.py cannot be decoded; improving cart.py still works.
    import sys

    original = create_project

    def with_unreadable_file(root):
        original(root)
        (root / "z.py").write_bytes(b"x = '\x81'\n")
        return scan_project(root, CONFIG)

    monkeypatch.setattr(sys.modules[__name__], "create_project", with_unreadable_file)

    result, _, _, _, project_root = run_improve_project(
        tmp_path,
        [CART_FIXED],
        [create_report({**INITIAL_SCORES, "z.py": 100}), create_report({**FIXED_SCORES, "z.py": 100})],
        only=["shop/cart.py"]
    )

    assert result["status"] == "completed"
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART_FIXED
    assert (project_root / "z.py").read_bytes() == b"x = '\x81'\n"


# ---------------------------------------------------------------------
# An edit saved while the engine works is never lost (TX-02)
# ---------------------------------------------------------------------

USER_EDIT = "# saved by the user while the engine worked\n"

def project_with_candidates(tmp_path):
    project_root = tmp_path / "project"
    create_project(project_root)
    candidates = {"shop/cart.py": CART_FIXED, "shop/pricing.py": PRICING_FIXED}

    return project_root, candidates, create_manifest(project_root, candidates)

def test_edit_saved_right_after_the_backup_is_not_overwritten(tmp_path):
    from workflows import apply_changes

    project_root, candidates, manifest = project_with_candidates(tmp_path)
    real_backup = apply_changes.create_backup_set

    def backup_then_edit(*args, **kwargs):
        path = real_backup(*args, **kwargs)
        (project_root / "shop/cart.py").write_text(CART + USER_EDIT, encoding="utf-8", newline="")
        return path

    with patch("workflows.apply_changes.create_backup_set", side_effect=backup_then_edit):
        (status, _, _), mock_analysis = apply(tmp_path, candidates, manifest, [])

    assert status == "source_changed"
    mock_analysis.assert_not_called()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART + USER_EDIT
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING

@pytest.mark.parametrize("analysis_outcome", ["error", "regression"])
def test_edit_saved_during_analysis_survives_the_rollback(tmp_path, analysis_outcome):
    project_root, candidates, manifest = project_with_candidates(tmp_path)

    def analysis(*args, **kwargs):
        if analysis.calls == 0:
            (project_root / "shop/cart.py").write_text(CART_FIXED + USER_EDIT, encoding="utf-8", newline="")
        analysis.calls += 1

        if analysis_outcome == "error" and analysis.calls == 1:
            raise RuntimeError("Sonar down")

        return create_report(FIXED_SCORES, penalty=999) if analysis.calls == 1 else create_report(INITIAL_SCORES)

    analysis.calls = 0

    if analysis_outcome == "error":
        with pytest.raises(RuntimeError, match="Sonar down"):
            apply(tmp_path, candidates, manifest, analysis)
    else:
        (status, _, _), _ = apply(tmp_path, candidates, manifest, analysis)
        assert status == "rolled_back"

    # The engine's own change to pricing.py is undone; the user's save is kept.
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART_FIXED + USER_EDIT
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING


# ---------------------------------------------------------------------
# An interrupted change is undone (TX-10)
# ---------------------------------------------------------------------

def test_interrupt_between_two_writes_is_undone(tmp_path):
    from services import file_manager

    project_root, candidates, manifest = project_with_candidates(tmp_path)
    real_write = file_manager.write_bytes_atomically
    writes = []

    def interrupt_second(path, data):
        if Path(path).suffix == ".py":
            writes.append(path)
            if len(writes) == 2:
                raise KeyboardInterrupt
        return real_write(path, data)

    with patch("services.file_manager.write_bytes_atomically", side_effect=interrupt_second):
        with pytest.raises(KeyboardInterrupt):
            apply(tmp_path, candidates, manifest, [])

    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING

    from services.file_manager import get_pending_change_path
    assert not get_pending_change_path(project_root).exists()

def kill_after_first_write(tmp_path):
    """Leaves the project as a killed process would: one file written, the record kept."""
    from services.file_manager import create_backup_set, start_pending_change, calculate_file_hash

    project_root, candidates, manifest = project_with_candidates(tmp_path)
    backup = create_backup_set(project_root, sorted(candidates))
    (project_root / "shop/cart.py").write_text(CART_FIXED, encoding="utf-8", newline="")

    start_pending_change(project_root, backup, {
        "shop/cart.py": calculate_file_hash(project_root / "shop/cart.py"),
        "shop/pricing.py": "hash of what would have been written"
    })

    return project_root

def test_next_run_undoes_a_killed_change(tmp_path):
    from services.file_manager import recover_interrupted_change, get_pending_change_path

    project_root = kill_after_first_write(tmp_path)

    recovered = recover_interrupted_change(project_root)

    assert recovered["kept"] == []
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART
    assert (project_root / "shop/pricing.py").read_text(encoding="utf-8") == PRICING
    assert not get_pending_change_path(project_root).exists()
    assert recover_interrupted_change(project_root) is None

def test_recovery_keeps_an_edit_made_after_the_kill(tmp_path):
    from services.file_manager import recover_interrupted_change

    project_root = kill_after_first_write(tmp_path)
    (project_root / "shop/cart.py").write_text(CART_FIXED + USER_EDIT, encoding="utf-8", newline="")

    recovered = recover_interrupted_change(project_root)

    assert recovered["kept"] == ["shop/cart.py"]
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART_FIXED + USER_EDIT

def test_tools_recover_before_they_run(tmp_path):
    from mcp_server import analyze_project

    project_root = kill_after_first_write(tmp_path)

    with patch("mcp_server.run_project_analysis", return_value={"files": {}}) as mock_analysis:
        analyze_project(project_root=str(project_root.resolve()), project_key="shop")

    mock_analysis.assert_called_once()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

# ---------------------------------------------------------------------
# A run that fails after it already changed files
# ---------------------------------------------------------------------

ONE_FILE_PER_ATTEMPT = {**CONFIG, "max_files_per_run": 1}
CART_DONE_SCORES = {**TESTED_INITIAL_SCORES, "shop/cart.py": 100}

def run_until_second_attempt_fails(tmp_path, error, second_answer, after_first_change):
    with pytest.raises(type(error)) as raised:
        run_improve_project(
            tmp_path,
            [CART_FIXED, second_answer],
            [create_report(TESTED_INITIAL_SCORES), *after_first_change],
            tests_pass=[True, True, error],
            config=ONE_FILE_PER_ATTEMPT
        )

    return str(raised.value)

def test_failed_run_names_the_changes_it_already_made(tmp_path):
    message = run_until_second_attempt_fails(
        tmp_path, RuntimeError("Docker stopped"), PRICING_FIXED, [create_report(CART_DONE_SCORES)]
    )
    backup, = (tmp_path / "project/.refinery/backups").iterdir()

    assert "Docker stopped" in message
    assert "shop/cart.py" in message
    assert backup.name in message
    assert (tmp_path / "project/shop/cart.py").read_text(encoding="utf-8") == CART_FIXED

def test_failed_run_without_changes_keeps_its_message(tmp_path):
    # The first change made the score worse and was undone.
    message = run_until_second_attempt_fails(
        tmp_path, RuntimeError("Docker stopped"), CART_FIXED,
        [create_report(CART_DONE_SCORES, penalty=999), create_report(TESTED_INITIAL_SCORES)]
    )

    assert message == "Docker stopped"

def test_unexpected_error_after_a_change_keeps_its_details_private(tmp_path):
    with pytest.raises(RuntimeError, match="shop/cart.py") as raised:
        run_improve_project(
            tmp_path,
            [CART_FIXED, PRICING_FIXED],
            [create_report(TESTED_INITIAL_SCORES), create_report(CART_DONE_SCORES)],
            tests_pass=[True, True, KeyError("internal detail")],
            config=ONE_FILE_PER_ATTEMPT
        )

    assert "internal detail" not in str(raised.value)

def test_failed_baseline_explains_a_missing_module(tmp_path):
    output = "E   ModuleNotFoundError: No module named 'yaml'"
    config = {**CONFIG, "sandbox": {**CONFIG["sandbox"], "language": "python", "notes": ["A note."]}}
    baseline = {"ok": False, "failed_tests": ["tests/test_cart.py"], "output": output}
    create_project(tmp_path)

    with (
        patch("workflows.improve.get_config", return_value=config),
        patch("workflows.improve.run_project_baseline", return_value=baseline)
    ):
        result = improve_project(str(tmp_path), "shop", fake_services())

    assert result["status"] == "baseline_failed"
    assert "yaml" in result["hint"] and "requirements.txt" in result["hint"]
    assert result["sandbox_notes"] == ["A note."]

# ---------------------------------------------------------------------
# Nothing is written without a yes, and the user is asked once
# ---------------------------------------------------------------------

ASK = {**CONFIG, "review_all_changes": True, "max_attempts": 3}

def test_asking_first_is_the_default():
    from core.config import get_default_config

    assert get_default_config()["review_all_changes"] is True

def test_refused_fix_is_retried_before_the_user_is_asked(tmp_path):
    result, mock_llm, _, mock_tests, project_root = run_improve_project(
        tmp_path,
        [CART_FIXED, "def broken(\n", PRICING_FIXED],
        [create_report(TESTED_INITIAL_SCORES)],
        config=ASK
    )

    assert result["status"] == "review_required"
    assert [change["path"] for change in result["changes"]] == ["shop/cart.py", "shop/pricing.py"]
    assert result["attempts"] == 2
    # Only the refused file is asked for again, and told why.
    assert mock_llm.call_count == 3
    assert "not valid code" in mock_llm.call_args_list[2].args[0]
    # The user gets all changes at once, so they are tested together.
    assert set(mock_tests.call_args.args[2]) == {"shop/cart.py", "shop/pricing.py"}
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_good_fixes_are_offered_when_another_one_never_works(tmp_path):
    result, mock_llm, _, _, _ = run_improve_project(
        tmp_path,
        [CART_FIXED, *["def broken(\n"] * 3],
        [create_report(TESTED_INITIAL_SCORES)],
        config=ASK
    )

    assert result["status"] == "review_required"
    assert [change["path"] for change in result["changes"]] == ["shop/cart.py"]
    assert result["attempts"] == 3
    assert {item["path"] for item in result["rejected_candidates"]} == {"shop/pricing.py"}

def test_waiting_for_a_retry_adds_no_other_files(tmp_path):
    # Three files fail and two fit into a run: the third waits for the next run.
    result, mock_llm, _, _, _ = run_improve_project(
        tmp_path,
        [CART_FIXED, "def broken(\n", PRICING_FIXED],
        [create_report(INITIAL_SCORES)],
        config={**ASK, "max_files_per_run": 2}
    )
    files = {file["path"]: file for file in result["files"]}

    assert [change["path"] for change in result["changes"]] == ["shop/cart.py", "shop/pricing.py"]
    assert mock_llm.call_count == 3
    assert files["shop/report.py"]["skipped_reason"] == "max_files_per_run"

def test_file_left_unchanged_does_not_delay_the_question(tmp_path):
    result, mock_llm, _, _, _ = run_improve_project(
        tmp_path, [CART_FIXED, PRICING], [create_report(TESTED_INITIAL_SCORES)], config=ASK
    )

    assert result["status"] == "review_required"
    assert result["attempts"] == 1
    assert mock_llm.call_count == 2

def test_only_the_chosen_files_are_improved(tmp_path):
    result, mock_llm, _, _, _ = run_improve_project(
        tmp_path, [PRICING_FIXED], [create_report(TESTED_INITIAL_SCORES)], only=["shop/pricing.py"], config=ASK
    )

    assert [change["path"] for change in result["changes"]] == ["shop/pricing.py"]
    assert mock_llm.call_count == 1

def test_error_during_a_retry_keeps_the_good_fixes(tmp_path):
    from services.pending_reviews import load_review

    # Docker stops after the first attempt: the finished fix is still offered.
    with patch("workflows.improve.ImprovementRun.get_feedback", side_effect=[
        {"shop/cart.py": None, "shop/pricing.py": None}, RuntimeError("Docker is not running.")
    ]):
        result, _, _, _, project_root = run_improve_project(
            tmp_path,
            [CART_FIXED, "def broken(\n"],
            [create_report(TESTED_INITIAL_SCORES)],
            config=ASK
        )

    assert result["status"] == "review_required"
    assert result["stopped_early"] == "Docker is not running."
    assert [change["path"] for change in result["changes"]] == ["shop/cart.py"]
    assert load_review(result["review_id"], project_root) is not None
