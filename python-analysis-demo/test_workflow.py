from unittest.mock import patch
from workflow import validate_candidate
from workflow import apply_and_analyze
from file_manager import calculate_code_hash

def test_candidate_invalid_syntax():
    proposed_code = """
def add(a, b)
    return a + b
"""

    with patch("workflow.run_sandbox_tests") as mock_sandbox:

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
        "workflow.run_sandbox_tests",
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
            config["sandbox"]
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

    report = {"score": 98}
    degraded_report = {"score": 94}
    restored_report = {"score": 98}

    with patch(
        "workflow.run_analysis",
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
        patch("workflow.create_backup_file") as mock_backup,
        patch("workflow.write_source_code") as mock_write,
        patch("workflow.run_analysis") as mock_analysis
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