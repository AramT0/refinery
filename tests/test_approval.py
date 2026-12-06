from review_token import create_file_review_id, create_project_review_id
from unittest.mock import patch

from approval import apply_approved_code
from file_manager import calculate_code_hash


def test_approval_source_changed(tmp_path):
    original_code = "def add(a, b):\n    return a + b\n"
    modified_code = "def add(a, b):\n    return a - b\n"

    source_file = tmp_path / "example.py"
    source_file.write_text(modified_code, encoding="utf-8", newline="")

    original_hash = calculate_code_hash(original_code)

    with (
        patch("approval.get_config", return_value={}),
        patch("approval.get_sonar_properties", return_value={}),
        patch("approval.validate_test_code") as mock_validation,
        patch("approval.run_analysis") as mock_analysis,
        patch("approval.apply_and_analyze") as mock_apply
    ):
        result = apply_approved_code(
            proposed_code=original_code,
            generated_tests="",
            original_code_hash=original_hash,
            source_file_path=str(source_file),
            project_key="approval-test",
            project_root=str(tmp_path),
            review_id=create_file_review_id(original_code, "", original_hash, str(source_file), "approval-test", str(tmp_path))
        )

        assert result["status"] == "source_changed"
        assert result["applied"] is False

        mock_validation.assert_not_called()
        mock_analysis.assert_not_called()
        mock_apply.assert_not_called()

        assert source_file.read_text(
            encoding="utf-8"
        ) == modified_code

def test_approval_success(tmp_path):
    original_code = "def add(a, b):\n    return a + b\n"

    proposed_code = "def add(a, b):\n    return a + b\n"

    generated_tests = (
        "def test_add():\n"
        "    assert add(2, 3) == 5\n"
    )

    source_file = tmp_path / "example.py"
    source_file.write_text(original_code, encoding="utf-8", newline="")

    original_hash = calculate_code_hash(original_code)

    project_key = "approval-success-test"
    project_root = str(tmp_path)

    properties = {}
    config = {}

    report = {
        "score": 98,
        "passed": False
    }

    final_report = {
        "score": 100,
        "passed": True
    }

    with (
        patch("approval.get_config", return_value=config),
        patch("approval.get_sonar_properties", return_value=properties),
        patch("approval.validate_test_code", return_value=True),
        patch("approval.run_baseline_tests", return_value=True),
        patch("approval.validate_candidate", return_value="validated"),
        patch("approval.run_analysis", return_value=report) as mock_analysis,
        patch(
            "approval.apply_and_analyze",
            return_value=("completed", final_report)
        ) as mock_apply
    ):
        result = apply_approved_code(
            proposed_code=proposed_code,
            generated_tests=generated_tests,
            original_code_hash=original_hash,
            source_file_path=str(source_file),
            project_key=project_key,
            project_root=project_root,
            review_id=create_file_review_id(proposed_code, generated_tests, original_hash, str(source_file), project_key, project_root)
        )

        assert result["status"] == "completed"
        assert result["applied"] is True
        assert result["initial_score"] == 98
        assert result["final_score"] == 100
        assert result["passed"] is True

        mock_analysis.assert_called_once_with(
            str(source_file),
            project_key,
            project_root,
            properties,
            config
        )

        mock_apply.assert_called_once_with(
            proposed_code,
            original_hash,
            report,
            str(source_file),
            project_key,
            project_root,
            properties,
            config
        )


# ---------------------------------------------------------------------
# Project change sets (v2.0)
# ---------------------------------------------------------------------

import pytest
from approval import apply_approved_changes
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

def create_payload(project_root):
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
        "project_key": "shop",
        "project_root": str(project_root)
    }

def sign(payload):
    return {
        **payload,
        "review_id": create_project_review_id(
            payload["changes"],
            payload["generated_tests"],
            payload["project_key"],
            payload["project_root"]
        )
    }

