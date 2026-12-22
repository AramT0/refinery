"""
Runs a project's tests (pytest, Jest or Vitest) inside an isolated Docker container: no network,
read-only file system, limited memory/CPU/processes, no Linux capabilities.
"""

import json
import os
import re
import secrets
import subprocess
import shutil
import tempfile
import uuid
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from file_manager import write_source_code, resolve_project_path
from node_project import create_run_script, find_new_type_errors, parse_node_output
from project_scanner import is_excluded_directory

logger = logging.getLogger(__name__)

# Pytest exit codes:
# 0 = all tests passed
# 1 = some tests failed
# 2 = interrupted, e.g. a collection error (the code under test cannot be imported)
# 3 = internal error
# 4 = usage error, which includes a conftest.py that cannot be loaded
# 5 = no tests were collected
# All of them are results of the tests and their configuration: the
# engine's own pytest arguments are fixed, and the baseline run shows the
# project's configuration loads. Anything else (Docker's 125-127, a
# killed container) is an infrastructure problem.
PYTEST_PASSED = 0
PYTEST_SOME_FAILED = 1
PYTEST_COLLECTION_ERROR = 2
PYTEST_NO_TESTS = 5
PYTEST_EXIT_CODES = {0, 1, 2, 3, 4, 5}

# "FAILED tests/test_x.py::test_y - AssertionError" in pytest's summary.
# Only a fallback for the human-readable output: ids that contain " - "
# (e.g. "test_total[price - case0]") are cut there, so verdicts about
# known failures use the report plugin's exact ids instead (TX-06).
FAILED_PREFIXES = ("FAILED ", "ERROR ")
FAILED_REASON = " - "

# The sandbox loads this small pytest plugin, which prints one line per
# test with its exact id and outcome, after the run's random tag. A test
# that prints a line of the same shape cannot guess the tag.
REPORT_PLUGIN_NAME = "_refinery_sandbox_report"
REPORT_PLUGIN_DIR = "/refinery-plugin"
REPORT_TAG_VARIABLE = "REFINERY_REPORT_TAG"
REPORT_OUTCOMES = ("passed", "xpassed", "skipped", "failed", "error")

REPORT_PLUGIN_SOURCE = '''"""Written by Refinery into its test sandbox: one line per test result."""

import json
import os

TAG = os.environ.get("REFINERY_REPORT_TAG", "")
RANK = {"passed": 0, "xpassed": 1, "skipped": 2, "failed": 3, "error": 4}
results = {}
collect_errors = []

def record(nodeid, outcome):
    # A test that passes but fails in teardown is an error.
    if RANK[outcome] >= RANK.get(results.get(nodeid), -1):
        results[nodeid] = outcome

def pytest_runtest_logreport(report):
    if report.when == "call":
        if report.passed:
            record(report.nodeid, "xpassed" if hasattr(report, "wasxfail") else "passed")
        elif report.skipped:
            record(report.nodeid, "skipped")
        else:
            record(report.nodeid, "failed")
    elif report.failed:
        record(report.nodeid, "error")
    elif report.skipped:
        record(report.nodeid, "skipped")

def pytest_collectreport(report):
    if report.failed:
        collect_errors.append(report.nodeid or "<collection>")

def pytest_terminal_summary(terminalreporter, exitstatus):
    write = terminalreporter.write_line
    for nodeid, outcome in results.items():
        write(TAG + json.dumps({"test": nodeid, "outcome": outcome}))
    for nodeid in collect_errors:
        write(TAG + json.dumps({"collect_error": nodeid}))
    write(TAG + json.dumps({"done": int(exitstatus)}))
'''

# Generated tests live here in the sandbox copy. Only approval.py may save
# approved ones into the project, and never into this folder.
GENERATED_TESTS_DIR = "tests_generated"

# Non-Python files (test fixtures, data) are copied up to these sizes.
MAX_DATA_FILE_BYTES = 1024 * 1024
MAX_DATA_TOTAL_BYTES = 100 * 1024 * 1024

