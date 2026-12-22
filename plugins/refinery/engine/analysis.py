"""
SonarQube analysis for a single file and for a whole project.
This module never modifies source files.
"""

import ast
import logging
import sys
from pathlib import Path
from file_manager import read_source_code, SourceEncodingError
from progress import report_progress
from project_scanner import discover_project_files, why_file_is_out_of_scope
from dependency_graph import build_dependency_graph
from scoring import score_file
from report_details import add_file_details, add_project_details, render_report, STATUS_ORDER
from reporting import (
    save_report,
    create_project_report,
    save_project_report,
    get_readable_path
)
from sonar import (
    run_sonar_scan,
    wait_for_analysis,
    get_sonar_issues,
    get_issue_file_path
)
from sonar_details import get_sonar_details

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------
# Single file analysis
# ---------------------------------------------------------------------

def find_parse_error(source_file_path):
    """Why Python cannot read or parse the file, or None when it can."""

    try:
        ast.parse(read_source_code(source_file_path))
    except SourceEncodingError as error:
        return str(error)
    except SyntaxError as error:
        return f"Syntax error at line {error.lineno}: {error.msg}"

    return None

def run_analysis(
    source_file_path,
    project_key,
    project_root,
    properties,
    config
):

    # A file the project scan would leave out is never sent to SonarQube,
    # even when it is asked for by name.
    out_of_scope = why_file_is_out_of_scope(project_root, source_file_path, config.get("exclude", []))

    if out_of_scope:
        raise ValueError(
            f"{source_file_path} is not analyzed because {out_of_scope}. "
            "Remove it from the exclude setting to analyze it."
        )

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

    final_report = {
        **score_file(issues, config["severity_weights"], config["threshold"]),
        "threshold": config["threshold"],
        "parse_error": False
    }

    # As in score_project_files: SonarQube reports no issues for a file it
    # cannot parse, so its score of 100 must not pass.
    parse_error = find_parse_error(source_file_path)

    if parse_error:
        final_report["parse_error"] = True
        final_report["parse_error_reason"] = parse_error
        final_report["passed"] = False

    relative_path = Path(source_file_path).resolve().relative_to(Path(project_root).resolve()).as_posix()
    details = get_sonar_details(
        base_url, project_key, [issue["rule"] for issue in issues], config["api_timeout"]
    )
    final_report = {
        **add_file_details(
            final_report, issues, details, relative_path,
            project_root, base_url, project_key, config["threshold"]
        ),
        "sonar_ratings_problem": (
            "The file could not be read as Python, so there is nothing to rate."
            if final_report.get("parse_error") else details["ratings_problem"]
        ),
        "rules": details["rules"]
    }

    report_path = save_report(
        final_report,
        project_root,
        source_file_path,
        config["report_dir"],
        render_report(relative_path, as_project_report(relative_path, final_report, details), config["severity_weights"])
    )

    logger.info(
        "Quality score: %s/100 | Threshold: %s | Passed: %s",
        final_report["score"],
        config["threshold"],
        final_report["passed"]
    )

    return {
        **final_report,
        "report_path": report_path,
        "readable_report_path": get_readable_path(report_path)
    }

def as_project_report(path, file_report, details):
    """One file's report in the shape render_report reads."""

    return {
        "project_score": file_report["score"],
        "status": file_report["status"],
        "threshold": file_report["threshold"],
        "file_count": 1,
        "total_issues": file_report["total_issues"],
        "severity_counts": file_report["severity_counts"],
        "status_counts": {status: int(status == file_report["status"]) for status in STATUS_ORDER},
        "sonar_ratings": file_report["sonar_ratings"],
        "sonar_ratings_problem": file_report["sonar_ratings_problem"],
        "sonar_quality_gate": details["quality_gate"],
        "effort_minutes": file_report["effort_minutes"],
        "files": {path: file_report},
        "rules": details["rules"]
    }

# ---------------------------------------------------------------------
# Project analysis
# ---------------------------------------------------------------------

def without_file_limit(config):
    """
    A copy of config without the max_project_files limit, for runs whose
    size is bounded by the files they change: improve_code and approved
    change sets.
    """

    # shortcut: such a run still scans and tests the whole project; on
    # a very large repository, narrow it with the exclude setting.
    return {**config, "max_project_files": sys.maxsize}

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
    project_files.generated_test_roots = graph.generated_test_roots()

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

    details = get_sonar_details(
        base_url,
        project_key,
        [issue["rule"] for file_issues in issues_by_file.values() for issue in file_issues],
        config["api_timeout"]
    )
    project_report = add_project_details(
        project_report, issues_by_file, details, project_root, base_url, project_key
    )

    report_path = save_project_report(
        project_report,
        project_root,
        config["report_dir"],
        render_report(Path(project_root).name, project_report, config["severity_weights"])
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
    return {
        **project_report,
        "report_path": report_path,
        "readable_report_path": get_readable_path(report_path)
    }