def run_approval(
    tmp_path,
    payload=None,
    tests_pass=True,
    analysis_results=None,
    edit=None
):
    project_root = tmp_path / "project"
    create_project(project_root)

    if edit is not None:
        edit(project_root)

    payload = payload or create_payload(project_root)

    # Tests that change a payload check the later checks, so they sign it
    # again unless the test brings its own review_id.
    if "review_id" not in payload:
        payload = sign(payload)

    with (
        patch("approval.get_config", return_value=CONFIG),
        patch("approval.get_sonar_properties", return_value={}),
        patch("file_manager.get_data_dir", return_value=tmp_path / "engine"),
        patch(
            "approval.run_project_tests",
            side_effect=tests_pass if callable(tests_pass) else lambda *args: tests_pass
        ) as mock_tests,
        patch("approval.run_project_analysis", return_value=create_report(INITIAL_SCORES)),
        patch(
            "improvement.run_project_analysis",
            side_effect=analysis_results or [create_report(FIXED_SCORES)]
        )
    ):
        with baseline_through("approval", mock_tests):
            result = apply_approved_changes(**payload)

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
    def tests_pass(project_root, project_files, overrides, timeout, sandbox):
        return "shop/cart.py" not in overrides

    result, _, project_root = run_approval(tmp_path, tests_pass=tests_pass)

    assert result["status"] == "candidate_failed"
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_baseline_fails(tmp_path):
    result, _, _ = run_approval(tmp_path, tests_pass=False)

    assert result["status"] == "baseline_failed"

def test_api_break_rejected(tmp_path):
    payload = create_payload(tmp_path / "project")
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
    (lambda p: p.update(changes=[]), "No changes"),
    (lambda p: p["changes"][0].update(path="../outside.py"), "Not a source file"),
    (lambda p: p["changes"][0].update(path="tests/test_cart.py"), "Not a source file"),
    (lambda p: p["changes"].append(dict(p["changes"][0])), "more than once"),
    (lambda p: p["changes"][0].pop("original_hash"), "original_hash"),
    (lambda p: p["generated_tests"][0].update(code="x = 1\n"), "No generated test imports shop.report"),
    (lambda p: p["generated_tests"][0].update(code="def test_x():\n    pass\n"), "No generated test imports shop.report"),
    (lambda p: p["generated_tests"][0].update(path="shop/cart.py"), "must be tests_generated"),
    (lambda p: p["generated_tests"][0].update(path="tests_generated/../shop/x.py"), "must be tests_generated"),
    (lambda p: p["generated_tests"][0].update(path="tests_generated/helper.py"), "must be tests_generated"),
])
def test_invalid_payload(tmp_path, change_payload, expected_reason):
    payload = create_payload(tmp_path / "project")
    change_payload(payload)

    result, mock_tests, project_root = run_approval(tmp_path, payload=payload)

    if expected_reason is None:
        # Shape is fine but the code is not a usable test file.
        assert result["status"] == "invalid_tests"
    else:
        assert result["status"] == "invalid_payload"
        assert expected_reason in result["reason"]

    mock_tests.assert_not_called()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART


@pytest.mark.parametrize("tamper", [
    lambda p: p["changes"][0].update(proposed_code="def total(prices):\n    return 0\n"),
    lambda p: p["generated_tests"][0].update(code=REPORT_TESTS + "\n# extra\n"),
    lambda p: p.update(project_key="other"),
    lambda p: p.update(review_id="0" * 64),
    lambda p: p.pop("review_id") and p.update(review_id="")
])
def test_changed_payload_refused(tmp_path, tamper):
    payload = sign(create_payload(tmp_path / "project"))
    tamper(payload)

    result, mock_tests, project_root = run_approval(tmp_path, payload=payload)

    assert result["status"] == "review_mismatch"
    assert result["applied"] is False
    mock_tests.assert_not_called()
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == CART

def test_order_of_lists_does_not_matter(tmp_path):
    payload = sign(create_payload(tmp_path / "project"))
    payload["changes"].reverse()

    result, _, _ = run_approval(tmp_path, payload=payload)

    assert result["status"] == "completed"

def test_v1_changed_code_refused(tmp_path):
    source_file = tmp_path / "example.py"
    source_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    original_hash = calculate_code_hash(source_file.read_text(encoding="utf-8"))
    tests = "from example import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    review_id = create_file_review_id("x = 1\n", tests, original_hash, str(source_file), "shop", str(tmp_path))

    with patch("approval.prepare_sandbox") as mock_sandbox:
        result = apply_approved_code(
            proposed_code="x = 2\n",
            generated_tests=tests,
            original_code_hash=original_hash,
            source_file_path=str(source_file),
            project_key="shop",
            project_root=str(tmp_path),
            review_id=review_id
        )

    assert result["status"] == "review_mismatch"
    mock_sandbox.assert_not_called()


def baseline_through(module, mock_tests):
    """
    Routes the baseline through the run_project_tests mock, so the tests
    control it the same way and see it in call_args_list.
    """

    def baseline(root, files, overrides, timeout, sandbox, allow_known_failures):
        return {
            "ok": bool(mock_tests(root, files, overrides, timeout, sandbox)),
            "known_failures": [],
            "failed_tests": [],
            "output": ""
        }

    return patch(f"{module}.run_project_baseline", side_effect=baseline)
