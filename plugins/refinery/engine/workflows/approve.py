"""
Applies a project change set that the user approved after a review.
"""

import logging
from core.config import get_config
from core.progress import report_progress
from services.file_manager import (
    calculate_file_hash,
    find_changed_files,
    read_source_code,
    record_created_files,
    resolve_project_path
)
from services.pending_reviews import delete_review, load_review, mark_review_applied
from services.sandbox import has_passing_test
from languages import find_language, get_language_by_key
from project.test_runs import (
    explain_failure,
    prepare_sandbox,
    run_project_baseline,
    run_project_tests,
    with_known_failures
)
from workflows.analyze import run_project_analysis, scan_project, without_file_limit
from workflows.apply_changes import apply_project_changes
from workflows.fix_checks import check_candidate, find_removed_protected_comments
from workflows.results import compare_issues
from workflows.saved_tests import save_generated_tests

logger = logging.getLogger(__name__)

# Results after which a review cannot be applied again: the files were
# written (or restored), or they changed since the review.
FINAL_STATUSES = {"completed", "rolled_back", "source_changed"}

def review_mismatch():
    logger.warning("Unknown review id or a review of another project.")

    return {
        "status": "review_mismatch",
        "applied": False,
        "reason": "No pending review with this review_id for this project. Run the improvement again and review the new result."
    }

def rejected_result(status, reason):
    logger.warning("Approved changes not applied. Status: %s | %s", status, reason)

    return {
        "status": status,
        "applied": False,
        "reason": reason
    }

def find_test_coverage_problem(changes, generated_tests, graph, passed_tests=None):
    """
    A changed file without project tests is only checked by its generated
    tests, so at least one of them must import that module. With
    passed_tests (the baseline's), project tests count only when one of
    them ran and passed on the original code (TX-05).
    """

    for change in changes:
        path = change["path"]

        if path in graph.parse_errors or path not in graph.files:
            return f"File cannot be checked as a module: {path}"

        test_files = graph.tests_for[path]

        if test_files and (passed_tests is None or has_passing_test(test_files, passed_tests)):
            continue

        writer = find_language(path).test_writer

        if writer is None:
            return f"No project test that passes covers this file any more: {path}."

        import_name = writer.get_import_name(graph, path)

        if import_name is None or not any(writer.is_valid_test(test["code"], import_name) for test in generated_tests):
            return f"No generated test imports {import_name or path} ({path})."

    return None

def choose_changes(proposal, files):
    """
    (changes, generated tests) for the files the user approved; files:
    None for all of them. Tests of a change that was not approved are left out.
    """

    changes, tests = proposal["changes"], proposal["generated_tests"]

    if files is None:
        return changes, tests

    names = {str(file).replace("\\", "/").removeprefix("./") for file in files}
    unknown = sorted(names - {change["path"] for change in changes})

    if unknown or not names:
        raise ValueError(f"This review has no change to: {', '.join(unknown) or 'no file was named'}. Nothing was written.")

    dropped = {change["path"] for change in changes} - names

    return (
        [change for change in changes if change["path"] in names],
        [test for test in tests if test.get("source") not in dropped]
    )

def apply_approved_changes(project_root, review_id, services, files=None):
    """
    Applies a change set saved by improve_project under review_id, after
    the user approved it; with files, only the changes to these. That is
    safe because every check and test runs again on exactly what is
    written. services: see core.services.Services.
    """

    logger.info("Starting approved project change application.")

    proposal = load_review(review_id, project_root)

    if proposal is None:
        return review_mismatch()

    if proposal.get("applied_result") is not None:
        # The changes were written by an earlier call that failed
        # afterwards (TX-04): they are never written twice.
        logger.warning("Review %s was already applied; returning its result.", review_id)
        delete_review(review_id)

        return {
            **proposal["applied_result"],
            "already_applied": True,
            "saved_tests_note": "This review was already applied by an earlier call."
        }

    changes, generated_tests = choose_changes(proposal, files)
    result = apply_change_set(
        changes,
        generated_tests,
        proposal["project_key"],
        project_root,
        services,
        on_applied=lambda applied: mark_review_applied(review_id, applied)
    )

    if result["status"] in FINAL_STATUSES:
        delete_review(review_id)

    return result

def find_outdated_part(project_root, changes, generated_tests, target, graph):
    """Why the change set no longer fits the project, as a rejected result, or None."""

    problem = find_test_coverage_problem(changes, generated_tests, graph)

    if problem is not None:
        return rejected_result("invalid_payload", problem)

    changed_files = find_changed_files(
        project_root, {change["path"]: change["original_hash"] for change in changes}
    )

    if changed_files:
        return rejected_result(
            "source_changed",
            f"Files changed since the review: {changed_files}"
        )

    for test in generated_tests:
        if not get_language_by_key(target).test_writer.is_valid_test(test["code"]):
            return rejected_result("invalid_tests", f"Invalid generated tests: {test['path']}")

    return None

