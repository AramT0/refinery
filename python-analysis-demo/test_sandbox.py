import subprocess
from unittest.mock import patch, MagicMock
import pytest
from sandbox import run_sandbox_tests

SANDBOX_CONFIG = {
    "image": "python-test-sandbox",
    "memory": "256m",
    "cpus": "0.5",
    "pids_limit": 64,
    "tmpfs_size": "64m",
    "cleanup_timeout": 10
}

def create_test_file(tmp_path):
    test_file = tmp_path / "test_example.py"
    test_file.write_text("def test_add():\n    assert True\n", encoding="utf-8")
    return str(test_file)

def run_with_result(tmp_path, pytest_result):
    cleanup_result = MagicMock(returncode=0, stderr="")

    with patch(
        "sandbox.subprocess.run",
        side_effect=[pytest_result, cleanup_result]
    ):
        return run_sandbox_tests(
            "def add(a, b):\n    return a + b\n",
            "example.py",
            create_test_file(tmp_path),
            30,
            SANDBOX_CONFIG
        )

@pytest.mark.parametrize("return_code, expected", [
    (0, True),
    (1, False),
    (2, False),
    (5, False)
])
def test_pytest_return_codes(tmp_path, return_code, expected):
    pytest_result = MagicMock(returncode=return_code, stdout="", stderr="")

    assert run_with_result(tmp_path, pytest_result) is expected

def test_infrastructure_error_raises(tmp_path):
    docker_error = MagicMock(returncode=125, stdout="", stderr="daemon error")

    with pytest.raises(RuntimeError, match="Unexpected sandbox return code"):
        run_with_result(tmp_path, docker_error)

def test_timeout_counts_as_failure(tmp_path):
    timeout = subprocess.TimeoutExpired(cmd="docker", timeout=30)

    assert run_with_result(tmp_path, timeout) is False
