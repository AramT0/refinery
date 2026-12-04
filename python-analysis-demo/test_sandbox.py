import subprocess
from unittest.mock import patch, MagicMock
import pytest
from sandbox import run_sandbox_tests, copy_project, run_project_tests, get_python_path
from project_scanner import discover_project_files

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


# ---------------------------------------------------------------------
# Project sandbox
# ---------------------------------------------------------------------

def create_project(root):
    files = {
        "shop/__init__.py": "",
        "shop/cart.py": "def total():\n    return 1\n",
        "tests/test_cart.py": "from shop.cart import total\n\ndef test_total():\n    assert total() == 1\n",
        "README.md": "not copied",
        "pyproject.toml": "[tool.pytest.ini_options]\npythonpath = ['.']\n"
    }

    for relative_path, content in files.items():
        file_path = root / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")

    return discover_project_files(root)

def test_copy_project_with_overrides(tmp_path):
    project_root = tmp_path / "project"
    target_dir = tmp_path / "sandbox"
    target_dir.mkdir()
    project_files = create_project(project_root)

    copy_project(
        project_root,
        project_files,
        {
            "shop/cart.py": "def total():\n    return 2\n",
            "tests_generated/test_extra.py": "def test_extra():\n    pass\n"
        },
        target_dir
    )

    assert (target_dir / "shop/cart.py").read_text(encoding="utf-8") == "def total():\n    return 2\n"
    assert (target_dir / "tests/test_cart.py").is_file()
    assert (target_dir / "tests_generated/test_extra.py").is_file()
    assert (target_dir / "pyproject.toml").is_file()
    assert not (target_dir / "README.md").exists()

    # The real project is never modified.
    assert (project_root / "shop/cart.py").read_text(encoding="utf-8") == "def total():\n    return 1\n"

def test_project_tests_command(tmp_path):
    project_root = tmp_path / "project"
    project_files = create_project(project_root)

    pytest_result = MagicMock(returncode=0, stdout="", stderr="")
    cleanup_result = MagicMock(returncode=0, stderr="")

    with patch(
        "sandbox.subprocess.run",
        side_effect=[pytest_result, cleanup_result]
    ) as mock_run:
        passed = run_project_tests(project_root, project_files, {}, 120, SANDBOX_CONFIG)

    command = mock_run.call_args_list[0].args[0]

    assert passed is True
    assert "--network" in command and "none" in command
    assert "PYTHONPATH=/app" in command
    assert command[-3:] == ["-q", "-p", "no:cacheprovider"]

def test_src_layout_python_path(tmp_path):
    assert get_python_path(tmp_path) == "/app"

    (tmp_path / "src").mkdir()

    assert get_python_path(tmp_path) == "/app/src:/app"

def test_override_outside_sandbox_rejected(tmp_path):
    project_root = tmp_path / "project"
    target_dir = tmp_path / "sandbox"
    target_dir.mkdir()
    project_files = create_project(project_root)

    with pytest.raises(ValueError, match="outside the project"):
        copy_project(project_root, project_files, {"../escape.py": "x = 1\n"}, target_dir)

    assert not (tmp_path / "escape.py").exists()
