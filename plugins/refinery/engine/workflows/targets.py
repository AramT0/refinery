"""
Chooses the language and the files an improvement works on.
"""

import os
from core.parallel import run_parallel
from core.progress import report_progress
from core.scan import SOURCE
from services.file_manager import resolve_project_path
from services.sandbox import has_passing_test
from languages import LANGUAGES, find_language, get_language_by_key, join_names
from workflows.generated_tests import generate_project_tests, get_generated_test_path

def choose_target(scan, only, language):
    """
    Returns (target, other_files): the key of the language the run
    changes, and how many source files of other languages it leaves alone.
    """

    if only is not None:
        targets = {find_language(path).key for path in only}

        if len(targets) > 1:
            raise ValueError("Improve files of different languages in separate runs.")

        [target] = targets
        other_files = 0
    else:
        counts = {item.key: len(scan.paths(SOURCE, item.names)) for item in LANGUAGES}
        found = [item for item in LANGUAGES if item.can_improve and counts[item.key]]

        if language is None and not found:
            names = join_names([name for item in LANGUAGES if item.can_improve for name in item.names.values()], "or")
            analyzed = sorted(
                name for item in LANGUAGES for key, name in item.names.items() if scan.paths(SOURCE, {key})
            )
            raise ValueError(
                f"No {names} source files found in project."
                + (f" {join_names(analyzed, 'and')} files can be analyzed, but not improved yet." if analyzed else "")
            )

        target = language or max(found, key=lambda item: item.improve_first).key
        other_files = sum(count for key, count in counts.items() if key != target)

    if not get_language_by_key(target).can_improve:
        names = join_names(get_language_by_key(target).names.values(), "and")
        raise ValueError(f"{names} files can be analyzed, but not improved yet.")

    return target, other_files

DEFAULT_MAX_FILE_SIZE_KB = 512

def is_too_large(file_path, config):
    # Very large files do not fit an LLM answer and are slow to review.
    return os.path.getsize(file_path) > config.get("max_file_size_kb", DEFAULT_MAX_FILE_SIZE_KB) * 1024

def issue_keys(issues):
    # Line numbers shift when a file changes, so an issue is known by
    # its rule and message.
    return {(issue["rule"], issue.get("message")) for issue in issues}

def was_left_unfixed(path, report, attempted_issues):
    """
    True when an accepted change to the file kept issues that Claude had
    already been asked to fix. Asking again costs as much as the first
    time, never helped in tests on real projects, and would only push it
    toward a change in behavior, which the prompt tells it to avoid.
    """

    if path not in attempted_issues:
        return False

    remaining = issue_keys(report["files"][path]["issues"])

    return remaining <= issue_keys(attempted_issues[path])

def select_target_files(
    report, graph, config, project_root=None, only=None, attempted_issues=None,
    unavailable=()
):
    """
    Chooses the failing files to improve in this attempt, lowest score
    first; with only, just those of them. Returns (targets, skipped);
    skipped explains why a failing file is not improved.
    attempted_issues: path -> the issues sent with a change that was
    applied (or answered unchanged) in an earlier attempt of this run.
    unavailable: files whose tests could not be generated in this run;
    they do not count against max_files_per_run (TX-08).
    """

    attempted_issues = attempted_issues or {}

    targets = []
    skipped = {}

    failing_files = sorted(
        (path for path in report["failed_files"] if only is None or path in only),
        key=lambda path: (report["files"][path]["score"], path)
    )

    for path in failing_files:
        if path in graph.parse_errors:
            skipped[path] = "parse_error"
        elif path not in graph.files:
            skipped[path] = "no_module_name"
        elif needs_import_name(path, graph):
            # Known before any Claude call: a generated test could not import it.
            skipped[path] = "no_import_name"
        elif project_root is not None and is_too_large(resolve_project_path(project_root, path), config):
            skipped[path] = "file_too_large"
        elif was_left_unfixed(path, report, attempted_issues):
            skipped[path] = "left_unfixed"
        elif find_language(path).test_writer is None and get_test_origin(
            path, graph, config["sandbox"].get("baseline_passed")
        ) == "generated":
            skipped[path] = "no_tests"
        elif path in unavailable:
            skipped[path] = "test_generation_failed"
        elif len(targets) >= config["max_files_per_run"]:
            skipped[path] = "max_files_per_run"
        else:
            targets.append(path)

    return targets, skipped

def needs_import_name(path, graph):
    """True for a file without tests that no generated test could import."""

    writer = find_language(path).test_writer

    return writer is not None and not graph.tests_for[path] and writer.get_import_name(graph, path) is None

def get_test_origin(path, graph, passed_tests=None):
    """
    "existing": a project test imports the module, and one of those test
    files had a test that ran and passed on the original code.
    "generated": the engine has to generate tests for it. An import
    alone is no evidence: a test file may import the module and test
    nothing, or all its tests may be skipped (TX-05).
    passed_tests: the baseline's passed test ids; None means unknown,
    which never counts as evidence.
    """

    test_files = graph.tests_for[path]

    if test_files and passed_tests and has_passing_test(test_files, passed_tests):
        return "existing"

    return "generated"

def prepare_attempt_targets(project_root, project_files, graph, targets, config, services, details, generated_tests):
    """
    Generates tests for untested targets once per run. Targets whose
    tests cannot be generated are skipped.
    Returns the targets that can be improved.
    """

    ready_targets = []

    for path in targets:
        details["test_origins"][path] = get_test_origin(
            path, graph, config["sandbox"].get("baseline_passed")
        )

    # Test generation is tried once per file and run; a failure
    # is remembered as None so it is not repeated in every attempt.
    new_paths = [
        path for path in targets
        if details["test_origins"][path] == "generated" and path not in generated_tests
    ]

    if new_paths:
        report_progress(f"Generating tests for {len(new_paths)} file(s) without tests: {', '.join(new_paths)}")

        # Chosen one by one before the parallel calls, so no two files
        # of this run share a test file.
        taken = {test[0] for test in generated_tests.values() if test is not None}
        test_paths = {}

        for path in new_paths:
            file_name = find_language(path).test_writer.get_file_name(graph, path)
            test_paths[path] = get_generated_test_path(file_name, project_files, taken)
            taken.add(test_paths[path])

        results = run_parallel(
            lambda path: generate_project_tests(
                project_root, project_files, path, graph, config, services, test_paths[path]
            ),
            new_paths,
            config.get("max_parallel_llm_calls", 1)
        )

        generated_tests.update(zip(new_paths, results))

    for path in targets:
        origin = details["test_origins"][path]

        if origin == "generated" and generated_tests[path] is None:
            details["skipped"][path] = "test_generation_failed"
            continue

        ready_targets.append(path)

    return ready_targets

def choose_attempt_targets(
    project_root, project_files, report, graph, config, services, details,
    generated_tests, only, attempted_issues
):
    """
    The targets of the next attempt. When tests cannot be generated for
    a chosen file, the next failing files take its place (TX-08), until
    the attempt is full or more than max_files_per_run files failed test
    generation, which bounds the extra Claude calls.
    """

    generation_failures = 0

    while True:
        unavailable = {path for path, test in generated_tests.items() if test is None}

        targets, details["skipped"] = select_target_files(
            report, graph, config, project_root, only, attempted_issues, unavailable
        )

        ready = prepare_attempt_targets(
            project_root, project_files, graph, targets, config, services, details, generated_tests
        )

        failed_now = len(targets) - len(ready)
        generation_failures += failed_now

        if failed_now == 0 or generation_failures > config["max_files_per_run"]:
            return ready
