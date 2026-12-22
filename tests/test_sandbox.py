import re
import os
import subprocess
from unittest.mock import patch, MagicMock
import pytest
from pathlib import Path
from languages.python.pytest_runner import get_python_path
from project.test_runs import run_project_tests
from services.docker import Docker
from services.sandbox import copy_project
from project_files import find_python_files

# The report plugin's tag for every run in these tests (see report()).
TAG = "@@refinery-test@@"

@pytest.fixture(autouse=True)
def fixed_report_tag():
    with patch("languages.python.pytest_runner.new_report_tag", return_value=TAG):
        yield

def report(passed=(), failed=(), collect_errors=(), skipped=(), done=0):
    """The lines the sandbox's report plugin prints at the end of a run."""

    lines = [f'{TAG}{{"test": "{test}", "outcome": "passed"}}' for test in passed]
    lines += [f'{TAG}{{"test": "{test}", "outcome": "failed"}}' for test in failed]
    lines += [f'{TAG}{{"test": "{test}", "outcome": "skipped"}}' for test in skipped]
    lines += [f'{TAG}{{"collect_error": "{path}"}}' for path in collect_errors]
    lines.append(f'{TAG}{{"done": {done}}}')

    return "\n".join(lines) + "\n"

SANDBOX_CONFIG = {
    "language": "python",
    "image": "python-test-sandbox",
    "memory": "256m",
    "cpus": "0.5",
    "pids_limit": 64,
    "tmpfs_size": "64m",
    "cleanup_timeout": 10
}