def check_proposals(project_root, changes, graph):
    """Returns ({path: code}, None), or (None, why a proposal may not be applied)."""

    candidates = {}

    for change in changes:
        path = change["path"]
        source_code = read_source_code(resolve_project_path(project_root, path))
        candidate_code, reason = check_candidate(source_code, change["proposed_code"], path, graph)

        if reason is not None:
            return None, f"{path}: {reason}"

        # The same header and license protection as when the change was
        # made (BUG-06): a saved proposal is never trusted on its own.
        removed = find_removed_protected_comments(source_code, candidate_code, path)

        if removed:
            return None, f"{path}: comments_removed: " + "; ".join(removed[:3])

        candidates[path] = candidate_code

    return candidates, None

def create_approval_result(status, report, final_report, candidates, backup_path):
    return {
        "saved_tests": [],
        "saved_tests_note": None,
        "status": status,
        "applied": status == "completed",
        "initial_project_score": report["project_score"],
        "final_project_score": final_report["project_score"],
        "initial_ratings": report.get("sonar_ratings"),
        "final_ratings": final_report.get("sonar_ratings"),
        "issue_changes": compare_issues(report, final_report),
        "passed": final_report["passed"],
        "changed_files": sorted(candidates) if status == "completed" else [],
        "failed_files": final_report["failed_files"],
        "backup_path": backup_path,
        "report_path": final_report["report_path"],
        "readable_report_path": final_report.get("readable_report_path")
    }

def apply_change_set(changes, generated_tests, project_key, project_root, services, on_applied=None):
    """
    Every check is repeated before anything is written, because the
    project may have changed since the review, and all files are applied
    together or not at all. Generated tests are used for validation and
    are saved into the project only with the save_generated_tests setting.
    """

    # The change set came from improve_project, which may have run with
    # improve_code on a project above the file limit.
    # A change set holds files of one target only.
    target = find_language(changes[0]["path"]).key
    config = {**get_config(project_root), "target": target}
    config = without_file_limit(prepare_sandbox(project_root, config, services.containers))

    report_progress("Checking the approved change set again.")
    project_files, graph = scan_project(project_root, config)

    refusal = find_outdated_part(project_root, changes, generated_tests, target, graph)

    if refusal is not None:
        return refusal

    test_overrides = {test["path"]: test["code"] for test in generated_tests}

    baseline = run_project_baseline(
        project_root,
        project_files,
        test_overrides,
        config["project_test_timeout"],
        config["sandbox"],
        config.get("allow_known_test_failures", True),
        services.containers
    )

    if not baseline["ok"]:
        hint = explain_failure(project_root, baseline["output"], target)
        failed = ", ".join(baseline["failed_tests"][:10]) or "see the test output"

        return rejected_result(
            "baseline_failed",
            f"Tests fail on the current code: {failed}\n{baseline['output']}"
            + (f"\n{hint}" if hint else "")
        )

    config = with_known_failures(
        config, baseline["known_failures"], baseline["passed_tests"], baseline.get("type_errors")
    )

    problem = find_test_coverage_problem(changes, generated_tests, graph, baseline["passed_tests"])

    if problem is not None:
        return rejected_result("invalid_payload", problem)

    candidates, problem = check_proposals(project_root, changes, graph)

    if problem is not None:
        return rejected_result("invalid_proposal", problem)

    if not run_project_tests(
        project_root,
        project_files,
        {**test_overrides, **candidates},
        config["project_test_timeout"],
        config["sandbox"],
        services.containers
    ):
        return rejected_result("candidate_failed", "Tests fail with the approved changes.")

    report = run_project_analysis(
        project_root,
        project_key,
        services.analyzer,
        config,
        project_files,
        graph
    )

    status, final_report, backup_path = apply_project_changes(
        project_root,
        project_key,
        candidates,
        {change["path"]: change["original_hash"] for change in changes},
        report,
        services.analyzer,
        config
    )

    if status == "source_changed":
        return rejected_result(status, "Files changed while applying the changes.")

    result = create_approval_result(status, report, final_report, candidates, backup_path)

    if status != "completed":
        return result

    # The source files are written: from here on nothing may make the
    # call look failed, and the review must not be applied again (TX-04).
    if on_applied is not None:
        on_applied(result)

    if generated_tests and config.get("save_generated_tests"):
        saved_tests, note = save_and_record_tests(
            project_root, generated_tests, config, services.containers, backup_path
        )
        result = {**result, "saved_tests": saved_tests, "saved_tests_note": note}

    return result

def save_and_record_tests(project_root, generated_tests, config, containers, backup_path):
    """Returns (saved_paths, note) like save_generated_tests; never raises for a failed save."""

    try:
        saved_tests, note = save_generated_tests(project_root, generated_tests, config, containers)
    except (OSError, ValueError, RuntimeError, TimeoutError) as error:
        # Raised before any test was written (finding the test folder).
        saved_tests, note = [], f"The generated tests could not be saved: {error}"

    # Undoing the change with its backup also removes these tests,
    # unless they were edited since (TX-07).
    try:
        record_created_files(backup_path, {
            path: calculate_file_hash(resolve_project_path(project_root, path))
            for path in saved_tests
        })
    except (OSError, RuntimeError) as error:
        logger.warning("Saved tests not recorded in the backup set: %s", error)

    return saved_tests, note
