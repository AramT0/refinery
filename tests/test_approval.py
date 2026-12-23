from services.pending_reviews import save_review, load_review
from unittest.mock import MagicMock, patch
from services.file_manager import calculate_code_hash

import pytest
from workflows.approve import apply_approved_changes
from stand_ins import fake_services
from test_project_improvement import (
    create_project,
    create_report,
    CONFIG,
    CART,
    CART_FIXED,
    INITIAL_SCORES,
    FIXED_SCORES,
    REPORT_TESTS
)

REPORT_SOURCE = "def summary():\n    unused = 1\n    return 'ok'\n"
REPORT_FIXED = "def summary():\n    return 'ok'\n"

def create_payload():
    return {
        "changes": [
            {
                "path": "shop/cart.py",
                "proposed_code": CART_FIXED,
                "original_hash": calculate_code_hash(CART)
            },
            {
                "path": "shop/report.py",
                "proposed_code": REPORT_FIXED,
                "original_hash": calculate_code_hash(REPORT_SOURCE)
            }
        ],
        "generated_tests": [
            {"path": "tests_generated/test_shop_report.py", "code": REPORT_TESTS}
        ],
        "project_key": "shop"
    }

def run_approval(
    tmp_path,
    payload=None,
    tests_pass=True,
    analysis_results=None,
    edit=None,
    review_id=None,
    config=CONFIG,
    collected=None,
    project_exists=False,
    files=None
):
    project_root = tmp_path / "project"

    if not project_exists:
        create_project(project_root)

    if edit is not None:
        edit(project_root)

    if review_id is None:
        review_id = save_review(project_root, payload or create_payload())

    mock_tests = MagicMock(side_effect=tests_pass if callable(tests_pass) else lambda *args: tests_pass)

    with (
        patch("workflows.approve.get_config", return_value=config),
        patch("workflows.approve.run_project_tests", mock_tests),
        patch("workflows.saved_tests.run_project_tests", mock_tests),
        patch(
            "languages.python.test_writer.collect_test_files",
            side_effect=collected or (lambda root, files, timeout, sandbox, containers: set(files.test_files))
        ),
        patch("workflows.approve.run_project_analysis", return_value=create_report(INITIAL_SCORES)),
        patch(
            "workflows.apply_changes.run_project_analysis",
            side_effect=analysis_results or [create_report(FIXED_SCORES)]
        )
    ):
        with baseline_through("workflows.approve", mock_tests):
            result = apply_approved_changes(str(project_root), review_id, fake_services(), files)

    return result, mock_tests, project_root

def test_approved_changes_applied(tmp_path):
    result, mock_tests, project_root = run_approval(tmp_path)

    assert result["status"] == "completed"
    assert result["applied"] is True
    assert result["changed_files"] == ["shop/cart.py", "shop/report.py"]
    assert result["initial_project_score"] == 80
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART_FIXED
    assert (project_root / "shop/report.py").read_text(encoding="utf-8") == REPORT_FIXED

    # Generated tests are used in the sandbox but not saved to the project.
    assert not (project_root / "tests_generated").exists()
    assert "tests_generated/test_shop_report.py" in mock_tests.call_args_list[0].args[2]

SAVE_CONFIG = {**CONFIG, "save_generated_tests": True}

def test_generated_tests_saved_next_to_project_tests(tmp_path):
    # A test file of that name already exists: it is kept, never overwritten.
    def edit(project_root):
        (project_root / "tests/test_shop_report.py").write_text("# the user's own\n", encoding="utf-8")

    result, mock_tests, project_root = run_approval(tmp_path, edit=edit, config=SAVE_CONFIG)

    assert result["status"] == "completed"
    assert result["saved_tests"] == ["tests/test_shop_report_1.py"]
    assert result["saved_tests_note"] is None
    assert (project_root / "tests/test_shop_report_1.py").read_text(encoding="utf-8") == REPORT_TESTS
    assert (project_root / "tests/test_shop_report.py").read_text(encoding="utf-8") == "# the user's own\n"

    # The last run is the project's own suite, which now holds the saved test.
    last_run = mock_tests.call_args_list[-1].args
    assert last_run[2] == {}
    assert "tests/test_shop_report_1.py" in last_run[1].test_files

