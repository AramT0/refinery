from unittest.mock import patch
from improvement import (
    run_improvement,
    validate_candidate,
    apply_and_analyze
)
from file_manager import calculate_code_hash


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
        patch("improvement.run_baseline_tests", return_value=True),
        patch("improvement.run_analysis", return_value=report) as mock_analysis,
        patch("improvement.create_fix_prompt", return_value="Fix code"),
        patch("improvement.call_llm", return_value="invalid code") as mock_llm,
        patch("improvement.validate_candidate", return_value="invalid_code") as mock_validation,
        patch("improvement.apply_and_analyze") as mock_apply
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
        patch("improvement.run_baseline_tests", return_value=True),
        patch("improvement.run_analysis", return_value=report),
        patch("improvement.create_fix_prompt", return_value="Fix code"),
        patch(
            "improvement.call_llm",
            side_effect=subprocess.TimeoutExpired(cmd="claude", timeout=120)
        ) as mock_llm,
        patch("improvement.validate_candidate") as mock_validation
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
        patch("improvement.run_baseline_tests", return_value=True),
        patch("improvement.run_analysis", return_value=report),
        patch("improvement.create_fix_prompt", return_value="Fix code"),
        patch("improvement.call_llm", return_value="def add(a, b):\n    return a + b\n"),
        patch("improvement.validate_candidate", return_value="validated"),
        patch("improvement.apply_and_analyze", return_value=("rolled_back", report))
    ):
        result = run_improvement(
            str(source_file), "rollback-report-test", str(tmp_path),
            {}, config, str(tmp_path / "test_example.py"), "existing"
        )

    assert result["status"] == "max_attempts_reached"
    assert result["rollbacks"] == 1

def test_candidate_invalid_syntax():
    proposed_code = """
def add(a, b)
    return a + b
"""

    with patch("improvement.run_sandbox_tests") as mock_sandbox:

        result = validate_candidate(
            proposed_code=proposed_code,
            source_file_path="example.py",
            test_file_path="test_example.py",
            config={}
        )

        assert result == "invalid_code"

        mock_sandbox.assert_not_called()

def test_candidate_functional_failure():
    proposed_code = """
def add(a, b):
    return a - b
"""

    config = {
        "test_timeout": 30,
        "sandbox": {}
    }

    with patch(
        "improvement.run_sandbox_tests",
        return_value=False
    ) as mock_sandbox:

        result = validate_candidate(
            proposed_code=proposed_code,
            source_file_path="example.py",
            test_file_path="test_example.py",
            config=config
        )

        assert result == "candidate_failed"

        mock_sandbox.assert_called_once_with(
            proposed_code,
            "example.py",
            "test_example.py",
            config["test_timeout"],
            config["sandbox"],
            None
        )

def test_quality_score_rollback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    original_code = "def add(a, b):\n    return a + b\n"

    proposed_code = (
        "def add(a, b):\n"
        "    unused = 10\n"
        "    return a + b\n"
    )

    source_file = tmp_path / "example.py"
    source_file.write_text(original_code, encoding="utf-8", newline="")

    original_hash = calculate_code_hash(original_code)

    project_key = "rollback-test"
    project_root = str(tmp_path)

    properties = {}
    config = {}

    report = {"score": 98, "total_penalty": 2}
    degraded_report = {"score": 94, "total_penalty": 6}
    restored_report = {"score": 98, "total_penalty": 2}

    with patch(
        "improvement.run_analysis",
        side_effect=[degraded_report, restored_report]
    ) as mock_analysis:

        status, final_report = apply_and_analyze(
            proposed_code,
            original_hash,
            report,
            str(source_file),
            project_key,
            project_root,
            properties,
            config
        )

        assert status == "rolled_back"
        assert final_report["score"] == 98

        assert source_file.read_text(
            encoding="utf-8"
        ) == original_code

        assert mock_analysis.call_count == 2

def test_source_hash_mismatch(tmp_path):
    original_code = "def add(a, b):\n    return a + b\n"

    modified_code = "def add(a, b):\n    return a + b + 1\n"

    proposed_code = "def add(a, b):\n    return b + a\n"

    source_file = tmp_path / "example.py"

    source_file.write_text(
        original_code,
        encoding="utf-8",
        newline=""
    )

    original_hash = calculate_code_hash(original_code)

    source_file.write_text(
        modified_code,
        encoding="utf-8",
        newline=""
    )

    project_key = "hash-mismatch-test"
    project_root = str(tmp_path)

    properties = {}
    config = {}

    report = {"score": 98}

    with (
        patch("improvement.create_backup_file") as mock_backup,
        patch("improvement.write_source_code") as mock_write,
        patch("improvement.run_analysis") as mock_analysis
    ):
        status, final_report = apply_and_analyze(
            proposed_code,
            original_hash,
            report,
            str(source_file),
            project_key,
            project_root,
            properties,
            config
        )

        assert status == "source_changed"
        assert final_report == report

        assert source_file.read_text(
            encoding="utf-8"
        ) == modified_code

        mock_backup.assert_not_called()
        mock_write.assert_not_called()
        mock_analysis.assert_not_called()