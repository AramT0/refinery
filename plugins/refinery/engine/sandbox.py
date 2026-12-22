"""
Runs tests of any language inside an isolated Docker container: no network,
read-only file system, limited memory/CPU/processes, no Linux capabilities.
What to run, and how to read the result, comes from the language's
TestRunner (see languages/base.py).
"""

import os
import secrets
import subprocess
import shutil
import tempfile
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from file_manager import write_source_code, resolve_project_path
from core.paths import is_excluded_directory

logger = logging.getLogger(__name__)

# How a test run ended. These are pytest's exit codes; the runners of
# other tools translate theirs.
# 3 = internal error
# 4 = usage error, which includes a conftest.py that cannot be loaded
# All of them are results of the tests and their configuration: the
# baseline run shows the project's configuration loads. Anything else
# (Docker's 125-127, a killed container) is an infrastructure problem.
PASSED = 0
SOME_FAILED = 1
# The run was interrupted, e.g. because the code under test cannot be imported.
COLLECTION_ERROR = 2
NO_TESTS = 5
EXIT_CODES = {0, 1, 2, 3, 4, 5}

# Generated tests live here in the sandbox copy. Only approval.py may save
# approved ones into the project, and never into this folder.
GENERATED_TESTS_DIR = "tests_generated"

# Other files than source code (test fixtures, data) are copied up to these sizes.
MAX_DATA_FILE_BYTES = 1024 * 1024
MAX_DATA_TOTAL_BYTES = 100 * 1024 * 1024

def new_report_tag():
    return f"@@refinery-{secrets.token_hex(8)}@@"

def get_container_options(container_name, sandbox_config):
    """The limits every test container runs with, in any language."""

    return [
        "docker", "run",
        "--name", container_name,
        "--rm",
        "--network", "none",
        "--memory", sandbox_config["memory"],
        "--cpus", sandbox_config["cpus"],
        "--pids-limit", str(sandbox_config["pids_limit"]),
        "--read-only",
        "--tmpfs", f"/tmp:rw,noexec,nosuid,size={sandbox_config['tmpfs_size']}",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges"
    ]

@dataclass
class TestRun:
    """
    One run of the tests in the sandbox. report_complete: the whole
    report arrived, so failed_tests holds exact test ids (including
    files that could not be collected, also in collect_errors). Without
    it, failed_tests may be cut short.
    """

    exit_code: int | None
    output: str = ""
    failed_tests: frozenset = frozenset()
    passed_count: int = 0
    ok: bool = False
    report_complete: bool = False
    collect_errors: frozenset = frozenset()
    # Exact ids of the tests that ran and passed; needs the report.
    passed_tests: frozenset = frozenset()
    # The errors of the language's type check; None when there was none.
    type_errors: list | None = None

    def output_tail(self, max_lines=40):
        return "\n".join(self.output.splitlines()[-max_lines:])

def is_test_of_file(test_id, path):
    """
    True when test_id ("tests/test_x.py::test_y[a]") belongs to the test
    file path, relative to the project root. Ids are relative to the
    test tool's root folder, which may be a subfolder of the project.
    """

    test_file = test_id.split("::", 1)[0]

    return test_file == path or path.endswith("/" + test_file)

def has_passing_test(test_files, passed_tests):
    """True when a test of one of test_files ran and passed (TX-05)."""

    return any(
        is_test_of_file(test_id, path)
        for test_id in passed_tests
        for path in test_files
    )

def execute_container(command, container_name, test_timeout, sandbox_config, tag, read_output):
    """
    Runs the test container and returns a TestRun (exit_code None on a
    timeout). read_output(exit_code, output, tag) makes it from the output. Infrastructure errors (e.g. Docker is not running, or the
    container could not be removed) raise RuntimeError.
    """

    logger.debug("Sandbox container name: %s", container_name)

    try:
        run = run_container(command, test_timeout, tag, read_output)
    except BaseException:
        # The run's own error is the one to report; a cleanup problem on
        # top of it is only logged.
        try:
            remove_container(container_name, sandbox_config)
        except RuntimeError as cleanup_error:
            logger.warning("%s", cleanup_error)
        raise

    # A container that may still run is an infrastructure problem: no
    # verdict is given while that is unclear.
    remove_container(container_name, sandbox_config)

    return run

def run_container(command, test_timeout, tag, read_output):
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=test_timeout
        )
    except subprocess.TimeoutExpired:
        return TestRun(None, f"Timed out after {test_timeout} seconds.")

    logger.debug("Sandbox return code: %s", result.returncode)
    logger.debug("Sandbox output:\n%s", result.stdout)

    if result.returncode not in EXIT_CODES:
        raise RuntimeError(
            f"Unexpected sandbox return code: {result.returncode}. "
            "Check that Docker is running and the sandbox image exists (run check_setup).\n"
            f"{(result.stderr or '')[-500:]}"
        )

    # Test tools write errors that stop them before any test runs to
    # stderr, so both are kept.
    output = (result.stdout or "") + (result.stderr or "")

    return read_output(result.returncode, output, tag)