def test_saved_tests_removed_when_the_suite_fails_with_them(tmp_path):
    def tests_pass(project_root, project_files, overrides, timeout, sandbox, containers):
        return overrides != {}

    result, _, project_root = run_approval(tmp_path, tests_pass=tests_pass, config=SAVE_CONFIG)

    assert result["status"] == "completed"
    assert result["saved_tests"] == []
    assert "not saved" in result["saved_tests_note"]
    assert not (project_root / "tests/test_shop_report.py").exists()
    assert (project_root / "shop/report.py").read_text(encoding="utf-8") == REPORT_FIXED

def test_saved_tests_removed_when_pytest_does_not_collect_them(tmp_path):
    # The project's pytest settings only collect tests/test_cart.py, as
    # with a testpaths that leaves out the folder the tests were saved in.
    result, mock_tests, project_root = run_approval(
        tmp_path,
        config=SAVE_CONFIG,
        collected=lambda root, files, timeout, sandbox, containers: {"tests/test_cart.py"}
    )

    assert result["status"] == "completed"
    assert result["saved_tests"] == []
    assert "do not collect" in result["saved_tests_note"]
    assert not (project_root / "tests/test_shop_report.py").exists()

def test_tests_saved_where_pytest_collects():
    from workflows.saved_tests import choose_test_folder

    # bench/ holds more test files, but pytest only collects pkg/tests.
    assert choose_test_folder({"pkg/tests/test_a.py"}) == "pkg/tests"
    assert choose_test_folder(["bench/test_a.py", "bench/test_b.py", "pkg/tests/test_a.py"]) == "bench"
    assert choose_test_folder([]) == "tests"

def test_nothing_applied_when_a_file_changed(tmp_path):
    def edit(project_root):
        (project_root / "shop/report.py").write_text("# user edit\n", encoding="utf-8")

    result, mock_tests, project_root = run_approval(tmp_path, edit=edit)

    assert result["status"] == "source_changed"
    assert result["applied"] is False
    assert "shop/report.py" in result["reason"]
    mock_tests.assert_not_called()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_candidate_tests_fail(tmp_path):
    def tests_pass(project_root, project_files, overrides, timeout, sandbox, containers):
        return "shop/cart.py" not in overrides

    result, _, project_root = run_approval(tmp_path, tests_pass=tests_pass)

    assert result["status"] == "candidate_failed"
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_baseline_fails(tmp_path):
    result, _, _ = run_approval(tmp_path, tests_pass=False)

    assert result["status"] == "baseline_failed"

def test_api_break_rejected(tmp_path):
    payload = create_payload()
    payload["changes"][0]["proposed_code"] = "def renamed(prices):\n    return 0\n"

    result, _, project_root = run_approval(tmp_path, payload=payload)

    assert result["status"] == "invalid_proposal"
    assert "api_break: removed: total" in result["reason"]
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_rollback_after_approval(tmp_path):
    worse = create_report(FIXED_SCORES, penalty=999)
    restored = create_report(INITIAL_SCORES)

    result, _, project_root = run_approval(tmp_path, analysis_results=[worse, restored])

    assert result["status"] == "rolled_back"
    assert result["applied"] is False
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

@pytest.mark.parametrize("change_payload, expected_reason", [
    (lambda p: p["changes"][0].update(path="tests/test_cart.py"), "cannot be checked as a module"),
    (lambda p: p["generated_tests"][0].update(code="x = 1\n"), "No generated test imports shop.report"),
    (lambda p: p["generated_tests"][0].update(code="def test_x():\n    pass\n"), "No generated test imports shop.report"),
])
def test_change_set_no_longer_checkable(tmp_path, change_payload, expected_reason):
    payload = create_payload()
    change_payload(payload)

    result, mock_tests, project_root = run_approval(tmp_path, payload=payload)

    assert result["status"] == "invalid_payload"
    assert expected_reason in result["reason"]
    mock_tests.assert_not_called()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

