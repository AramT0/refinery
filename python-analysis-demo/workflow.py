import logging
from scoring import analyze_issues, calculate_score
from reporting import create_report, save_report
from validation import validate_code
from sandbox import run_sandbox_tests
from file_manager import (
    read_source_code,
    write_source_code,
    calculate_code_hash,
    create_backup_file,
    restore_backup,
    match_line_endings
)
from sonar import (
    run_sonar_scan,
    get_task_url,
    wait_for_analysis,
    get_sonar_issues
)

logger = logging.getLogger(__name__)

def run_analysis(
    source_file_path,
    project_key,
    project_root,
    properties,
    config
):

    base_url = properties["sonar.host.url"]

    run_sonar_scan(
        source_file_path,
        project_key,
        project_root,
        base_url
    )

    task_url = get_task_url(project_root)

    wait_for_analysis(
        task_url,
        config["max_wait_time"],
        config["api_timeout"],
        config["polling_interval"]
    )

    issues = get_sonar_issues(
        base_url,
        project_key,
        config["api_timeout"]
    )

    issue_reports, severity_counts = analyze_issues(issues)

    score, total_penalty = calculate_score(
        severity_counts,
        config["severity_weights"]
    )

    final_report = create_report(
        issues,
        score,
        total_penalty,
        severity_counts,
        issue_reports,
        config["threshold"]
    )

    save_report(
        final_report,
        project_key,
        project_root,
        source_file_path,
        config["report_dir"]
    )

    logger.info(
        "Quality score: %s/100 | Threshold: %s | Passed: %s",
        score,
        config["threshold"],
        final_report["passed"]
    )

    return final_report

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