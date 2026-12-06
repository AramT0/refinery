import os
import subprocess
from unittest.mock import patch, MagicMock
import pytest
from pathlib import Path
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
        "README.md": "data file",
        "tests/data/sample.csv": "a,b\n1,2\n",
        ".env": "SECRET=1\n",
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
    # Data files come along; hidden files such as .env never do.
    assert (target_dir / "README.md").is_file()
    assert (target_dir / "tests/data/sample.csv").is_file()
    assert not (target_dir / ".env").exists()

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
    assert command[-4:] == ["-q", "-rfE", "-p", "no:cacheprovider"]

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


def run_project_with_results(project_root, project_files, overrides, results):
    cleanup_result = MagicMock(returncode=0, stderr="")
    side_effect = []

    for code in results:
        side_effect += [MagicMock(returncode=code, stdout="", stderr=""), cleanup_result]

    with patch("sandbox.subprocess.run", side_effect=side_effect) as mock_run:
        passed = run_project_tests(project_root, project_files, overrides, 120, SANDBOX_CONFIG)

    commands = [call.args[0] for call in mock_run.call_args_list if "run" in call.args[0]]

    return passed, commands

def test_generated_tests_run_separately(tmp_path):
    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    overrides = {"tests_generated/test_shop_cart.py": "def test_x():\n    pass\n"}

    passed, commands = run_project_with_results(project_root, project_files, overrides, [0, 0])

    assert passed is True
    assert len(commands) == 2
    assert "--ignore" in commands[0] and "tests_generated" in commands[0]
    assert "addopts=" in commands[1]
    assert "tests_generated/test_shop_cart.py" in commands[1]

def test_generated_tests_must_collect(tmp_path):
    # Exit 5 (nothing collected) is fine for the project's own suite,
    # but generated tests that collect nothing are a failure.
    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    overrides = {"tests_generated/test_shop_cart.py": "x = 1\n"}

    passed, commands = run_project_with_results(project_root, project_files, overrides, [5, 5])

    assert passed is False
    assert len(commands) == 2

def test_project_without_tests_skips_suite(tmp_path):
    project_root = tmp_path / "project"
    project_root.mkdir()
    (project_root / "app.py").write_text("x = 1\n", encoding="utf-8")
    project_files = discover_project_files(project_root)

    with patch("sandbox.subprocess.run") as mock_run:
        assert run_project_tests(project_root, project_files, {}, 120, SANDBOX_CONFIG) is True

    mock_run.assert_not_called()

def test_large_data_files_not_copied(tmp_path):
    import sandbox

    project_root = tmp_path / "project"
    target_dir = tmp_path / "sandbox"
    target_dir.mkdir()
    project_files = create_project(project_root)
    (project_root / "big.bin").write_bytes(b"0" * 2048)

    with patch.object(sandbox, "MAX_DATA_FILE_BYTES", 1024):
        copy_project(project_root, project_files, {}, target_dir)

    assert not (target_dir / "big.bin").exists()
    assert (target_dir / "README.md").is_file()

def test_single_file_in_project_copy(tmp_path):
    # v1 with a project root: the whole project is copied and the
    # source file's folder is on the path for "from cart import ...".
    project_root = tmp_path / "project"
    create_project(project_root)
    generated_test = tmp_path / "outside" / "test_cart.py"
    generated_test.parent.mkdir()
    generated_test.write_text("from cart import total\n\ndef test_t():\n    assert total() == 2\n", encoding="utf-8")

    seen = {}

    def fake_run(command, **kwargs):
        if "run" in command and not seen:
            mount = next(part for part in command if part.startswith("type=bind,source="))
            copy_root = Path(mount.split("source=")[1].split(",target=")[0])
            seen["command"] = command
            seen["cart"] = (copy_root / "shop/cart.py").read_text(encoding="utf-8")
            seen["test"] = (copy_root / "tests_generated/test_cart.py").is_file()
        return MagicMock(returncode=0, stdout="", stderr="")

    with patch("sandbox.subprocess.run", side_effect=fake_run):
        passed = run_sandbox_tests(
            "def total():\n    return 2\n",
            str(project_root / "shop/cart.py"),
            str(generated_test),
            30,
            SANDBOX_CONFIG,
            project_root=str(project_root)
        )

    assert passed is True
    assert seen["cart"] == "def total():\n    return 2\n"
    assert seen["test"] is True
    assert any(part.startswith("PYTHONPATH=/app/shop") for part in seen["command"])
    assert "addopts=" in seen["command"]


# ---------------------------------------------------------------------
# Known failures
# ---------------------------------------------------------------------

SUITE_OUTPUT = (
    "....F.F\n"
    "FAILED tests/test_cart.py::test_version - importlib.metadata.PackageNotFoundError\n"
    "FAILED tests/test_cart.py::test_meta[attrs] - PackageNotFoundError\n"
    "2 failed, 120 passed in 3.2s\n"
)

def pytest_result(code, stdout=""):
    return MagicMock(returncode=code, stdout=stdout, stderr="")