@pytest.mark.parametrize("review_id", ["0" * 32, "../../config", "", None])
def test_unknown_review_refused(tmp_path, review_id):
    with patch("workflows.approve.prepare_sandbox") as mock_sandbox:
        result = apply_approved_changes(str(tmp_path), review_id, fake_services())

    assert result["status"] == "review_mismatch"
    assert result["applied"] is False
    mock_sandbox.assert_not_called()

def test_review_of_another_project_refused(tmp_path):
    review_id = save_review(tmp_path / "other", create_payload())

    result, mock_tests, _ = run_approval(tmp_path, review_id=review_id)

    assert result["status"] == "review_mismatch"
    mock_tests.assert_not_called()


def test_applied_change_set_cannot_be_applied_again(tmp_path):
    review_id = save_review(tmp_path / "project", create_payload())

    first, _, _ = run_approval(tmp_path, review_id=review_id)
    second, _, _ = run_approval(tmp_path, review_id=review_id)

    assert first["status"] == "completed"
    assert second["status"] == "review_mismatch"

def test_failed_baseline_keeps_the_review(tmp_path):
    # A flaky test run must not throw away the user's approval.
    review_id = save_review(tmp_path / "project", create_payload())

    result, _, project_root = run_approval(tmp_path, tests_pass=False, review_id=review_id)

    assert result["status"] == "baseline_failed"
    assert load_review(review_id, project_root) is not None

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

def test_change_set_without_generated_tests_applied(tmp_path):
    # review_all_changes sends files with project tests to review too.
    payload = create_payload()
    payload["changes"] = payload["changes"][:1]
    payload["generated_tests"] = []

    result, _, project_root = run_approval(tmp_path, payload)

    assert result["status"] == "completed"
    assert result["changed_files"] == ["shop/cart.py"]
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART_FIXED

def test_approval_rejects_a_dropped_license_header(tmp_path):
    # BUG-06: the saved proposal is checked again; a header that
    # disappeared from it is never written.
    header = "# Copyright example\n"
    payload = create_payload()
    payload["changes"][1]["original_hash"] = calculate_code_hash(header + REPORT_SOURCE)

    def add_header(project_root):
        (project_root / "shop/report.py").write_bytes((header + REPORT_SOURCE).encode("utf-8"))

    result, _, project_root = run_approval(tmp_path, payload=payload, edit=add_header)

    assert result["status"] == "invalid_proposal"
    assert "comments_removed: # Copyright example" in result["reason"]
    assert (project_root / "shop/report.py").read_bytes() == (header + REPORT_SOURCE).encode("utf-8")

def test_change_without_passing_tests_needs_generated_tests(tmp_path):
    # TX-05: cart.py's project tests import it, but none of them passed
    # on the original code, and no generated test covers it.
    payload = create_payload()
    payload["changes"] = payload["changes"][:1]
    payload["generated_tests"] = []
    project_root = tmp_path / "project"

    def no_passing(module, mock_tests):
        def baseline(root, files, overrides, timeout, sandbox, allow_known_failures, containers):
            mock_tests(root, files, overrides, timeout, sandbox, containers)
            return {"ok": True, "known_failures": [], "passed_tests": [], "failed_tests": [], "output": ""}

        return patch(f"{module}.run_project_baseline", side_effect=baseline)

    with patch(f"{__name__}.baseline_through", side_effect=no_passing):
        result, _, project_root = run_approval(tmp_path, payload)

    assert result["status"] == "invalid_payload"
    assert "No generated test imports shop.cart" in result["reason"]
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_undoing_an_approved_change_removes_its_saved_tests(tmp_path):
    # TX-07: the saved tests are part of the change, so its backup set
    # removes them too.
    from workflows.backups import restore_backup
    from pathlib import Path

    result, _, project_root = run_approval(tmp_path, config=SAVE_CONFIG)

    assert result["saved_tests"] == ["tests/test_shop_report.py"]

    undo = restore_backup(str(project_root), Path(result["backup_path"]).name)

    assert undo["removed_files"] == ["tests/test_shop_report.py"]
    assert not (project_root / "tests/test_shop_report.py").exists()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