# Project-level files that configure pytest, e.g. "pythonpath" or markers.
PYTEST_CONFIG_FILES = ["pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini"]

# Hidden files that decide how Jest and Vitest read the code. Others, such
# as .env, are never copied.
SCRIPT_CONFIG_FILES = {".babelrc", ".babelrc.js", ".babelrc.json", ".babelrc.cjs", ".swcrc", ".browserslistrc"}

NODE_SCRIPT_DIR = "/refinery"
NODE_SCRIPT_NAME = "run-tests.sh"

def new_report_tag():
    return f"@@refinery-{secrets.token_hex(8)}@@"

def write_report_plugin(mount_dir):
    """Writes the report plugin next to the copy, inside the same private folder."""

    plugin_dir = Path(mount_dir).parent / "refinery-plugin"
    plugin_dir.mkdir(exist_ok=True)
    (plugin_dir / f"{REPORT_PLUGIN_NAME}.py").write_text(REPORT_PLUGIN_SOURCE, encoding="utf-8")
    make_readable(plugin_dir)

    return plugin_dir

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

def build_docker_command(container_name, mount_dir, sandbox_config, pytest_args, environment=None, plugin_dir=None):
    command = [
        *get_container_options(container_name, sandbox_config),
        "--mount",
        f"type=bind,source={mount_dir},target=/app,readonly"
    ]

    if plugin_dir is not None:
        command += ["--mount", f"type=bind,source={plugin_dir},target={REPORT_PLUGIN_DIR},readonly"]

    for name, value in (environment or {}).items():
        command += ["--env", f"{name}={value}"]

    command += [
        sandbox_config["image"],
        "python", "-B", "-m", "pytest",
        *pytest_args,
        "-p", "no:cacheprovider"
    ]

    if plugin_dir is not None:
        command += ["-p", REPORT_PLUGIN_NAME]

    return command

@dataclass
class TestRun:
    """
    One pytest run in the sandbox. report_complete: the report plugin's
    final line arrived, so failed_tests holds exact test ids (including
    files that could not be collected, also in collect_errors). Without
    it, failed_tests comes from pytest's summary and may be cut short.
    """

    exit_code: int | None
    output: str = ""
    failed_tests: frozenset = frozenset()
    passed_count: int = 0
    ok: bool = False
    report_complete: bool = False
    collect_errors: frozenset = frozenset()
    # Exact ids of the tests that ran and passed (report plugin only).
    passed_tests: frozenset = frozenset()
    # TypeScript only: the compiler's errors; None when it did not run.
    type_errors: list | None = None

    def output_tail(self, max_lines=40):
        return "\n".join(self.output.splitlines()[-max_lines:])

def parse_failed_line(line):
    """The test id of a "FAILED <id> - <reason>" or "ERROR <id>" line, else None."""

    for prefix in FAILED_PREFIXES:
        if line.startswith(prefix):
            rest = line[len(prefix):]
            # The id is at least one character, so the search starts at 1.
            end = rest.find(FAILED_REASON, 1)
            return rest if end < 0 else rest[:end]

    return None

def parse_pytest_output(output):
    """Failed and errored test ids and the number of passed tests."""

    failed_tests = set()

    for line in output.splitlines():
        test_id = parse_failed_line(line.strip())

        if test_id:
            failed_tests.add(test_id)

    return frozenset(failed_tests), parse_passed_count(output)

def parse_passed_count(output):
    """The last "<n> passed" in the output, as in "2 failed, 120 passed in 3.2s"."""

    passed = 0

    for line in output.splitlines():
        words = line.replace(",", " ").split()

        for index in range(1, len(words)):
            count = words[index - 1]

            if words[index] == "passed" and count.isascii() and count.isdigit():
                passed = int(count)

    return passed

