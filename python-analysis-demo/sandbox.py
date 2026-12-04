"""
Runs pytest inside an isolated Docker container: no network, read-only
file system, limited memory/CPU/processes, no Linux capabilities.
Supports a single source file with one test file (v1.0) and a whole
project with its full test suite (v2.0).
"""

import os
import subprocess
import shutil
import tempfile
import uuid
import logging
from pathlib import Path
from file_manager import write_source_code, resolve_project_path, read_source_code
from project_scanner import discover_project_files, is_excluded_directory

logger = logging.getLogger(__name__)

# Pytest exit codes:
# 0 = all tests passed
# 1 = some tests failed
# 2 = collection error (e.g. the code under test cannot be imported)
# 5 = no tests were collected
# Other codes (3, 4, Docker errors) indicate an infrastructure problem.
PYTEST_PASSED = 0
PYTEST_TEST_FAILURES = {1, 2, 5}
PYTEST_NO_TESTS = 5

# Generated tests live here in the sandbox copy; they are never written
# into the user's project.
GENERATED_TESTS_DIR = "tests_generated"

# Non-Python files (test fixtures, data) are copied up to these sizes.
MAX_DATA_FILE_BYTES = 1024 * 1024
MAX_DATA_TOTAL_BYTES = 100 * 1024 * 1024

# Project-level files that configure pytest, e.g. "pythonpath" or markers.
PYTEST_CONFIG_FILES = ["pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini"]

def build_docker_command(container_name, mount_dir, sandbox_config, pytest_args, environment=None):
    command = [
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
        "--security-opt", "no-new-privileges",
        "--mount",
        f"type=bind,source={mount_dir},target=/app,readonly"
    ]

    for name, value in (environment or {}).items():
        command += ["--env", f"{name}={value}"]

    command += [
        sandbox_config["image"],
        "python", "-B", "-m", "pytest",
        *pytest_args,
        "-p", "no:cacheprovider"
    ]

    return command

def run_container(command, container_name, test_timeout, sandbox_config, no_tests_ok=False):
    """
    Runs the pytest container and returns True when all tests pass.
    Failed tests, collection errors and timeouts return False.
    "No tests collected" passes only when no_tests_ok is set.
    Infrastructure errors (e.g. Docker is not running) raise RuntimeError.
    """

    logger.debug("Sandbox container name: %s", container_name)

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=test_timeout
        )

        logger.debug("Sandbox return code: %s", result.returncode)
        logger.debug("Sandbox output:\n%s", result.stdout)

        if result.returncode == PYTEST_PASSED:
            logger.info("Sandbox tests passed successfully.")
            return True
        elif result.returncode == PYTEST_NO_TESTS and no_tests_ok:
            logger.info("Sandbox collected no tests; nothing to break.")
            return True
        elif result.returncode in PYTEST_TEST_FAILURES:
            logger.warning(
                "Sandbox tests failed. Pytest return code: %s",
                result.returncode
            )
            return False
        else:
            raise RuntimeError(
                f"Unexpected sandbox return code: {result.returncode}\n"
                f"{result.stderr}"
            )
    except subprocess.TimeoutExpired:
        logger.warning(
            "Sandbox tests timed out after %s seconds.",
            test_timeout
        )
        return False
    finally:
        logger.debug("Cleaning up sandbox container: %s", container_name)
        cleanup_result = subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            text=True,
            timeout=sandbox_config["cleanup_timeout"]
        )
        if cleanup_result.returncode != 0:
            if "No such container" not in cleanup_result.stderr:
                raise RuntimeError(
                    f"Container cleanup failed. "
                    f"Return code: {cleanup_result.returncode}"
                )

# ---------------------------------------------------------------------
# Single file (v1.0)
# ---------------------------------------------------------------------

def run_sandbox_tests(source_code, source_file_path, test_file_path, test_timeout, sandbox_config, project_root=None):
    """
    Runs one test file against source_code. With project_root, the whole
    project is copied, so tests that import packages, conftest.py or data
    files work; otherwise only the two files are copied.
    """

    if project_root is not None:
        return run_single_file_in_project(
            source_code,
            source_file_path,
            test_file_path,
            test_timeout,
            sandbox_config,
            project_root
        )

    container_name = f"python-test-{uuid.uuid4().hex}"

    logger.info("Starting sandbox tests.")

    with tempfile.TemporaryDirectory() as temp_dir:
        source_name = os.path.basename(source_file_path)
        test_name = os.path.basename(test_file_path)
        sandbox_source_path = os.path.join(temp_dir, source_name)
        write_source_code(sandbox_source_path, source_code)
        shutil.copy2(test_file_path, temp_dir)

        make_readable(temp_dir)

        command = build_docker_command(
            container_name,
            temp_dir,
            sandbox_config,
            [test_name, "-v"]
        )

        return run_container(
            command,
            container_name,
            test_timeout,
            sandbox_config
        )

# ---------------------------------------------------------------------
# Whole project (v2.0)
# ---------------------------------------------------------------------