# ---------------------------------------------------------------------
# An applied review is never applied twice (TX-04)
# ---------------------------------------------------------------------

def test_infrastructure_error_while_saving_tests_keeps_the_change_applied(tmp_path):
    calls = []

    def collected(root, files, timeout, sandbox, containers):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("Docker stopped")
        return set(files.test_files)

    result, _, project_root = run_approval(tmp_path, config=SAVE_CONFIG, collected=collected)

    assert result["status"] == "completed"
    assert result["applied"] is True
    assert result["saved_tests"] == []
    assert "Docker stopped" in result["saved_tests_note"]
    assert not (project_root / "tests/test_shop_report.py").exists()

def test_review_applied_before_a_crash_is_not_applied_again(tmp_path):
    from workflows import approve
    from services.pending_reviews import load_review

    project_root = tmp_path / "project"
    create_project(project_root)
    review_id = save_review(project_root, create_payload())
    real_save = approve.save_generated_tests

    def crash(*args, **kwargs):
        raise KeyboardInterrupt

    # The first call writes the source files, then dies while saving tests.
    with patch("workflows.approve.save_generated_tests", side_effect=crash), pytest.raises(KeyboardInterrupt):
        run_approval(tmp_path, review_id=review_id, config=SAVE_CONFIG, project_exists=True)

    assert load_review(review_id, project_root)["applied_result"]["status"] == "completed"

    # The files are put back by hand; the same review must not write them again.
    (project_root / "shop/cart.py").write_text(CART, encoding="utf-8", newline="")

    result, mock_tests, _ = run_approval(tmp_path, review_id=review_id, config=SAVE_CONFIG, project_exists=True)

    assert result["already_applied"] is True
    assert result["status"] == "completed"
    mock_tests.assert_not_called()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART
    assert load_review(review_id, project_root) is None

def test_saved_tests_removed_when_the_call_is_cancelled(tmp_path):
    def cancel(message):
        if "saved generated tests" in message:
            raise KeyboardInterrupt

    with patch("workflows.saved_tests.report_progress", side_effect=cancel), pytest.raises(KeyboardInterrupt):
        run_approval(tmp_path, config=SAVE_CONFIG)

    # The approved change was written before; only the unfinished test files go.
    assert not (tmp_path / "project/tests/test_shop_report.py").exists()
    assert (tmp_path / "project/shop/cart.py").read_text(encoding="utf-8") == CART_FIXED

# --- Only some of the files are approved ---

def test_only_the_approved_files_are_written(tmp_path):
    result, mock_tests, project_root = run_approval(tmp_path, files=["shop\\report.py"])

    assert result["status"] == "completed"
    assert result["changed_files"] == ["shop/report.py"]
    assert (project_root / "shop/report.py").read_text(encoding="utf-8") == REPORT_FIXED
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") != CART_FIXED
    # The tests ran on exactly what was written.
    assert "shop/cart.py" not in mock_tests.call_args.args[2]

@pytest.mark.parametrize("files", [["shop/other.py"], ["shop/cart.py", "shop/other.py"], []])
def test_unknown_approved_file_writes_nothing(tmp_path, files):
    create_project(tmp_path / "project")
    review_id = save_review(tmp_path / "project", create_payload())

    with pytest.raises(ValueError, match="Nothing was written"):
        run_approval(tmp_path, review_id=review_id, project_exists=True, files=files)

    # The user can still approve the right ones.
    assert load_review(review_id, tmp_path / "project") is not None
    assert (tmp_path / "project/shop/cart.py").read_text(encoding="utf-8") != CART_FIXED

@pytest.mark.parametrize("files, saved", [(["shop/cart.py"], []), (["shop/report.py"], ["tests/test_shop_report.py"])])
def test_generated_test_of_a_file_that_was_not_approved_is_not_saved(tmp_path, files, saved):
    payload = create_payload()
    payload["generated_tests"][0]["source"] = "shop/report.py"

    result, _, _ = run_approval(
        tmp_path, payload=payload, files=files, config={**CONFIG, "save_generated_tests": True}
    )

    assert result["status"] == "completed"
    assert result["saved_tests"] == saved
