"""
SonarQube analysis for a single file (v1.0) and for a whole project (v2.0).
This module never modifies source files.
"""

import logging
from progress import report_progress
from project_scanner import discover_project_files
from dependency_graph import build_dependency_graph
from scoring import analyze_issues, calculate_score, score_file
from reporting import (
    create_report,
    save_report,
    create_project_report,
    save_project_report
)
from sonar import (
    run_sonar_scan,
    wait_for_analysis,
    get_sonar_issues,
    get_issue_file_path
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------
# Single file analysis
# ---------------------------------------------------------------------

def run_analysis(
    source_file_path,
    project_key,
    project_root,
    properties,
    config
):

    base_url = properties["sonar.host.url"]

    task_url = run_sonar_scan(
        source_file_path,
        project_key,
        project_root,
        base_url
    )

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

# ---------------------------------------------------------------------
# Project analysis
# ---------------------------------------------------------------------

def scan_project(project_root, config):
    """
    Discovers the project files and builds the dependency graph.
    Returns (project_files, graph).
    """

    project_files = discover_project_files(
        project_root,
        config["max_project_files"],
        config.get("exclude", [])
    )

    if not project_files.source_files:
        raise ValueError(
            f"No Python source files found in project: {project_root}"
        )

    graph = build_dependency_graph(project_root, project_files)

    return project_files, graph

def group_issues_by_file(issues, project_key, source_files):
    """
    Returns (issues_by_file, unscored_issue_count).
    Every source file gets an entry, also files without issues.
    Issues on test files (or any file outside source_files) are counted
    as unscored issues.
    """

    issues_by_file = {path: [] for path in source_files}
    unscored_issue_count = 0

    for issue in issues:
        file_path = get_issue_file_path(issue, project_key)

        if file_path in issues_by_file:
            issues_by_file[file_path].append(issue)
        else:
            unscored_issue_count += 1

    return issues_by_file, unscored_issue_count

def score_project_files(issues_by_file, graph, config):
    file_reports = {}

    for path, file_issues in issues_by_file.items():
        file_report = score_file(
            file_issues,
            config["severity_weights"],
            config["threshold"]
        )

        # SonarQube cannot analyze a file with syntax errors and reports
        # no issues for it, so a score of 100 would be misleading.
        if path in graph.parse_errors:
            file_report["passed"] = False

        file_reports[path] = file_report

    return file_reports

def run_project_analysis(
    project_root,
    project_key,
    properties,
    config,
    project_files=None,
    graph=None
):
    """
    Analyzes every source file of the project in a single SonarScanner run.
    project_files and graph can be passed in to avoid scanning the project
    again, e.g. after applying changes.
    """

    if project_files is None or graph is None:
        project_files, graph = scan_project(project_root, config)

    base_url = properties["sonar.host.url"]

    report_progress(f"Running the SonarQube scanner on {len(project_files.source_files)} source file(s).")
    task_url = run_sonar_scan(
        project_files.source_files,
        project_key,
        project_root,
        base_url,
        tests=project_files.test_files
    )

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

    issues_by_file, unscored_issue_count = group_issues_by_file(
        issues,
        project_key,
        project_files.source_files
    )

    file_reports = score_project_files(issues_by_file, graph, config)

    project_report = create_project_report(
        file_reports,
        graph,
        config["threshold"],
        unscored_issue_count
    )

    report_path = save_project_report(
        project_report,
        project_key,
        config["report_dir"]
    )

    logger.info(
        "Project score: %s/100 | Threshold: %s | Passed: %s | Files: %s | Failed files: %s",
        project_report["project_score"],
        config["threshold"],
        project_report["passed"],
        project_report["file_count"],
        len(project_report["failed_files"])
    )

    # The path is added after saving, so identical analyses keep
    # producing identical report files.
    return {**project_report, "report_path": report_path}
