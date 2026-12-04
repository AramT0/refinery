"""
Code improvement for a single file: test preparation, LLM correction
attempts, candidate validation and safe application with rollback.
"""

import logging
import os
import subprocess
import tempfile
from pathlib import Path
from config import get_sonar_properties, get_config
from llm import create_fix_prompt, call_llm, generate_tests
from validation import validate_code, validate_test_code
from sandbox import run_sandbox_tests
from analysis import run_analysis
from file_manager import (
    read_source_code,
    write_source_code,
    calculate_code_hash,
    create_backup_file,
    restore_backup,
    match_line_endings
)

logger = logging.getLogger(__name__)

# A failed or timed-out LLM request counts as a failed attempt
# instead of stopping the whole workflow.
LLM_ERRORS = (
    subprocess.CalledProcessError,
    subprocess.TimeoutExpired
)

# ---------------------------------------------------------------------
# Validation and application steps
# ---------------------------------------------------------------------

def run_baseline_tests(source_code, source_file_path, test_file_path, config):
    return run_sandbox_tests(source_code, source_file_path, test_file_path, config["test_timeout"], config["sandbox"])

def validate_candidate(proposed_code, source_file_path, test_file_path, config):
    if not validate_code(proposed_code):
        return "invalid_code"

    candidate_passed = run_sandbox_tests(
        proposed_code,
        source_file_path,
        test_file_path,
        config["test_timeout"],
        config["sandbox"]
    )

    if not candidate_passed:
        return "candidate_failed"

    return "validated"