def copy_project(project_root, project_files, overrides, target_dir):
    """
    Copies the project's Python files into target_dir, keeping the
    directory structure. Files listed in overrides are written with the
    given content instead, e.g. candidate code or generated tests.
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

    copy_data_files(root_path, target_path)

    make_readable(target_path)

def copy_data_files(root_path, target_path):
    """
    Copies the project's other files (pytest configuration, fixtures, data)
    so tests that read them work. Hidden files such as .env and large files
    are left out.
    """

    total_bytes = 0

    for directory, directory_names, file_names in os.walk(root_path):
        current = Path(directory)

        directory_names[:] = [
            name for name in directory_names
            if not is_excluded_directory(current / name)
        ]

        for name in file_names:
            if name.endswith(".py") or name.startswith("."):
                continue

            source = current / name

            if source.is_symlink() or not source.is_file():
                continue

            size = source.stat().st_size

            if size > MAX_DATA_FILE_BYTES:
                logger.debug("Data file too large for the sandbox: %s", source)
                continue

            if total_bytes + size > MAX_DATA_TOTAL_BYTES:
                logger.warning("Sandbox data limit reached; remaining data files are not copied.")
                return

            destination = target_path / source.relative_to(root_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            total_bytes += size

def make_readable(directory):
    """
    Temporary folders are private to the user who creates them, but the
    container runs as another user. On Linux the bind mount keeps the
    host permissions, so the copy is made readable for everyone.
    """

    if os.name == "nt":
        return

    for current, directory_names, file_names in os.walk(directory):
        os.chmod(current, 0o755)

        for name in file_names:
            os.chmod(os.path.join(current, name), 0o644)

def get_python_path(project_root):
    # Imports work from the project root and, for a src layout, from src/.
    if (Path(project_root) / "src").is_dir():
        return "/app/src:/app"

    return "/app"

def run_pytest(temp_dir, project_root, pytest_args, test_timeout, sandbox_config, no_tests_ok, python_path=None):
    container_name = f"python-project-test-{uuid.uuid4().hex}"

    command = build_docker_command(
        container_name,
        temp_dir,
        sandbox_config,
        pytest_args,
        environment={"PYTHONPATH": python_path or get_python_path(project_root)}
    )

    return run_container(
        command,
        container_name,
        test_timeout,
        sandbox_config,
        no_tests_ok=no_tests_ok
    )

def run_project_tests(project_root, project_files, overrides, test_timeout, sandbox_config):
    """
    Runs the project's test suite in the sandbox, then the generated tests
    on their own. overrides: {relative_path: code} replacing or adding files.
    Returns True when both pass.

    The project's suite runs as the project configures it (testpaths,
    addopts), so tests it excludes on purpose stay excluded. Generated
    tests run separately with the project's addopts cleared and must
    collect at least one test, so a project setting can never skip them
    silently.
    """

    generated_tests = sorted(
        path for path in overrides
        if path.startswith(f"{GENERATED_TESTS_DIR}/")
    )

    logger.info(
        "Starting project sandbox tests. Overridden files: %s",
        sorted(overrides)
    )

    if not project_files.test_files and not generated_tests:
        logger.info("The project has no tests to run.")
        return True

    with tempfile.TemporaryDirectory() as temp_dir:
        copy_project(project_root, project_files, overrides, temp_dir)

        if project_files.test_files:
            suite_args = ["-q"]

            # The generated tests get their own run below.
            if generated_tests:
                suite_args += ["--ignore", GENERATED_TESTS_DIR]

            if not run_pytest(temp_dir, project_root, suite_args, test_timeout, sandbox_config, no_tests_ok=True):
                return False

        if generated_tests:
            return run_pytest(
                temp_dir,
                project_root,
                ["-q", "-o", "addopts=", *generated_tests],
                test_timeout,
                sandbox_config,
                no_tests_ok=False
            )

        return True

def run_single_file_in_project(source_code, source_file_path, test_file_path, test_timeout, sandbox_config, project_root):
    root_path = Path(project_root).resolve()
    source_path = Path(source_file_path).resolve()
    test_path = Path(test_file_path).resolve()

    project_files = discover_project_files(root_path, max_project_files=100000)
    relative_source = source_path.relative_to(root_path).as_posix()
    overrides = {relative_source: source_code}

    if test_path.is_relative_to(root_path):
        relative_test = test_path.relative_to(root_path).as_posix()
        pytest_args = ["-v", relative_test]
    else:
        # A generated test lives outside the project until it is approved.
        relative_test = f"{GENERATED_TESTS_DIR}/{test_path.name}"
        overrides[relative_test] = read_source_code(test_path)
        pytest_args = ["-v", "-o", "addopts=", relative_test]

    # Single file tests import the module by its file name, e.g.
    # "from calculator import ...", so its folder is on the path too.
    source_dir = "/app/" + source_path.parent.relative_to(root_path).as_posix()
    python_path = ":".join(dict.fromkeys([source_dir.rstrip("/.") or "/app", *get_python_path(root_path).split(":")]))

    logger.info("Starting single file sandbox tests in a project copy: %s", relative_test)

    with tempfile.TemporaryDirectory() as temp_dir:
        copy_project(root_path, project_files, overrides, temp_dir)

        return run_pytest(
            temp_dir,
            root_path,
            pytest_args,
            test_timeout,
            sandbox_config,
            no_tests_ok=False,
            python_path=python_path
        )
