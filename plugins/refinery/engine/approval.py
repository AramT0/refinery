"""
Applies improvements that the user approved after a review:
a single file proposal (v1.0) or a project change set (v2.0).
"""

import os
import logging
from progress import report_progress
import tempfile
from pathlib import Path
from sandbox_image import prepare_sandbox
from config import get_config, get_sonar_properties
from validation import validate_test_code
from pending_reviews import load_review, delete_review
from file_manager import (
    read_source_code,
    write_source_code,
    calculate_code_hash,
    resolve_project_path,
    find_changed_files
)
from analysis import run_analysis, run_project_analysis, scan_project
from sandbox import run_project_tests, run_project_baseline, with_known_failures
from improvement import (
    run_baseline_tests,
    validate_candidate,
    apply_and_analyze,
    check_candidate,
    apply_project_changes
)

logger = logging.getLogger(__name__)

# Results after which a review cannot be applied again: the files were
# written (or restored), or they changed since the review.
FINAL_STATUSES = {"completed", "rolled_back", "source_changed"}

def review_mismatch(tool):
    logger.warning("Unknown review id or a review of another project.")

    return {
        "status": "review_mismatch",
        "applied": False,
        "reason": f"No pending review with this review_id for this project. Run {tool} again and review the new result."
    }

def apply_approved_code(project_root, review_id):
    """Applies a single file proposal saved by improve_code under review_id."""

    logger.info("Starting approved code application.")

    proposal = load_review(review_id, "file", project_root)

    if proposal is None:
        return review_mismatch("improve_code")

    result = apply_file_proposal(
        proposal["proposed_code"],
        proposal["generated_tests"],
        proposal["original_code_hash"],
        proposal["source_file_path"],
        proposal["project_key"],
        project_root
    )

    if result["status"] in FINAL_STATUSES:
        delete_review(review_id)

    return result

def apply_file_proposal(
    proposed_code,
    generated_tests,
    original_code_hash,
    source_file_path,
    project_key,
    project_root
):
    config = prepare_sandbox(project_root, get_config(project_root))
    properties = get_sonar_properties()

    source_code = read_source_code(source_file_path)

    if calculate_code_hash(source_code) != original_code_hash:
        logger.warning("Source code has changed since review.")

        return {
            "status": "source_changed",
            "applied": False
        }

    module_name = Path(source_file_path).stem

    if not validate_test_code(generated_tests, module_name):
        return {
            "status": "invalid_tests",
            "applied": False
        }

    with tempfile.TemporaryDirectory() as temp_dir:

        test_file_path = os.path.join(
            temp_dir,
            "test_approved.py"
        )

        write_source_code(test_file_path, generated_tests)

        if not run_baseline_tests(
            source_code,
            source_file_path,
            test_file_path,
            config,
            project_root
        ):
            return {
                "status": "baseline_failed",
                "applied": False
            }

        validation_status = validate_candidate(
            proposed_code,
            source_file_path,
            test_file_path,
            config,
            project_root
        )

        if validation_status != "validated":
            return {
                "status": validation_status,
                "applied": False
            }

        report = run_analysis(
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

        initial_score = report["score"]

        status, final_report = apply_and_analyze(
            proposed_code,
            original_code_hash,
            report,
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

        if status == "source_changed":
            return {
                "status": status,
                "applied": False
            }

        return {
            "status": status,
            "applied": status == "completed",
            "initial_score": initial_score,
            "final_score": final_report["score"],
            "passed": final_report["passed"],
            "report": final_report
        }

# ---------------------------------------------------------------------
# Project change sets (v2.0)
# ---------------------------------------------------------------------

def rejected_result(status, reason):
    logger.warning("Approved changes not applied. Status: %s | %s", status, reason)

    return {
        "status": status,
        "applied": False,
        "reason": reason
    }

def find_test_coverage_problem(changes, generated_tests, graph):
    """
    A changed file without project tests is only checked by its generated
    tests, so at least one of them must import that module.
    """

    for change in changes:
        path = change["path"]
        module_name = graph.module_for_path(path)

        if path in graph.parse_errors or module_name is None:
            return f"File cannot be checked as a module: {path}"

        if graph.tests_for[module_name]:
            continue

        if not any(validate_test_code(test["code"], module_name) for test in generated_tests):
            return f"No generated test imports {module_name} ({path})."

    return None

def apply_approved_changes(project_root, review_id):
    """
    Applies a change set saved by improve_project under review_id, after
    the user approved it.
    """

    logger.info("Starting approved project change application.")

    proposal = load_review(review_id, "project", project_root)

    if proposal is None:
        return review_mismatch("improve_project")

    result = apply_change_set(
        proposal["changes"],
        proposal["generated_tests"],
        proposal["project_key"],
        project_root
    )

    if result["status"] in FINAL_STATUSES:
        delete_review(review_id)

    return result

def apply_change_set(changes, generated_tests, project_key, project_root):
    """
    Every check is repeated before anything is written, because the
    project may have changed since the review, and all files are applied
    together or not at all. Generated tests are only used for validation;
    they are not saved into the project.
    """

    config = prepare_sandbox(project_root, get_config(project_root))
    properties = get_sonar_properties()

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
        if not validate_test_code(test_code):
            return rejected_result("invalid_tests", f"Invalid generated tests: {test_path}")

    baseline = run_project_baseline(
        project_root,
        project_files,
        test_overrides,
        config["project_test_timeout"],
        config["sandbox"],
        config.get("allow_known_test_failures", True)
    )

    if not baseline["ok"]:
        failed = ", ".join(baseline["failed_tests"][:10]) or "see the test output"

        return rejected_result(
            "baseline_failed",
            f"Tests fail on the current code: {failed}\n{baseline['output']}"
        )

    config = with_known_failures(config, baseline["known_failures"])

    candidates = {}

    for change in changes:
        path = change["path"]

        candidate_code, reason = check_candidate(
            read_source_code(resolve_project_path(project_root, path)),
            change["proposed_code"],
            path,
            graph
        )

        if reason is not None:
            return rejected_result("invalid_proposal", f"{path}: {reason}")

        candidates[path] = candidate_code

    if not run_project_tests(
        project_root,
        project_files,
        {**test_overrides, **candidates},
        config["project_test_timeout"],
        config["sandbox"]
    ):
        return rejected_result("candidate_failed", "Tests fail with the approved changes.")

    report = run_project_analysis(
        project_root,
        project_key,
        properties,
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
        properties,
        config
    )

    if status == "source_changed":
        return rejected_result(status, "Files changed while applying the changes.")

    return {
        "status": status,
        "applied": status == "completed",
        "initial_project_score": report["project_score"],
        "final_project_score": final_report["project_score"],
        "passed": final_report["passed"],
        "changed_files": sorted(candidates) if status == "completed" else [],
        "failed_files": final_report["failed_files"],
        "backup_path": backup_path,
        "report_path": final_report["report_path"]
    }
