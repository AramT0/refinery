"""
The project's tests before and after a change, in any language. How they
run is up to the language's TestRunner (see languages/base.py).
"""

import logging
from languages import get_language_by_key
from services.sandbox import SOME_FAILED

logger = logging.getLogger(__name__)

def prepare_sandbox(project_root, config, containers):
    """
    Makes sure the sandbox image of the run's language (the target in
    config) exists. Returns a copy of config that says how to use it.
    """

    config = get_language_by_key(config["target"]).test_runner.prepare(project_root, config, containers)

    return {**config, "sandbox": {**config["sandbox"], "language": config["target"]}}

def get_runner(sandbox_config):
    return get_language_by_key(sandbox_config["language"]).test_runner

def explain_failure(project_root, output, target):
    """See TestRunner.explain_failure. target: the key of the run's language."""

    return get_language_by_key(target).test_runner.explain_failure(project_root, output)

def with_known_failures(config, known_failures, passed_tests=None, type_errors=None):
    """
    Remembers the outcome of the tests on the code before any change for
    the rest of the run: known_failures may still fail, and every test in
    passed_tests (baseline_passed) must pass again in every later run of
    the project's suite. type_errors: the errors a type check found
    in the code already; None when there is no such check.
    """

    sandbox = {**config["sandbox"], "known_failures": sorted(known_failures)}

    if passed_tests is not None:
        sandbox["baseline_passed"] = sorted(passed_tests)

    if type_errors is not None:
        sandbox["known_type_errors"] = type_errors

    return {**config, "sandbox": sandbox}

def run_project_baseline(
    project_root, project_files, overrides, test_timeout, sandbox_config, allow_known_failures, containers
):
    """
    Runs the tests on the current code. Returns a dict: ok,
    known_failures, type_errors (see
    with_known_failures), passed_tests (exact ids of the project's tests that
    ran and passed: the evidence that a file's tests really run, see
    targets.get_test_origin), failed_tests and output (the end of
    the test output).

    Some tests fail in any sandbox, for example tests that read the
    installed package's metadata. With allow_known_failures, failing
    tests of the project's own suite are accepted as known failures when
    other tests pass: a change may then not add any new failure. Errors
    that stop the run (e.g. collection errors), a suite where no test
    passes, and failing generated tests are never accepted.
    """

    ok, suite_run, generated_run = get_runner(sandbox_config).run(
        project_root,
        project_files,
        overrides,
        test_timeout,
        sandbox_config,
        frozenset(),
        containers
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
        and suite_run.exit_code == SOME_FAILED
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
        ok, second_suite_run, generated_run = get_runner(sandbox_config).run(
            project_root,
            project_files,
            overrides,
            test_timeout,
            sandbox_config,
            known_failures,
            containers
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

def run_project_tests(project_root, project_files, overrides, test_timeout, sandbox_config, containers):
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

    ok, _ = run_project_tests_with_output(
        project_root, project_files, overrides, test_timeout, sandbox_config, containers
    )

    return ok

def run_project_tests_with_output(
    project_root, project_files, overrides, test_timeout, sandbox_config, containers
):
    """Like run_project_tests; returns (ok, the end of the failing run's output or "")."""

    known_failures = frozenset(sandbox_config.get("known_failures", ()))

    ok, suite_run, generated_run = get_runner(sandbox_config).run(
        project_root,
        project_files,
        overrides,
        test_timeout,
        sandbox_config,
        known_failures,
        containers
    )

    failing_run = generated_run or suite_run

    if ok or failing_run is None:
        return ok, ""

    return ok, failing_run.output_tail()