def run_with_result(tmp_path, pytest_result, cleanup_result=None):
    (tmp_path / "example.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (tmp_path / "test_example.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
    cleanup_result = cleanup_result or MagicMock(returncode=0, stderr="")

    with patch(
        "services.docker.subprocess.run",
        side_effect=[pytest_result, cleanup_result]
    ):
        return run_project_tests(
            tmp_path,
            find_python_files(tmp_path),
            {},
            30,
            SANDBOX_CONFIG,
            Docker()
        )

# A project's own suite may collect no tests (5): nothing to break.
# Exit codes 3 and 4 (internal or usage error, e.g. a conftest.py that
# cannot be loaded) are failed runs, not infrastructure errors (BUG-08).
@pytest.mark.parametrize("return_code, expected", [
    (0, True),
    (1, False),
    (2, False),
    (3, False),
    (4, False),
    (5, True)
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

# BUG-13: a cleanup problem is reported as an infrastructure error with
# instructions, never as a bare TimeoutExpired.
@pytest.mark.parametrize("cleanup", [
    subprocess.TimeoutExpired(cmd="docker", timeout=10),
    MagicMock(returncode=1, stderr="Error response from daemon: busy")
])
def test_cleanup_failure_is_an_infrastructure_error(tmp_path, cleanup):
    passing = MagicMock(returncode=0, stdout="", stderr="")

    with pytest.raises(RuntimeError, match="could not be removed"):
        run_with_result(tmp_path, passing, cleanup)

def test_container_already_gone_is_fine(tmp_path):
    passing = MagicMock(returncode=0, stdout="", stderr="")
    gone = MagicMock(returncode=1, stderr="Error: No such container: python-project-test-x")

    assert run_with_result(tmp_path, passing, gone) is True

def test_run_error_is_not_hidden_by_cleanup_error(tmp_path):
    docker_error = MagicMock(returncode=125, stdout="", stderr="daemon error")
    cleanup = subprocess.TimeoutExpired(cmd="docker", timeout=10)

    with pytest.raises(RuntimeError, match="Unexpected sandbox return code"):
        run_with_result(tmp_path, docker_error, cleanup)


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

    return find_python_files(root)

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
        "services.docker.subprocess.run",
        side_effect=[pytest_result, cleanup_result]
    ) as mock_run:
        passed = run_project_tests(project_root, project_files, {}, 120, SANDBOX_CONFIG, Docker())

    command = mock_run.call_args_list[0].args[0]

    assert passed is True
    assert "--network" in command and "none" in command
    assert "PYTHONPATH=/refinery-plugin:/app" in command
    assert f"REFINERY_REPORT_TAG={TAG}" in command
    assert command[-6:] == ["-q", "-rfE", "-p", "no:cacheprovider", "-p", "_refinery_sandbox_report"]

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

    # A result is an exit code (empty output) or (exit code, stdout).
    for result in results:
        code, stdout = result if isinstance(result, tuple) else (result, "")
        side_effect += [MagicMock(returncode=code, stdout=stdout, stderr=""), cleanup_result]

    with patch("services.docker.subprocess.run", side_effect=side_effect) as mock_run:
        passed = run_project_tests(project_root, project_files, overrides, 120, SANDBOX_CONFIG, Docker())

    commands = [call.args[0] for call in mock_run.call_args_list if "run" in call.args[0]]

    return passed, commands

def test_generated_tests_run_separately(tmp_path):
    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    overrides = {"tests_generated/test_shop_cart.py": "def test_x():\n    pass\n"}

    passed, commands = run_project_with_results(
        project_root, project_files, overrides,
        [0, (0, report(passed=["tests_generated/test_shop_cart.py::test_x"]))]
    )

    assert passed is True
    assert len(commands) == 2
    # Only the generated file is left out of the suite, never the folder
    # (TX-09): the project may keep its own tests there.
    ignored = [commands[0][i + 1] for i, part in enumerate(commands[0]) if part == "--ignore"]
    assert ignored == ["tests_generated/test_shop_cart.py"]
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
    project_files = find_python_files(project_root)

    with patch("services.docker.subprocess.run") as mock_run:
        assert run_project_tests(project_root, project_files, {}, 120, SANDBOX_CONFIG, Docker()) is True

    mock_run.assert_not_called()

def test_large_data_files_not_copied(tmp_path):
    from services import sandbox
    from languages.python import pytest_runner

    project_root = tmp_path / "project"
    target_dir = tmp_path / "sandbox"
    target_dir.mkdir()
    project_files = create_project(project_root)
    (project_root / "big.bin").write_bytes(b"0" * 2048)

    with patch.object(sandbox, "MAX_DATA_FILE_BYTES", 1024):
        copy_project(project_root, project_files, {}, target_dir)

    assert not (target_dir / "big.bin").exists()
    assert (target_dir / "README.md").is_file()

# ---------------------------------------------------------------------
# Known failures
# ---------------------------------------------------------------------

SUITE_OUTPUT = (
    "....F.F\n"
    "FAILED tests/test_cart.py::test_version - importlib.metadata.PackageNotFoundError\n"
    "FAILED tests/test_cart.py::test_meta[attrs] - PackageNotFoundError\n"
    "2 failed, 120 passed in 3.2s\n"
)

SUITE_REPORT = SUITE_OUTPUT + report(
    passed=["tests/test_cart.py::test_total", "tests/test_cart.py::test_other"],
    failed=["tests/test_cart.py::test_version", "tests/test_cart.py::test_meta[attrs]"],
    done=1
)

def pytest_result(code, stdout=""):
    return MagicMock(returncode=code, stdout=stdout, stderr="")

def run_with(project_root, project_files, overrides, results, call):
    cleanup = MagicMock(returncode=0, stderr="")
    side_effect = []

    for result in results:
        side_effect += [result, cleanup]

    with patch("services.docker.subprocess.run", side_effect=side_effect):
        return call(project_root, project_files, overrides)

def test_parse_pytest_output():
    from languages.python.pytest_runner import parse_pytest_output

    failed, passed = parse_pytest_output(SUITE_OUTPUT + "ERROR tests/test_x.py::test_y - fixture\n")

    assert failed == {
        "tests/test_cart.py::test_version",
        "tests/test_cart.py::test_meta[attrs]",
        "tests/test_x.py::test_y"
    }
    assert passed == 120

@pytest.mark.parametrize("output", [
    "toolz/tests/test_a.py::test_x\ntoolz/tests/test_a.py::test_y[1]\ntoolz/tests/test_b.py::test_z\n\n3 tests collected in 0.1s\n",
    # A project whose addopts already add -q gets one line per file.
    "toolz/tests/test_a.py: 2\ntoolz/tests/test_b.py: 1\n\n3 tests collected in 0.1s\n"
])
def test_collected_test_files(tmp_path, output):
    from languages.python.pytest_runner import collect_test_files

    project_root = tmp_path / "project"
    project_files = create_project(project_root)

    collected = run_with(
        project_root, project_files, {}, [pytest_result(0, output)],
        lambda root, files, overrides: collect_test_files(root, files, 120, SANDBOX_CONFIG, Docker())
    )

    assert collected == {"toolz/tests/test_a.py", "toolz/tests/test_b.py"}

# pytest 9 exits with 4 when a conftest.py cannot be loaded (BUG-08).
@pytest.mark.parametrize("return_code", [1, 4])
def test_baseline_shows_why_pytest_could_not_start(tmp_path, return_code):
    from project.test_runs import run_project_baseline

    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    conftest_error = MagicMock(
        returncode=return_code,
        stdout="",
        stderr="pluggy.PluginValidationError: hookimpl pytest_collect_file(path, parent)\n"
    )

    baseline = run_with(
        project_root, project_files, {}, [conftest_error],
        lambda root, files, overrides: run_project_baseline(root, files, overrides, 120, SANDBOX_CONFIG, True, Docker())
    )

    assert baseline["ok"] is False
    assert "PluginValidationError" in baseline["output"]

def test_baseline_accepts_known_failures(tmp_path):
    from project.test_runs import run_project_baseline

    project_root = tmp_path / "project"
    project_files = create_project(project_root)

    # Strict run fails, then the run with known failures passes.
    baseline = run_with(
        project_root, project_files, {},
        [pytest_result(1, SUITE_REPORT), pytest_result(1, SUITE_REPORT)],
        lambda root, files, overrides: run_project_baseline(root, files, overrides, 120, SANDBOX_CONFIG, True, Docker())
    )

    assert baseline["ok"] is True
    assert baseline["known_failures"] == [
        "tests/test_cart.py::test_meta[attrs]",
        "tests/test_cart.py::test_version"
    ]

def test_baseline_strict_when_disabled(tmp_path):
    from project.test_runs import run_project_baseline

    project_root = tmp_path / "project"
    project_files = create_project(project_root)

    baseline = run_with(
        project_root, project_files, {},
        [pytest_result(1, SUITE_OUTPUT)],
        lambda root, files, overrides: run_project_baseline(root, files, overrides, 120, SANDBOX_CONFIG, False, Docker())
    )

    assert baseline["ok"] is False
    assert "tests/test_cart.py::test_version" in baseline["failed_tests"]
    assert "120 passed" in baseline["output"]

@pytest.mark.parametrize("code, output", [
    (2, "ERROR tests/test_cart.py - ImportError\n1 error in 0.1s\n"),
    (1, "FAILED tests/test_cart.py::test_a - x\n1 failed in 0.1s\n")
])
def test_baseline_never_accepts_errors_or_nothing_passing(tmp_path, code, output):
    from project.test_runs import run_project_baseline

    project_root = tmp_path / "project"
    project_files = create_project(project_root)

    baseline = run_with(
        project_root, project_files, {},
        [pytest_result(code, output)],
        lambda root, files, overrides: run_project_baseline(root, files, overrides, 120, SANDBOX_CONFIG, True, Docker())
    )

    assert baseline["ok"] is False

def test_known_failures_allowed_but_new_ones_not(tmp_path):
    from project.test_runs import with_known_failures

    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    config = with_known_failures(
        {"sandbox": SANDBOX_CONFIG},
        ["tests/test_cart.py::test_version", "tests/test_cart.py::test_meta[attrs]"]
    )

    def check(root, files, overrides):
        return run_project_tests(root, files, overrides, 120, config["sandbox"], Docker())

    assert run_with(project_root, project_files, {}, [pytest_result(1, SUITE_REPORT)], check) is True

    new_failure = report(
        passed=["tests/test_cart.py::test_other"],
        failed=["tests/test_cart.py::test_version", "tests/test_cart.py::test_total"],
        done=1
    )

    assert run_with(project_root, project_files, {}, [pytest_result(1, new_failure)], check) is False

def test_generated_tests_get_no_known_failures(tmp_path):
    from project.test_runs import with_known_failures

    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    config = with_known_failures({"sandbox": SANDBOX_CONFIG}, ["tests_generated/test_shop_cart.py::test_x"])
    overrides = {"tests_generated/test_shop_cart.py": "def test_x():\n    assert False\n"}

    generated_output = "FAILED tests_generated/test_shop_cart.py::test_x - x\n1 failed in 0.1s\n"

    passed = run_with(
        project_root, project_files, overrides,
        [pytest_result(0, "1 passed\n"), pytest_result(1, generated_output)],
        lambda root, files, o: run_project_tests(root, files, o, 120, config["sandbox"], Docker())
    )

    assert passed is False

def test_parse_failed_line_edge_cases():
    from languages.python.pytest_runner import parse_failed_line

    assert parse_failed_line("FAILED a.py::t - x - y") == "a.py::t"
    assert parse_failed_line("ERROR a.py") == "a.py"
    assert parse_failed_line("FAILED  - reason") == " - reason"
    assert parse_failed_line("FAILED") is None
    assert parse_failed_line("PASSED a.py::t") is None

def test_passed_count_with_long_digit_runs():
    from languages.python.pytest_runner import parse_pytest_output

    failed, passed = parse_pytest_output("1" * 50_000 + " failed\n3 passed in 0.1s\n")

    assert failed == frozenset()
    assert passed == 3

@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_sandbox_directory_is_private(tmp_path):
    from services.sandbox import sandbox_directory, make_readable

    with sandbox_directory() as mount_dir:
        (Path(mount_dir) / "a.py").write_text("x = 1\n", encoding="utf-8")
        make_readable(mount_dir)

        assert os.stat(os.path.dirname(mount_dir)).st_mode & 0o077 == 0
        assert os.stat(mount_dir).st_mode & 0o777 == 0o755

    assert not os.path.exists(mount_dir)


# ---------------------------------------------------------------------
# Exact test ids from the report plugin (TX-06)
# ---------------------------------------------------------------------

def check_known(tmp_path, known, stdout, code=1):
    from project.test_runs import with_known_failures

    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    config = with_known_failures({"sandbox": SANDBOX_CONFIG}, known)

    return run_with(
        project_root, project_files, {}, [pytest_result(code, stdout)],
        lambda root, files, overrides: run_project_tests(root, files, overrides, 120, config["sandbox"], Docker())
    )

def test_new_parametrized_failure_is_not_a_known_one(tmp_path):
    # pytest's summary cuts both ids at " - " to "test_total[price"; the
    # report keeps them apart.
    known = ["tests/test_cart.py::test_total[price - case0]"]
    summary = (
        "FAILED tests/test_cart.py::test_total[price - case0] - assert 1 == 0\n"
        "FAILED tests/test_cart.py::test_total[price - case1] - assert 2 == 1\n"
    )

    only_known = summary + report(
        passed=["tests/test_cart.py::test_total[price - case1]"],
        failed=known,
        done=1
    )
    both = summary + report(
        failed=known + ["tests/test_cart.py::test_total[price - case1]"],
        done=1
    )

    assert check_known(tmp_path, known, only_known) is True
    assert check_known(tmp_path, known, both) is False

def test_known_failures_need_the_report(tmp_path):
    # Without the plugin's report the summary's ids cannot be trusted.
    known = ["tests/test_cart.py::test_version", "tests/test_cart.py::test_meta[attrs]"]

    assert check_known(tmp_path, known, SUITE_OUTPUT) is False

def test_collection_error_is_never_a_known_failure(tmp_path):
    known = ["tests/test_cart.py::test_version"]
    stdout = report(
        passed=["tests/test_cart.py::test_total"],
        failed=known,
        collect_errors=["tests/test_broken.py"],
        done=1
    )

    assert check_known(tmp_path, known, stdout) is False

def test_forged_report_lines_are_ignored(tmp_path):
    # A test that prints a report-shaped line cannot guess the run's tag.
    known = ["tests/test_cart.py::test_version"]
    forged = (
        "FAILED tests/test_cart.py::test_version - x\n"
        '@@refinery-0000000000000000@@{"test": "tests/test_cart.py::test_version", "outcome": "failed"}\n'
        '@@refinery-0000000000000000@@{"done": 1}\n'
    )

    assert check_known(tmp_path, known, forged) is False

def test_parse_report_reads_only_tagged_lines():
    from languages.python.pytest_runner import parse_report

    output = (
        "....\n"
        'TAG{"test": "a.py::t[x - y]", "outcome": "failed"}\n'
        'TAG{"test": "a.py::u", "outcome": "passed"}\n'
        'TAG{"collect_error": "b.py"}\n'
        "TAGnot json\n"
        'TAG["a list"]\n'
        'TAG{"done": 1}\n'
        "1 failed, 1 passed\n"
    )

    outcomes, collect_errors, complete, human = parse_report(output, "TAG")

    assert outcomes == {"a.py::t[x - y]": "failed", "a.py::u": "passed"}
    assert collect_errors == {"b.py"}
    assert complete is True
    assert "TAG" not in human and "1 failed, 1 passed" in human

def test_report_plugin_reports_exact_ids(tmp_path):
    # Runs the real plugin source in a local pytest (no Docker).
    from services import sandbox
    from languages.python import pytest_runner

    project = tmp_path / "project"
    project.mkdir()
    (project / "test_p.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('v', [0, 1], ids=['price - case0', 'price - case1'])\n"
        "def test_total(v):\n    assert v == 1\n"
        "@pytest.mark.skip\ndef test_skipped():\n    pass\n",
        encoding="utf-8"
    )
    plugin_dir = pytest_runner.write_report_plugin(project)

    env = {**os.environ, "PYTHONPATH": str(plugin_dir), "REFINERY_REPORT_TAG": TAG}
    env.pop("PYTEST_ADDOPTS", None)
    result = subprocess.run(
        [os.sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "-p", pytest_runner.REPORT_PLUGIN_NAME, "test_p.py"],
        cwd=project, capture_output=True, text=True, env=env, timeout=120
    )

    run = pytest_runner.run_from_output(result.returncode, result.stdout + result.stderr, TAG)

    assert run.report_complete is True
    assert run.failed_tests == {"test_p.py::test_total[price - case0]"}
    assert run.passed_count == 1


# ---------------------------------------------------------------------
# Tests that really ran (TX-05)
# ---------------------------------------------------------------------

GENERATED = "tests_generated/test_shop_cart.py"

@pytest.mark.parametrize("generated_stdout", [
    report(done=5),                                                   # nothing collected
    report(skipped=[f"{GENERATED}::test_x"]),                         # everything skipped
    report(passed=["tests_generated/test_other.py::test_y"]),         # another file's test
    "1 passed in 0.1s\n",                                            # no report
])
def test_generated_tests_must_run_and_pass(tmp_path, generated_stdout):
    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    overrides = {GENERATED: "def test_x():\n    pass\n"}
    code = 5 if '"done": 5' in generated_stdout else 0

    passed, _ = run_project_with_results(
        project_root, project_files, overrides, [0, (code, generated_stdout)]
    )

    assert passed is False

def test_tests_that_passed_before_must_pass_again(tmp_path):
    from project.test_runs import with_known_failures

    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    config = with_known_failures(
        {"sandbox": SANDBOX_CONFIG}, [],
        ["tests/test_cart.py::test_total", "tests/test_cart.py::test_other"]
    )

    def check(stdout):
        return run_with(
            project_root, project_files, {}, [pytest_result(0, stdout)],
            lambda root, files, overrides: run_project_tests(root, files, overrides, 120, config["sandbox"], Docker())
        )

    both = report(passed=["tests/test_cart.py::test_total", "tests/test_cart.py::test_other"])

    assert check(both) is True
    assert check(report(passed=["tests/test_cart.py::test_total"])) is False
    assert check(report(passed=["tests/test_cart.py::test_total"], skipped=["tests/test_cart.py::test_other"])) is False
    assert check("2 passed\n") is False

def test_baseline_reports_passed_tests(tmp_path):
    from project.test_runs import run_project_baseline

    project_root = tmp_path / "project"
    project_files = create_project(project_root)
    stdout = report(passed=["tests/test_cart.py::test_total"], skipped=["tests/test_cart.py::test_s"])

    baseline = run_with(
        project_root, project_files, {}, [pytest_result(0, stdout)],
        lambda root, files, overrides: run_project_baseline(root, files, overrides, 120, SANDBOX_CONFIG, True, Docker())
    )

    assert baseline["ok"] is True
    assert baseline["passed_tests"] == ["tests/test_cart.py::test_total"]

def test_test_ids_relative_to_a_subfolder_rootdir():
    from services.sandbox import has_passing_test

    assert has_passing_test(["pkg/tests/test_a.py"], ["tests/test_a.py::test_x"])
    assert has_passing_test(["tests/test_a.py"], ["tests/test_a.py::test_x[a::b]"])
    assert not has_passing_test(["tests/test_a.py"], ["tests/test_ab.py::test_x"])
    assert not has_passing_test(["tests/test_a.py"], [])

@pytest.mark.parametrize("return_code, reason", [
    (137, r"more than 256m of memory"),
    (139, "crashed")
])
def test_killed_test_run_is_a_failed_run_with_a_reason(return_code, reason):
    from services.docker import execute_container

    killed = MagicMock(returncode=return_code, stdout="", stderr="")

    with patch("services.docker.subprocess.run", side_effect=[killed, MagicMock(returncode=0, stderr="")]):
        run = execute_container(["docker", "run"], "name", 30, SANDBOX_CONFIG, TAG, None)

    assert run.exit_code is None and not run.ok
    assert re.search(reason, run.output)

def test_killed_test_run_rejects_only_the_change(tmp_path):
    assert run_with_result(tmp_path, MagicMock(returncode=137, stdout="", stderr="")) is False
