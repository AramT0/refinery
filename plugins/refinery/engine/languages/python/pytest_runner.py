"""Runs a Python project's pytest suite in the sandbox, and the generated tests after it."""

import json
import logging
import re
import uuid
from pathlib import Path
from languages.base import TestRunner
from languages.python.packages import explain_missing_modules, prepare_python_sandbox
from services.sandbox import (
    GENERATED_TESTS_DIR,
    TestRun,
    copy_project,
    get_container_options,
    has_passing_test,
    judge_run,
    make_readable,
    new_report_tag,
    reject_lost_tests,
    sandbox_directory
)

logger = logging.getLogger(__name__)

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

def write_report_plugin(mount_dir):
    """Writes the report plugin next to the copy, inside the same private folder."""

    plugin_dir = Path(mount_dir).parent / "refinery-plugin"
    plugin_dir.mkdir(exist_ok=True)
    (plugin_dir / f"{REPORT_PLUGIN_NAME}.py").write_text(REPORT_PLUGIN_SOURCE, encoding="utf-8")
    make_readable(plugin_dir)

    return plugin_dir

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

def get_python_path(project_root, extra_roots=()):
    # Imports work from the project root and, for a src layout, from src/.
    # extra_roots come last, so they never hide a module of the project.
    folders = ["/app/src", "/app"] if (Path(project_root) / "src").is_dir() else ["/app"]
    folders += [f"/app/{root}" for root in extra_roots if ":" not in root]

    return ":".join(folders)

def run_pytest(
    temp_dir, project_root, pytest_args, test_timeout, sandbox_config, containers, no_tests_ok,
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

    run = containers.run(command, container_name, test_timeout, sandbox_config, tag, run_from_output)
    run.ok = judge_run(run, no_tests_ok, known_failures)

    return run

# "tests/test_x.py::test_y" (pytest -q --collect-only) or "tests/test_x.py: 3"
# (when the project's addopts already add a -q).
COLLECTED_LINE = re.compile(r"^([^\s:]+\.py)(?:::|(?:: \d+$))")

def collect_test_files(project_root, project_files, test_timeout, sandbox_config, containers):
    """
    The test files that the project's own pytest settings (testpaths,
    python_files) collect, as pytest --collect-only lists them.
    """

    with sandbox_directory() as temp_dir:
        copy_project(project_root, project_files, {}, temp_dir)
        run = run_pytest(
            temp_dir, project_root, ["--collect-only", "-q"], test_timeout, sandbox_config, containers, no_tests_ok=True
        )

    return {
        match.group(1)
        for match in map(COLLECTED_LINE.match, run.output.splitlines())
        if match
    }

class PytestRunner(TestRunner):
    def prepare(self, project_root, config, containers):
        return prepare_python_sandbox(project_root, config, containers)

    def explain_failure(self, project_root, output):
        return explain_missing_modules(project_root, output)

    def run(
        self, project_root, project_files, overrides, test_timeout, sandbox_config, known_failures, containers
    ):
        """
        The project's suite runs as the project configures it (testpaths,
        addopts), so tests it excludes on purpose stay excluded. Generated
        tests run separately with the project's addopts cleared and must
        collect at least one test, so a project setting can never skip
        them silently.
        """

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
                    containers,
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
                    containers,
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