def apply_and_analyze(
    proposed_code,
    original_code_hash,
    report,
    source_file_path,
    project_key,
    project_root,
    properties,
    config
):

    current_code = read_source_code(source_file_path)

    if calculate_code_hash(current_code) != original_code_hash:
        logger.warning("Source code has changed.")

        return "source_changed", report

    backup_path = create_backup_file(
        source_file_path,
        project_root,
        report["score"]
    )

    try:
        write_source_code(
            source_file_path,
            match_line_endings(proposed_code, current_code)
        )

        new_report = run_analysis(
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

    except Exception:
        logger.error(
            "Failed to apply or analyze changes. Rolling back."
        )

        restore_backup(backup_path, source_file_path)
        raise

    if new_report["score"] < report["score"]:
        logger.warning(
            "Quality score decreased from %s to %s. Rolling back.",
            report["score"],
            new_report["score"]
        )

        restore_backup(backup_path, source_file_path)

        restored_report = run_analysis(
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

        return "rolled_back", restored_report

    logger.info("Changes applied successfully.")

    return "completed", new_report

# ---------------------------------------------------------------------
# Improvement workflow
# ---------------------------------------------------------------------

def prepare_test_file(
    source_code,
    source_file_path,
    test_file_path,
    config,
    temp_dir
):
    if test_file_path is not None:
        if not os.path.isfile(test_file_path):
            raise FileNotFoundError(
                f"Test file not found: {test_file_path}"
            )

        logger.info("Using existing test file.")
        return test_file_path

    max_attempts = config["test_generation_max_attempts"]

    for attempt in range(1, max_attempts + 1):
        logger.info(
            "Test generation attempt %s/%s.",
            attempt,
            max_attempts
        )

        try:
            test_code = generate_tests(
                source_code,
                source_file_path,
                config["llm_timeout"]
            )
        except LLM_ERRORS:
            logger.warning("Test generation request failed.")
            continue

        logger.debug("Generated test code: %r", test_code)

        module_name = Path(source_file_path).stem

        if not validate_test_code(test_code, module_name):
            continue

        test_file_path = os.path.join(
            temp_dir,
            "test_generated.py"
        )

        write_source_code(test_file_path, test_code)

        logger.info("Generated test file prepared successfully.")
        return test_file_path

    logger.warning("Test generation attempts exhausted.")
    return None

def create_workflow_result(
    status,
    initial_score,
    report,
    attempt,
    max_attempts,
    test_origin,
    rollbacks=0
):
    return {
        "status": status,
        "initial_score": initial_score,
        "final_score": report["score"] if report is not None else None,
        "passed": report["passed"] if report is not None else False,
        "attempts": attempt,
        "max_attempts": max_attempts,
        "test_origin": test_origin,
        "rollbacks": rollbacks,
        "report": report
    }

def run_improvement(
    source_file_path,
    project_key,
    project_root,
    properties,
    config,
    test_file_path,
    test_origin
):
    max_attempts = config["max_attempts"]
    attempt = 0
    rollbacks = 0

    source_code = read_source_code(source_file_path)

    baseline_passed = run_baseline_tests(
        source_code,
        source_file_path,
        test_file_path,
        config
    )

    if not baseline_passed:
        logger.warning(
            "Workflow stopped because baseline tests failed."
        )

        return create_workflow_result(
            "baseline_failed",
            None,
            None,
            attempt,
            max_attempts,
            test_origin
        )

    report = run_analysis(
        source_file_path,
        project_key,
        project_root,
        properties,
        config
    )

    initial_score = report["score"]

    while not report["passed"] and attempt < max_attempts:
        attempt += 1

        logger.info(
            "Starting correction attempt %s/%s.",
            attempt,
            max_attempts
        )

        source_code = read_source_code(source_file_path)
        original_code_hash = calculate_code_hash(source_code)

        prompt = create_fix_prompt(source_code, report)

        try:
            corrected_code = call_llm(
                prompt,
                config["llm_timeout"]
            )
        except LLM_ERRORS:
            logger.warning("Correction request failed.")
            continue

        validation_status = validate_candidate(
            corrected_code,
            source_file_path,
            test_file_path,
            config
        )

        if validation_status != "validated":
            continue

        if test_origin == "generated":
            logger.info(
                "Generated tests passed. User review required."
            )

            result = create_workflow_result(
                "review_required",
                initial_score,
                report,
                attempt,
                max_attempts,
                test_origin
            )

            result["proposed_code"] = corrected_code
            result["generated_tests"] = read_source_code(
                test_file_path
            )
            result["original_code_hash"] = original_code_hash

            result["source_file_path"] = source_file_path
            result["project_key"] = project_key
            result["project_root"] = project_root

            return result

        application_status, report = apply_and_analyze(
            corrected_code,
            original_code_hash,
            report,
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

        if application_status == "source_changed":
            return create_workflow_result(
                "source_changed",
                initial_score,
                None,
                attempt,
                max_attempts,
                test_origin,
                rollbacks
            )

        if application_status == "rolled_back":
            rollbacks += 1

    if report["passed"]:
        if attempt == 0:
            status = "already_passed"
        else:
            status = "completed"
    else:
        status = "max_attempts_reached"

    logger.info(
        "Workflow finished. Final score: %s/100 | Passed: %s | Attempts: %s/%s",
        report["score"],
        report["passed"],
        attempt,
        max_attempts
    )

    return create_workflow_result(
        status,
        initial_score,
        report,
        attempt,
        max_attempts,
        test_origin,
        rollbacks
    )

def improve_file(
    source_file_path: str,
    project_key: str,
    project_root: str,
    test_file_path: str | None = None
):
    logger.info("Starting code improvement workflow.")

    properties = get_sonar_properties()
    config = get_config()

    source_code = read_source_code(source_file_path)

    test_origin = (
        "generated"
        if test_file_path is None
        else "existing"
    )

    with tempfile.TemporaryDirectory() as temp_dir:

        test_file_path = prepare_test_file(
            source_code,
            source_file_path,
            test_file_path,
            config,
            temp_dir
        )

        if test_file_path is None:
            return create_workflow_result(
                "test_generation_failed",
                None,
                None,
                0,
                config["max_attempts"],
                "generated"
            )

        return run_improvement(
            source_file_path,
            project_key,
            project_root,
            properties,
            config,
            test_file_path,
            test_origin
        )


