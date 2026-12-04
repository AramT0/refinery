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
            project_root=str(tmp_path)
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
            project_root=project_root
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