def run_with(project_root, project_files, overrides, results, call):
    cleanup = MagicMock(returncode=0, stderr="")
    side_effect = []

    for result in results:
        side_effect += [result, cleanup]

    with patch("sandbox.subprocess.run", side_effect=side_effect):
        return call(project_root, project_files, overrides)

def test_parse_pytest_output():
    from sandbox import parse_pytest_output

    failed, passed = parse_pytest_output(SUITE_OUTPUT + "ERROR tests/test_x.py::test_y - fixture\n")

    assert failed == {
        "tests/test_cart.py::test_version",
        "tests/test_cart.py::test_meta[attrs]",
        "tests/test_x.py::test_y"
    }
    assert passed == 120

def test_baseline_accepts_known_failures(tmp_path):
    from sandbox import run_project_baseline

    project_root = tmp_path / "project"
    project_files = create_project(project_root)

    # Strict run fails, then the run with known failures passes.
    baseline = run_with(
        project_root, project_files, {},
        [pytest_result(1, SUITE_OUTPUT), pytest_result(1, SUITE_OUTPUT)],
        lambda root, files, overrides: run_project_baseline(root, files, overrides, 120, SANDBOX_CONFIG, True)
    )

    assert baseline["ok"] is True
    assert baseline["known_failures"] == [
        "tests/test_cart.py::test_meta[attrs]",
        "tests/test_cart.py::test_version"
    ]

def test_baseline_strict_when_disabled(tmp_path):
    from sandbox import run_project_baseline

    project_root = tmp_path / "project"
    project_files = create_project(project_root)

    baseline = run_with(
        project_root, project_files, {},
        [pytest_result(1, SUITE_OUTPUT)],
        lambda root, files, overrides: run_project_baseline(root, files, overrides, 120, SANDBOX_CONFIG, False)
    )

    assert baseline["ok"] is False
    assert "tests/test_cart.py::test_version" in baseline["failed_tests"]
    assert "120 passed" in baseline["output"]

@pytest.mark.parametrize("code, output", [
    (2, "ERROR tests/test_cart.py - ImportError\n1 error in 0.1s\n"),
    (1, "FAILED tests/test_cart.py::test_a - x\n1 failed in 0.1s\n")
])
def test_baseline_never_accepts_errors_or_nothing_passing(tmp_path, code, output):
    from sandbox import run_project_baseline

    project_root = tmp_path / "project"
    project_files = create_project(project_root)

    baseline = run_with(
        project_root, project_files, {},
        [pytest_result(code, output)],
        lambda root, files, overrides: run_project_baseline(root, files, overrides, 120, SANDBOX_CONFIG, True)
    )

    assert baseline["ok"] is False

def test_known_failures_allowed_but_new_ones_not(tmp_path):
    from sandbox import with_known_failures

    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    config = with_known_failures(
        {"sandbox": SANDBOX_CONFIG},
        ["tests/test_cart.py::test_version", "tests/test_cart.py::test_meta[attrs]"]
    )

    def check(root, files, overrides):
        return run_project_tests(root, files, overrides, 120, config["sandbox"])

    assert run_with(project_root, project_files, {}, [pytest_result(1, SUITE_OUTPUT)], check) is True

    new_failure = SUITE_OUTPUT.replace("2 failed", "3 failed") + "FAILED tests/test_cart.py::test_total - x\n"

    assert run_with(project_root, project_files, {}, [pytest_result(1, new_failure)], check) is False

def test_generated_tests_get_no_known_failures(tmp_path):
    from sandbox import with_known_failures

    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    config = with_known_failures({"sandbox": SANDBOX_CONFIG}, ["tests_generated/test_shop_cart.py::test_x"])
    overrides = {"tests_generated/test_shop_cart.py": "def test_x():\n    assert False\n"}

    generated_output = "FAILED tests_generated/test_shop_cart.py::test_x - x\n1 failed in 0.1s\n"

    passed = run_with(
        project_root, project_files, overrides,
        [pytest_result(0, "1 passed\n"), pytest_result(1, generated_output)],
        lambda root, files, o: run_project_tests(root, files, o, 120, config["sandbox"])
    )

    assert passed is False

def test_parse_failed_line_edge_cases():
    from sandbox import parse_failed_line

    assert parse_failed_line("FAILED a.py::t - x - y") == "a.py::t"
    assert parse_failed_line("ERROR a.py") == "a.py"
    assert parse_failed_line("FAILED  - reason") == " - reason"
    assert parse_failed_line("FAILED") is None
    assert parse_failed_line("PASSED a.py::t") is None

def test_passed_count_with_long_digit_runs():
    from sandbox import parse_pytest_output

    failed, passed = parse_pytest_output("1" * 50_000 + " failed\n3 passed in 0.1s\n")

    assert failed == frozenset()
    assert passed == 3

@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_sandbox_directory_is_private(tmp_path):
    from sandbox import sandbox_directory, make_readable

    with sandbox_directory() as mount_dir:
        (Path(mount_dir) / "a.py").write_text("x = 1\n", encoding="utf-8")
        make_readable(mount_dir)

        assert os.stat(os.path.dirname(mount_dir)).st_mode & 0o077 == 0
        assert os.stat(mount_dir).st_mode & 0o777 == 0o755

    assert not os.path.exists(mount_dir)