def parse_report(output, tag):
    """
    Splits a run's output into (outcomes, collect_errors, complete,
    human_output). Lines that start with the run's tag come from the
    report plugin; everything else is pytest's own output.
    """

    outcomes = {}
    collect_errors = set()
    complete = False
    human = []

    for line in output.splitlines():
        if not tag or not line.startswith(tag):
            human.append(line)
            continue

        try:
            entry = json.loads(line[len(tag):])
        except ValueError:
            continue

        if not isinstance(entry, dict):
            continue

        if isinstance(entry.get("test"), str) and entry.get("outcome") in REPORT_OUTCOMES:
            outcomes[entry["test"]] = entry["outcome"]
        elif isinstance(entry.get("collect_error"), str):
            collect_errors.add(entry["collect_error"])
        elif "done" in entry:
            complete = True

    return outcomes, frozenset(collect_errors), complete, "\n".join(human)

def run_from_output(exit_code, output, tag):
    outcomes, collect_errors, complete, human = parse_report(output, tag)

    if not complete:
        failed_tests, passed_count = parse_pytest_output(human)
        return TestRun(exit_code, human, failed_tests, passed_count)

    failed = {test for test, outcome in outcomes.items() if outcome in ("failed", "error")}
    passed = frozenset(test for test, outcome in outcomes.items() if outcome == "passed")

    return TestRun(
        exit_code,
        human,
        frozenset(failed | collect_errors),
        len(passed),
        report_complete=True,
        collect_errors=collect_errors,
        passed_tests=passed
    )

