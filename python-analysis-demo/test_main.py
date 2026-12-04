from unittest.mock import patch
from main import run_improvement


def test_maximum_attempts(tmp_path):
    original_code = "def add(a, b):\n    return a + b\n"

    source_file = tmp_path / "example.py"
    source_file.write_text(original_code, encoding="utf-8")

    project_key = "maximum-attempts-test"
    project_root = str(tmp_path)
    test_file_path = str(tmp_path / "test_example.py")
    test_origin = "existing"

    properties = {}

    config = {
        "max_attempts": 3,
        "llm_timeout": 120
    }

    report = {
        "score": 98,
        "passed": False
    }

    with (
        patch("main.run_baseline_tests", return_value=True),
        patch("main.run_analysis", return_value=report) as mock_analysis,
        patch("main.create_fix_prompt", return_value="Fix code"),
        patch("main.call_llm", return_value="invalid code") as mock_llm,
        patch("main.validate_candidate", return_value="invalid_code") as mock_validation,
        patch("main.apply_and_analyze") as mock_apply
    ):
        result = run_improvement(
            str(source_file),
            project_key,
            project_root,
            properties,
            config,
            test_file_path,
            test_origin
        )

        assert result["status"] == "max_attempts_reached"
        assert result["attempts"] == 3
        assert result["passed"] is False
        assert result["initial_score"] == 98
        assert result["final_score"] == 98

        assert mock_llm.call_count == 3
        assert mock_validation.call_count == 3

        mock_analysis.assert_called_once_with(
            str(source_file),
            project_key,
            project_root,
            properties,
            config
        )

        mock_apply.assert_not_called()

        assert source_file.read_text(
            encoding="utf-8"
        ) == original_code

def test_llm_failure_counts_as_attempt(tmp_path):
    import subprocess

    source_file = tmp_path / "example.py"
    source_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    config = {"max_attempts": 2, "llm_timeout": 120}
    report = {"score": 98, "passed": False}

    with (
        patch("main.run_baseline_tests", return_value=True),
        patch("main.run_analysis", return_value=report),
        patch("main.create_fix_prompt", return_value="Fix code"),
        patch(
            "main.call_llm",
            side_effect=subprocess.TimeoutExpired(cmd="claude", timeout=120)
        ) as mock_llm,
        patch("main.validate_candidate") as mock_validation
    ):
        result = run_improvement(
            str(source_file), "llm-failure-test", str(tmp_path),
            {}, config, str(tmp_path / "test_example.py"), "existing"
        )

    assert result["status"] == "max_attempts_reached"
    assert mock_llm.call_count == 2
    mock_validation.assert_not_called()


def test_rollbacks_reported(tmp_path):
    source_file = tmp_path / "example.py"
    source_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    config = {"max_attempts": 1, "llm_timeout": 120}
    report = {"score": 98, "passed": False}

    with (
        patch("main.run_baseline_tests", return_value=True),
        patch("main.run_analysis", return_value=report),
        patch("main.create_fix_prompt", return_value="Fix code"),
        patch("main.call_llm", return_value="def add(a, b):\n    return a + b\n"),
        patch("main.validate_candidate", return_value="validated"),
        patch("main.apply_and_analyze", return_value=("rolled_back", report))
    ):
        result = run_improvement(
            str(source_file), "rollback-report-test", str(tmp_path),
            {}, config, str(tmp_path / "test_example.py"), "existing"
        )

    assert result["status"] == "max_attempts_reached"
    assert result["rollbacks"] == 1