def remove_container(container_name, sandbox_config):
    """Makes sure the container is gone; raises RuntimeError when that is unclear."""

    logger.debug("Cleaning up sandbox container: %s", container_name)

    try:
        cleanup_result = subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            text=True,
            timeout=sandbox_config["cleanup_timeout"]
        )
    except (subprocess.TimeoutExpired, OSError) as error:
        raise RuntimeError(
            f"The test container {container_name} could not be removed ({error}). "
            "Check Docker, remove the container with 'docker rm -f', then try again."
        ) from error

    # --rm may have removed it already.
    if cleanup_result.returncode != 0 and "no such container" not in (cleanup_result.stderr or "").lower():
        raise RuntimeError(
            f"The test container {container_name} could not be removed "
            f"(return code {cleanup_result.returncode}). Check Docker, then try again."
        )

def judge_run(run, no_tests_ok=False, known_failures=frozenset()):
    """
    True when all tests pass. "No tests collected" passes only with
    no_tests_ok. Tests that already failed before any change (known
    failures) may still fail, but nothing else may; that exception needs
    the report's exact test ids (TX-06).
    """

    if run.exit_code is None:
        logger.warning("Sandbox tests %s", run.output.lower())
        return False

    if run.exit_code == PASSED:
        logger.info("Sandbox tests passed successfully.")
        return True

    if run.exit_code == NO_TESTS and no_tests_ok:
        logger.info("Sandbox collected no tests; nothing to break.")
        return True

    if (
        run.exit_code == SOME_FAILED
        and run.report_complete
        and not run.collect_errors
        and known_failures
        and run.failed_tests
        and run.failed_tests <= frozenset(known_failures)
    ):
        logger.info(
            "Sandbox tests passed except %s test(s) that already failed before any change.",
            len(run.failed_tests)
        )
        return True

    new_failures = sorted(run.failed_tests - frozenset(known_failures))

    logger.warning(
        "Sandbox tests failed. Return code: %s | New failures: %s\n%s",
        run.exit_code,
        new_failures[:20],
        run.output_tail()
    )
    return False

def copy_project(project_root, project_files, overrides, target_dir, hidden_files=frozenset()):
    """
    Copies the project's source files into target_dir, keeping the
    directory structure. Files listed in overrides are written with the
    given content instead, e.g. candidate code or generated tests.
    hidden_files: names of hidden files that the tests need.
    """

    root_path = Path(project_root)
    target_path = Path(target_dir)

    for relative_path in project_files.all_files:
        if relative_path in overrides:
            continue

        destination = target_path / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root_path / relative_path, destination)

    # Override paths can come from an MCP payload, so they are checked
    # to stay inside the sandbox directory.
    for relative_path, content in overrides.items():
        destination = resolve_project_path(target_path, relative_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        write_source_code(destination, content)

    copy_data_files(root_path, target_path, hidden_files)

    make_readable(target_path)

def copy_data_files(root_path, target_path, hidden_files):
    """
    Copies the project's other files (test settings, fixtures, data) so
    tests that read them work. Large files are left out, and so are hidden
    ones such as .env, except hidden_files.
    """

    total_bytes = 0

    for directory, directory_names, file_names in os.walk(root_path):
        current = Path(directory)

        directory_names[:] = [
            name for name in directory_names
            if not is_excluded_directory(current / name)
        ]

        for name in file_names:
            if name.startswith(".") and name not in hidden_files:
                continue

            source = current / name
            destination = target_path / source.relative_to(root_path)

            # Source code of the run, such as a proposed change, is there
            # already and must stay.
            if destination.exists():
                continue

            if source.is_symlink() or not source.is_file():
                continue

            size = source.stat().st_size

            if size > MAX_DATA_FILE_BYTES:
                logger.debug("Data file too large for the sandbox: %s", source)
                continue

            if total_bytes + size > MAX_DATA_TOTAL_BYTES:
                logger.warning("Sandbox data limit reached; remaining data files are not copied.")
                return

            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            total_bytes += size

@contextmanager
def sandbox_directory():
    """
    A folder for the files the container reads. It is created inside a
    private temporary folder (mode 0700), so other users on the host cannot
    reach it, even after make_readable opens it for the container's user.
    """

    with tempfile.TemporaryDirectory(prefix="refinery-sandbox-") as private_dir:
        mount_dir = os.path.join(private_dir, "app")
        os.mkdir(mount_dir)
        yield mount_dir

def make_readable(directory):
    """
    The container runs as another user than the one who made the copy. On
    Linux the bind mount keeps the host permissions, so the copy is made
    readable for all users. Only the container can reach it: the copy lies
    in a private folder (see sandbox_directory) and is mounted read-only.
    """

    if os.name == "nt":
        return

    # Safe: the folder is inside a private 0700 folder, see sandbox_directory.
    for current, directory_names, file_names in os.walk(directory):
        os.chmod(current, 0o755)  # NOSONAR

        for name in file_names:
            os.chmod(os.path.join(current, name), 0o644)  # NOSONAR

def lost_tests(run, required_passing):
    """The tests of required_passing that did not pass in run, sorted."""

    if not required_passing:
        return []

    if not run.report_complete:
        # Without the report nothing proves they ran.
        return sorted(required_passing)

    return sorted(set(required_passing) - run.passed_tests)

def reject_lost_tests(run, sandbox_config):
    """
    Every test that passed on the original code must pass again: a change
    may not make a test skip or disappear (TX-05).
    """

    lost = lost_tests(run, sandbox_config.get("baseline_passed", ()))

    if run.ok and lost:
        logger.warning("%s test(s) that passed before no longer pass: %s", len(lost), lost[:20])
        run.ok = False
        run.output = (
            "Tests that passed on the original code no longer pass or no longer run: "
            f"{', '.join(lost[:10])}\n" + run.output
        )