def is_test_of_file(test_id, path):
    """
    True when test_id ("tests/test_x.py::test_y[a]") belongs to the test
    file path, relative to the project root. Ids are relative to pytest's
    rootdir, which may be a subfolder of the project.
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

def execute_container(command, container_name, test_timeout, sandbox_config, tag="", read_output=run_from_output):
    """
    Runs the test container and returns a TestRun (exit_code None on a
    timeout). Infrastructure errors (e.g. Docker is not running, or the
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

def run_container(command, test_timeout, tag="", read_output=run_from_output):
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

    if result.returncode not in PYTEST_EXIT_CODES:
        raise RuntimeError(
            f"Unexpected sandbox return code: {result.returncode}. "
            "Check that Docker is running and the sandbox image exists (run check_setup).\n"
            f"{(result.stderr or '')[-500:]}"
        )

    # pytest writes errors that stop it before any test runs (e.g. a
    # conftest.py it cannot load) to stderr, so both are kept.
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
    the report plugin's exact test ids (TX-06).
    """

    if run.exit_code is None:
        logger.warning("Sandbox tests %s", run.output.lower())
        return False

    if run.exit_code == PYTEST_PASSED:
        logger.info("Sandbox tests passed successfully.")
        return True

    if run.exit_code == PYTEST_NO_TESTS and no_tests_ok:
        logger.info("Sandbox collected no tests; nothing to break.")
        return True

    if (
        run.exit_code == PYTEST_SOME_FAILED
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

def copy_project(project_root, project_files, overrides, target_dir):
    """
    Copies the project's source files into target_dir, keeping the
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
            if name.endswith(".py") or (name.startswith(".") and name not in SCRIPT_CONFIG_FILES):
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

def get_python_path(project_root, extra_roots=()):
    # Imports work from the project root and, for a src layout, from src/.
    # extra_roots come last, so they never hide a module of the project.
    folders = ["/app/src", "/app"] if (Path(project_root) / "src").is_dir() else ["/app"]
    folders += [f"/app/{root}" for root in extra_roots if ":" not in root]

    return ":".join(folders)

def run_pytest(
    temp_dir, project_root, pytest_args, test_timeout, sandbox_config, no_tests_ok,
    known_failures=frozenset(), extra_roots=()
):
    container_name = f"python-project-test-{uuid.uuid4().hex}"
    plugin_dir = write_report_plugin(temp_dir)
    tag = new_report_tag()

    command = build_docker_command(
        container_name,
        temp_dir,
        sandbox_config,
        pytest_args,
        environment={
            "PYTHONPATH": f"{REPORT_PLUGIN_DIR}:{get_python_path(project_root, extra_roots)}",
            REPORT_TAG_VARIABLE: tag
        },
        plugin_dir=plugin_dir
    )

    run = execute_container(command, container_name, test_timeout, sandbox_config, tag)
    run.ok = judge_run(run, no_tests_ok, known_failures)

    return run

# "tests/test_x.py::test_y" (pytest -q --collect-only) or "tests/test_x.py: 3"
# (when the project's addopts already add a -q).
COLLECTED_LINE = re.compile(r"^([^\s:]+\.py)(?:::|: \d+$)")

def collect_test_files(project_root, project_files, test_timeout, sandbox_config):
    """
    The test files that the project's own pytest settings (testpaths,
    python_files) collect, as pytest --collect-only lists them.
    """

    with sandbox_directory() as temp_dir:
        copy_project(project_root, project_files, {}, temp_dir)
        run = run_pytest(temp_dir, project_root, ["--collect-only", "-q"], test_timeout, sandbox_config, no_tests_ok=True)

    return {
        match.group(1)
        for match in map(COLLECTED_LINE.match, run.output.splitlines())
        if match
    }

# ---------------------------------------------------------------------
# JavaScript and TypeScript
# ---------------------------------------------------------------------

def build_node_command(container_name, mount_dir, script_dir, sandbox_config):
    # /app is a copy in the container's memory: Vitest and Jest write next
    # to the files they read. The project's own copy stays read-only.
    return [
        *get_container_options(container_name, sandbox_config),
        "--tmpfs", f"/app:rw,noexec,nosuid,size={sandbox_config['tmpfs_size']},uid=10001,gid=10001",
        "--mount", f"type=bind,source={mount_dir},target=/src,readonly",
        "--mount", f"type=bind,source={script_dir},target={NODE_SCRIPT_DIR},readonly",
        "--env", "HOME=/tmp",
        "--env", "CI=1",
        "--env", "NO_COLOR=1",
        sandbox_config["image"],
        "sh", f"{NODE_SCRIPT_DIR}/{NODE_SCRIPT_NAME}"
    ]

def run_from_node_output(_, output, tag):
    result = parse_node_output(output, tag)
    outcomes = result.outcomes or {}
    failed = {test for test, outcome in outcomes.items() if outcome == "failed"}
    passed = frozenset(test for test, outcome in outcomes.items() if outcome == "passed")

    if result.collect_errors or result.outcomes is None or (result.exit_code != 0 and not failed):
        # A file that does not load, no report, or an error outside of any
        # test: like pytest's collection errors, never a known failure.
        exit_code = PYTEST_COLLECTION_ERROR
    else:
        exit_code = PYTEST_SOME_FAILED if failed else PYTEST_PASSED

    return TestRun(
        exit_code,
        result.output,
        frozenset(failed | result.collect_errors),
        len(passed),
        report_complete=result.outcomes is not None,
        collect_errors=result.collect_errors,
        passed_tests=passed,
        type_errors=result.type_errors
    )

def run_node_tests(project_root, project_files, overrides, test_timeout, sandbox_config, known_failures):
    """
    Runs the project's Jest or Vitest suite and, for TypeScript, the
    compiler's type check. A change may add no failing test, lose no
    passing one and add no type error.
    """

    if not project_files.test_files:
        logger.info("The project has no tests to run.")
        return True, None

    container_name = f"node-project-test-{uuid.uuid4().hex}"
    tag = new_report_tag()

    with sandbox_directory() as temp_dir:
        copy_project(project_root, project_files, overrides, temp_dir)

        script_dir = Path(temp_dir).parent / "refinery-script"
        script_dir.mkdir()
        (script_dir / NODE_SCRIPT_NAME).write_text(
            create_run_script(sandbox_config["test_command"], sandbox_config["type_configs"], tag),
            encoding="utf-8",
            newline="\n"
        )
        make_readable(script_dir)

        run = execute_container(
            build_node_command(container_name, temp_dir, script_dir, sandbox_config),
            container_name,
            test_timeout,
            sandbox_config,
            tag,
            run_from_node_output
        )

    run.ok = judge_run(run, no_tests_ok=True, known_failures=known_failures)
    reject_lost_tests(run, sandbox_config)

    if run.ok:
        new_errors = find_new_type_errors(sandbox_config.get("known_type_errors"), run.type_errors)

        if new_errors:
            logger.warning("%s new type error(s): %s", len(new_errors), new_errors[:20])
            run.ok = False
            run.output = "New TypeScript errors:\n" + "\n".join(new_errors[:20])

    return run.ok, run

def with_known_failures(config, known_failures, passed_tests=None, type_errors=None):
    """
    Remembers the outcome of the tests on the code before any change for
    the rest of the run: known_failures may still fail, and every test in
    passed_tests (baseline_passed) must pass again in every later run of
    the project's suite. type_errors: the TypeScript errors the code
    already had; None when there is no type check.
    """

    sandbox = {**config["sandbox"], "known_failures": sorted(known_failures)}

    if passed_tests is not None:
        sandbox["baseline_passed"] = sorted(passed_tests)

    if type_errors is not None:
        sandbox["known_type_errors"] = type_errors

    return {**config, "sandbox": sandbox}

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

def run_project_baseline(project_root, project_files, overrides, test_timeout, sandbox_config, allow_known_failures):
    """
    Runs the tests on the current code. Returns a dict: ok,
    known_failures, type_errors (TypeScript only, see
    with_known_failures), passed_tests (exact ids of the project's tests that
    ran and passed: the evidence that a file's tests really run, see
    improvement.get_test_origin), failed_tests and output (the end of
    pytest's output).

    Some tests fail in any sandbox, for example tests that read the
    installed package's metadata. With allow_known_failures, failing
    tests of the project's own suite are accepted as known failures when
    other tests pass: a change may then not add any new failure. Errors
    that stop the run (e.g. collection errors), a suite where no test
    passes, and failing generated tests are never accepted.
    """

    ok, suite_run, generated_run = check_project_tests(
        project_root,
        project_files,
        overrides,
        test_timeout,
        sandbox_config,
        frozenset()
    )

    def passed(run):
        return sorted(run.passed_tests) if run is not None else []

    if ok:
        return {
            "ok": True,
            "known_failures": [],
            "passed_tests": passed(suite_run),
            "type_errors": suite_run.type_errors if suite_run is not None else None,
            "failed_tests": [],
            "output": ""
        }

    failed_run = generated_run or suite_run

    if (
        allow_known_failures
        and generated_run is None
        and suite_run is not None
        and suite_run.exit_code == PYTEST_SOME_FAILED
        and suite_run.report_complete
        and not suite_run.collect_errors
        and suite_run.failed_tests
        and suite_run.passed_count > 0
    ):
        known_failures = suite_run.failed_tests

        logger.warning(
            "%s test(s) fail on the current code and are treated as known failures: %s",
            len(known_failures),
            sorted(known_failures)[:20]
        )

        # The generated tests have not run yet, because the suite failed first.
        ok, second_suite_run, generated_run = check_project_tests(
            project_root,
            project_files,
            overrides,
            test_timeout,
            sandbox_config,
            known_failures
        )

        if ok:
            return {
                "ok": True,
                "known_failures": sorted(known_failures),
                "passed_tests": passed(second_suite_run),
                "type_errors": second_suite_run.type_errors,
                "failed_tests": [],
                "output": ""
            }

        failed_run = generated_run or failed_run

    return {
        "ok": False,
        "known_failures": [],
        "passed_tests": [],
        "type_errors": None,
        "failed_tests": sorted(failed_run.failed_tests)[:50] if failed_run else [],
        "output": failed_run.output_tail() if failed_run else ""
    }

def run_project_tests(project_root, project_files, overrides, test_timeout, sandbox_config):
    """
    Runs the project's test suite in the sandbox, then the generated tests
    on their own. overrides: {relative_path: code} replacing or adding files.
    Returns True when both pass.

    The project's suite runs as the project configures it (testpaths,
    addopts), so tests it excludes on purpose stay excluded. Generated
    tests run separately with the project's addopts cleared and must
    collect at least one test, so a project setting can never skip them
    silently. Tests listed as known failures in sandbox_config may fail
    in the project's suite (see run_project_baseline).
    """

    logger.info(
        "Starting project sandbox tests. Overridden files: %s",
        sorted(overrides)
    )

    ok, _ = run_project_tests_with_output(project_root, project_files, overrides, test_timeout, sandbox_config)

    return ok

def run_project_tests_with_output(project_root, project_files, overrides, test_timeout, sandbox_config):
    """Like run_project_tests; returns (ok, the end of the failing run's output or "")."""

    known_failures = frozenset(sandbox_config.get("known_failures", ()))

    ok, suite_run, generated_run = check_project_tests(
        project_root,
        project_files,
        overrides,
        test_timeout,
        sandbox_config,
        known_failures
    )

    failing_run = generated_run or suite_run

    if ok or failing_run is None:
        return ok, ""

    return ok, failing_run.output_tail()

def check_project_tests(project_root, project_files, overrides, test_timeout, sandbox_config, known_failures):
    """Returns (ok, suite_run, generated_run); a run that did not happen is None."""

    if sandbox_config.get("runner") == "node":
        ok, suite_run = run_node_tests(
            project_root, project_files, overrides, test_timeout, sandbox_config, known_failures
        )
        return ok, suite_run, None

    generated_tests = sorted(
        path for path in overrides
        if path.startswith(f"{GENERATED_TESTS_DIR}/")
    )

    if not project_files.test_files and not generated_tests:
        logger.info("The project has no tests to run.")
        return True, None, None

    suite_run = None

    with sandbox_directory() as temp_dir:
        copy_project(project_root, project_files, overrides, temp_dir)

        if project_files.test_files:
            # -rfE lists every failed and errored test in the summary,
            # whatever the project's own -r option says.
            suite_args = ["-q", "-rfE"]

            # The generated tests get their own run below. Only the
            # generated files are left out, never the whole folder: the
            # project may keep its own tests in a folder of that name.
            for path in generated_tests:
                suite_args += ["--ignore", path]

            suite_run = run_pytest(
                temp_dir,
                project_root,
                suite_args,
                test_timeout,
                sandbox_config,
                no_tests_ok=True,
                known_failures=known_failures
            )

            reject_lost_tests(suite_run, sandbox_config)

            if not suite_run.ok:
                return False, suite_run, None

        if generated_tests:
            # Generated tests have no known failures: they must all pass.
            generated_run = run_pytest(
                temp_dir,
                project_root,
                ["-q", "-rfE", "-o", "addopts=", *generated_tests],
                test_timeout,
                sandbox_config,
                no_tests_ok=False,
                extra_roots=project_files.generated_test_roots
            )

            # Exit 0 alone is no evidence: every generated test may have
            # been skipped. Each generated file needs a test that ran and
            # passed, proven by the report plugin (TX-05).
            if generated_run.ok:
                not_run = [
                    path for path in generated_tests
                    if not generated_run.report_complete
                    or not has_passing_test([path], generated_run.passed_tests)
                ]

                if not_run:
                    logger.warning("Generated tests with no test that ran and passed: %s", not_run)
                    generated_run.ok = False
                    generated_run.output = (
                        "A generated test file had no test that ran and passed "
                        f"(skipped, not collected, or no test report): {', '.join(not_run)}\n"
                        + generated_run.output
                    )

            return generated_run.ok, suite_run, generated_run

        return True, suite_run, None
