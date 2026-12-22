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
from core.scan import ScriptFiles
from dependency_graph import build_dependency_graph
from languages import SCRIPTS, is_script
from project.scanner import (
    scan_files,
    select_package_scripts,
    select_python_files,
    select_scripts,
    why_file_is_out_of_scope
)
from script_graph import build_script_graph
from scoring import score_file
from report_details import (
    add_file_details,
    add_language_details,
    add_project_details,
    render_report,
    STATUS_ORDER
)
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

# SonarQube indexes every file it is given, but counts the lines of code
# only in files it really analyzed.
NOT_ANALYZED = (
    "SonarQube did not analyze it: the file has a syntax error, looks like bundled code, "
    "is too large, or the server has no analyzer for the language."
)
UNCONFIRMED = "SonarQube did not confirm which JavaScript and TypeScript files it analyzed."

def find_unanalyzed_scripts(project_root, paths, details):
    """
    Returns (unanalyzed, problem). unanalyzed: path → why, for JavaScript
    and TypeScript files. The engine cannot parse these languages itself,
    so without SonarQube's measures nothing is known (problem says why).
    """

    if not paths:
        return {}, None

    if not details["files"]:
        return {}, " ".join(part for part in (UNCONFIRMED, details["ratings_problem"]) if part)

    unanalyzed = {}

    for path in paths:
        measures = (details["files"].get(path) or {}).get("measures") or {}

        # An empty file has nothing to analyze.
        if measures.get("lines_of_code") is None and (Path(project_root) / path).read_bytes().strip():
            unanalyzed[path] = NOT_ANALYZED

    return unanalyzed, None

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
        raise ValueError(f"{source_file_path} is not analyzed because {out_of_scope}.")

    relative_path = Path(source_file_path).resolve().relative_to(Path(project_root).resolve()).as_posix()
    script = is_script(relative_path)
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

    details = get_sonar_details(
        base_url, project_key, [issue["rule"] for issue in issues], config["api_timeout"]
    )
    final_report = {
        **score_file(issues, config["severity_weights"], config["threshold"]),
        "threshold": config["threshold"],
        "parse_error": False
    }

    # As in score_project_files: SonarQube reports no issues for a file it
    # cannot parse, so its score of 100 must not pass.
    if script:
        unanalyzed, coverage_problem = find_unanalyzed_scripts(project_root, [relative_path], details)
        parse_error = unanalyzed.get(relative_path)
        final_report["coverage_problem"] = coverage_problem
    else:
        parse_error = find_parse_error(source_file_path)

    if parse_error:
        final_report["parse_error"] = True
        final_report["parse_error_reason"] = parse_error
        final_report["passed"] = False

    final_report = {
        **add_file_details(
            final_report, issues, details, relative_path,
            project_root, base_url, project_key, config["threshold"]
        ),
        "sonar_ratings_problem": (
            "The file could not be analyzed, so there is nothing to rate."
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
        "coverage_problem": file_report.get("coverage_problem"),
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

def scan_project(project_root, config, scan=None, python_required=True):
    """
    Picks the files of the run and builds their dependency graph. Returns
    (project_files, graph): the Python files, or in an improvement run on
    JavaScript and TypeScript (the target in config) those.
    scan: the project's ProjectScan, when no file changed since it was made.
    """

    if scan is None:
        scan = scan_files(project_root, config.get("exclude", []))

    if config.get("target") == SCRIPTS:
        project_files = select_package_scripts(project_root, scan, config["max_project_files"])

        if not project_files.source_files:
            raise ValueError(f"No JavaScript or TypeScript source files found in project: {project_root}")

        return project_files, build_script_graph(project_root, project_files)

    project_files = select_python_files(scan, config["max_project_files"])

    if python_required and not project_files.source_files:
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
    graph=None,
    include_scripts=False
):
    """
    Analyzes every source file of the project in a single SonarScanner run.
    project_files and graph can be passed in to avoid scanning the project
    again, e.g. after applying changes.
    include_scripts: also analyze JavaScript and TypeScript. Improvements
    judge only the language they change (see scan_project).
    """

    scripts = ScriptFiles()

    if project_files is None or graph is None:
        scan = scan_files(project_root, config.get("exclude", []))
        project_files, graph = scan_project(project_root, config, scan, python_required=not include_scripts)

        if include_scripts:
            scripts = select_scripts(scan, config["max_project_files"])

    source_files = project_files.source_files + scripts.source_files

    if not source_files:
        # Only the reasons of files that could not be scanned are left.
        raise ValueError(next(
            iter(scripts.not_analyzed.values()),
            f"No Python, JavaScript or TypeScript source files found in project: {project_root}"
        ))

    base_url = properties["sonar.host.url"]

    report_progress(f"Running the SonarQube scanner on {len(source_files)} source file(s).")
    task_url = run_sonar_scan(
        source_files,
        project_key,
        project_root,
        base_url,
        tests=project_files.test_files + scripts.test_files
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

    details = get_sonar_details(
        base_url,
        project_key,
        [issue["rule"] for issue in issues if get_issue_file_path(issue, project_key) in set(source_files)],
        config["api_timeout"]
    )
    script_files = [path for path in source_files if is_script(path)]
    unanalyzed, coverage_problem = find_unanalyzed_scripts(project_root, script_files, details)

    issues_by_file, unscored_issue_count = group_issues_by_file(
        issues,
        project_key,
        [path for path in source_files if path not in unanalyzed]
    )

    file_reports = score_project_files(issues_by_file, graph, config)

    project_report = create_project_report(
        file_reports,
        graph,
        config["threshold"],
        unscored_issue_count
    )

    project_report = add_project_details(
        project_report, issues_by_file, details, project_root, base_url, project_key
    )

    if include_scripts or script_files:
        scripts.not_analyzed.update(unanalyzed)
        project_report = add_language_details(project_report, scripts, coverage_problem)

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
