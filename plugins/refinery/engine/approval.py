"""
Applies a project change set that the user approved after a review.
"""

import logging
import posixpath
from collections import Counter
from progress import report_progress
from languages import find_language, get_language_by_key
from config import get_config
from services.pending_reviews import load_review, delete_review, mark_review_applied
from services.file_manager import (
    read_source_code,
    resolve_project_path,
    find_changed_files,
    calculate_file_hash,
    record_created_files
)
from analysis import run_project_analysis, scan_project, without_file_limit
from project.test_runs import (
    prepare_sandbox,
    run_project_tests,
    run_project_baseline,
    with_known_failures
)
from services.sandbox import has_passing_test
from improvement import (
    check_candidate,
    apply_project_changes,
    compare_issues,
    find_removed_protected_comments,
    number_file_name
)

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

def choose_test_folder(test_paths):
    # Next to the project's own tests, so its test settings collect them.
    folders = Counter(posixpath.dirname(path) for path in sorted(test_paths))

    return folders.most_common(1)[0][0] if folders else "tests"

def save_generated_tests(project_root, generated_tests, config, containers):
    """
    Saves approved generated tests into the project as new files, in the
    folder that holds most of the tests the project's test tool collects.
    They are kept only if it then collects them (a folder outside
    testpaths would leave them unused) and the project's suite passes
    with them; otherwise they are removed again, so they can never break
    a later run. Returns (saved_paths, note); note says why nothing was
    saved.
    """

    writer = get_language_by_key(config["target"]).test_writer

    def collect(project_files):
        return writer.find_collected_tests(
            project_root, project_files, config["project_test_timeout"], config["sandbox"], containers
        )

    project_files, _ = scan_project(project_root, config)
    folder = choose_test_folder(collect(project_files) or project_files.test_files)
    folder_path = resolve_project_path(project_root, folder or ".")
    folder_existed = folder_path.is_dir()
    saved = []

    try:
        folder_path.mkdir(parents=True, exist_ok=True)

        for test in generated_tests:
            file_name = posixpath.basename(test["path"])
            relative_path = posixpath.join(folder, file_name)
            counter = 1

            while resolve_project_path(project_root, relative_path).exists():
                relative_path = posixpath.join(folder, number_file_name(file_name, counter))
                counter += 1

            # "x" never overwrites a file of the user's.
            with open(resolve_project_path(project_root, relative_path), "x", encoding="utf-8", newline="") as file:
                file.write(test["code"])

            saved.append(relative_path)

        report_progress("Running the project's tests with the saved generated tests.")
        project_files, _ = scan_project(project_root, config)

        if not set(saved) <= collect(project_files):
            note = (
                "The project's test settings (for example pytest's testpaths) do not collect tests in "
                f"{folder or 'the project root'}, so the generated tests were not saved."
            )
        elif run_project_tests(
            project_root, project_files, {}, config["project_test_timeout"], config["sandbox"], containers
        ):
            logger.info("Generated tests saved: %s", saved)
            return saved, None
        else:
            note = "The generated tests failed with the project's own test settings, so they were not saved."
    except (OSError, ValueError, RuntimeError, TimeoutError) as error:
        # Also Docker or the sandbox failing (RuntimeError): saving tests
        # is optional and never fails the applied change (TX-04).
        note = f"The generated tests could not be saved: {error}"

    for relative_path in saved:
        resolve_project_path(project_root, relative_path).unlink(missing_ok=True)

    if not folder_existed and folder_path.is_dir() and not any(folder_path.iterdir()):
        folder_path.rmdir()

    logger.warning(note)

    return [], note

def apply_approved_changes(project_root, review_id, services):
    """
    Applies a change set saved by improve_project under review_id, after
    the user approved it. services: see core.services.Services.
    """

    logger.info("Starting approved project change application.")

    proposal = load_review(review_id, "project", project_root)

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

    result = apply_change_set(
        proposal["changes"],
        proposal["generated_tests"],
        proposal["project_key"],
        project_root,
        services,
        on_applied=lambda applied: mark_review_applied(review_id, applied)
    )

    if result["status"] in FINAL_STATUSES:
        delete_review(review_id)

    return result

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

    problem = find_test_coverage_problem(changes, generated_tests, graph)

    if problem is not None:
        return rejected_result("invalid_payload", problem)

    manifest = {change["path"]: change["original_hash"] for change in changes}

    changed_files = find_changed_files(project_root, manifest)

    if changed_files:
        return rejected_result(
            "source_changed",
            f"Files changed since the review: {changed_files}"
        )

    test_overrides = {test["path"]: test["code"] for test in generated_tests}

    for test_path, test_code in test_overrides.items():
        if not get_language_by_key(target).test_writer.is_valid_test(test_code):
            return rejected_result("invalid_tests", f"Invalid generated tests: {test_path}")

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
        failed = ", ".join(baseline["failed_tests"][:10]) or "see the test output"

        return rejected_result(
            "baseline_failed",
            f"Tests fail on the current code: {failed}\n{baseline['output']}"
        )

    config = with_known_failures(
        config, baseline["known_failures"], baseline["passed_tests"], baseline.get("type_errors")
    )

    problem = find_test_coverage_problem(changes, generated_tests, graph, baseline["passed_tests"])

    if problem is not None:
        return rejected_result("invalid_payload", problem)

    candidates = {}

    for change in changes:
        path = change["path"]

        source_code = read_source_code(resolve_project_path(project_root, path))

        candidate_code, reason = check_candidate(
            source_code,
            change["proposed_code"],
            path,
            graph
        )

        if reason is not None:
            return rejected_result("invalid_proposal", f"{path}: {reason}")

        # The same header and license protection as when the change was
        # made (BUG-06): a saved proposal is never trusted on its own.
        removed = find_removed_protected_comments(source_code, candidate_code, path)

        if removed:
            return rejected_result(
                "invalid_proposal",
                f"{path}: comments_removed: " + "; ".join(removed[:3])
            )

        candidates[path] = candidate_code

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
        manifest,
        report,
        services.analyzer,
        config
    )

    if status == "source_changed":
        return rejected_result(status, "Files changed while applying the changes.")

    result = {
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

    if status != "completed":
        return result

    # The source files are written: from here on nothing may make the
    # call look failed, and the review must not be applied again (TX-04).
    if on_applied is not None:
        on_applied(result)

    if generated_tests and config.get("save_generated_tests"):
        try:
            saved_tests, saved_tests_note = save_generated_tests(
                project_root, generated_tests, config, services.containers
            )
        except (OSError, ValueError, RuntimeError, TimeoutError) as error:
            # Raised before any test was written (finding the test folder).
            saved_tests, saved_tests_note = [], f"The generated tests could not be saved: {error}"

        # Undoing the change with its backup also removes these tests,
        # unless they were edited since (TX-07).
        try:
            record_created_files(backup_path, {
                path: calculate_file_hash(resolve_project_path(project_root, path))
                for path in saved_tests
            })
        except (OSError, RuntimeError) as error:
            logger.warning("Saved tests not recorded in the backup set: %s", error)

        result = {**result, "saved_tests": saved_tests, "saved_tests_note": saved_tests_note}

    return result
