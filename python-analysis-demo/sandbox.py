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
from file_manager import write_source_code, resolve_project_path

logger = logging.getLogger(__name__)

# Pytest exit codes:
# 0 = all tests passed
# 1 = some tests failed
# 2 = collection error (e.g. the code under test cannot be imported)
# 5 = no tests were collected
# Other codes (3, 4, Docker errors) indicate an infrastructure problem.
PYTEST_PASSED = 0
PYTEST_TEST_FAILURES = {1, 2, 5}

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

def run_container(command, container_name, test_timeout, sandbox_config):
    """
    Runs the pytest container and returns True when all tests pass.
    Failed tests, collection errors and timeouts return False.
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

def run_sandbox_tests(source_code, source_file_path, test_file_path, test_timeout, sandbox_config):
    container_name = f"python-test-{uuid.uuid4().hex}"

    logger.info("Starting sandbox tests.")

    with tempfile.TemporaryDirectory() as temp_dir:
        source_name = os.path.basename(source_file_path)
        test_name = os.path.basename(test_file_path)
        sandbox_source_path = os.path.join(temp_dir, source_name)
        write_source_code(sandbox_source_path, source_code)
        shutil.copy2(test_file_path, temp_dir)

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

    for config_name in PYTEST_CONFIG_FILES:
        config_path = root_path / config_name

        if config_path.is_file():
            shutil.copy2(config_path, target_path / config_name)

def get_python_path(project_root):
    # Imports work from the project root and, for a src layout, from src/.
    if (Path(project_root) / "src").is_dir():
        return "/app/src:/app"

    return "/app"

def run_project_tests(project_root, project_files, overrides, test_timeout, sandbox_config):
    """
    Runs the project's whole test suite in the sandbox.
    overrides: {relative_path: code} replacing or adding files.
    Returns True when all tests pass.
    """

    container_name = f"python-project-test-{uuid.uuid4().hex}"

    logger.info(
        "Starting project sandbox tests. Overridden files: %s",
        sorted(overrides)
    )

    with tempfile.TemporaryDirectory() as temp_dir:
        copy_project(project_root, project_files, overrides, temp_dir)

        command = build_docker_command(
            container_name,
            temp_dir,
            sandbox_config,
            ["-q"],
            environment={"PYTHONPATH": get_python_path(project_root)}
        )

        return run_container(
            command,
            container_name,
            test_timeout,
            sandbox_config
        )
