"""
SonarQube analysis for a single file and for a whole project.
This module never modifies source files.
"""

import logging
import sys
from pathlib import Path
from core.progress import report_progress
from core.scan import AnalysisFiles
from services.sonar_data import get_issue_file_path
from languages import find_language, get_display_names, get_language_by_key, join_names
from project.coverage import read_coverage
from project.graph import build_graph
from project.scanner import scan_files, select_for_analysis, select_for_improvement, why_file_is_out_of_scope
from project.scoring import score_file
from workflows.report_details import STATUS_ORDER, add_file_details, add_language_details, add_project_details
from workflows.report_page import render_report
from workflows.reporting import create_project_report, get_readable_path, save_project_report, save_report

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
UNCONFIRMED = "SonarQube did not confirm which files it analyzed."

def find_unanalyzed_files(project_root, paths, details):
    """
    Returns (unanalyzed, problem). unanalyzed: path → why. A language
    that finds its syntax errors itself (Language.knows_syntax_errors) is
    not asked about; for the others, nothing is known without SonarQube's
    measures (problem says why).
    """

    paths = [path for path in paths if not find_language(path).knows_syntax_errors]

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

def run_analysis(
    source_file_path,
    project_key,
    project_root,
    analyzer,
    config
):

    # A file the project scan would leave out is never sent to SonarQube,
    # even when it is asked for by name.
    out_of_scope = why_file_is_out_of_scope(project_root, source_file_path, config.get("exclude", []))

    if out_of_scope:
        raise ValueError(f"{source_file_path} is not analyzed because {out_of_scope}.")

    relative_path = Path(source_file_path).resolve().relative_to(Path(project_root).resolve()).as_posix()
    language = find_language(relative_path)

    coverage, test_coverage = read_coverage(project_root, config.get("coverage_report"), [relative_path], [])

    with analyzer.keep_results(project_key):
        issues = analyzer.find_issues(project_root, project_key, source_file_path, coverage=coverage)
        details = analyzer.get_details(project_key, [issue["rule"] for issue in issues])

    final_report = {
        **score_file(issues, config["severity_weights"], config["threshold"]),
        "threshold": config["threshold"],
        "parse_error": False
    }

    # As in score_project_files: SonarQube reports no issues for a file it
    # cannot parse, so its score of 100 must not pass.
    if language.knows_syntax_errors:
        parse_error = language.find_syntax_error(source_file_path)
    else:
        unanalyzed, coverage_problem = find_unanalyzed_files(project_root, [relative_path], details)
        parse_error = unanalyzed.get(relative_path)
        final_report["coverage_problem"] = coverage_problem

    if parse_error:
        final_report["parse_error"] = True
        final_report["parse_error_reason"] = parse_error
        final_report["passed"] = False

    final_report = {
        **add_file_details(
            final_report, issues, details, relative_path,
            project_root, analyzer.url, project_key, config["threshold"]
        ),
        "sonar_ratings_problem": (
            "The file could not be analyzed, so there is nothing to rate."
            if final_report.get("parse_error") else details["ratings_problem"]
        ),
        "test_coverage": test_coverage,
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
        "sonar_quality_gate_problems": details["quality_gate_problems"],
        "test_coverage": file_report["test_coverage"],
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

def scan_project(project_root, config, scan=None):
    """
    Picks the files of an improvement run, which changes one language
    (its key is the target in config), and builds their dependency graph.
    Returns (project_files, graph).
    scan: the project's ProjectScan, when no file changed since it was made.
    """

    if scan is None:
        scan = scan_files(project_root, config.get("exclude", []))

    language = get_language_by_key(config["target"])
    project_files = select_for_improvement(project_root, scan, language, config["max_project_files"])
    graph = build_graph(project_root, [(language, project_files)])

    if language.test_writer is not None:
        project_files.generated_test_roots = language.test_writer.get_import_roots(graph)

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
        if path in graph.syntax_errors:
            file_report["passed"] = False

        file_reports[path] = file_report

    return file_reports

def select_files(project_root, config, project_files=None, graph=None):
    """
    Returns (files, graph) of an analysis: the given files of an
    improvement run, or every file of the project. Raises ValueError
    when there is nothing to analyze.
    """

    if project_files is None:
        scan = scan_files(project_root, config.get("exclude", []))
        selected = select_for_analysis(scan, config["max_project_files"])
        graph = build_graph(project_root, [
            (get_language_by_key(key), files) for key, files in selected.by_language.items()
        ])
    else:
        selected = AnalysisFiles({config["target"]: project_files})

    if not selected.collect("source_files"):
        # Only the reasons of files that could not be scanned are left.
        names = join_names(get_display_names().values(), "or")
        raise ValueError(next(
            iter(selected.not_analyzed.values()), f"No {names} source files found in project: {project_root}"
        ))

    return selected, graph

def run_project_analysis(
    project_root,
    project_key,
    analyzer,
    config,
    project_files=None,
    graph=None
):
    """
    Analyzes the source files of a project, of every language, in a
    single SonarScanner run. An improvement run passes project_files and
    graph (see scan_project), and is judged by the language it changes.
    """

    selected, graph = select_files(project_root, config, project_files, graph)
    source_files = selected.collect("source_files")

    report_progress(f"Running the SonarQube scanner on {len(source_files)} source file(s).")

    test_files = selected.collect("test_files")
    coverage, test_coverage = read_coverage(project_root, config.get("coverage_report"), source_files, test_files)

    with analyzer.keep_results(project_key):
        issues = analyzer.find_issues(project_root, project_key, source_files, tests=test_files, coverage=coverage)
        details = analyzer.get_details(
            project_key,
            [issue["rule"] for issue in issues if get_issue_file_path(issue, project_key) in set(source_files)]
        )

    unanalyzed, coverage_problem = find_unanalyzed_files(project_root, source_files, details)
    selected.not_analyzed.update(unanalyzed)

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
        project_report, issues_by_file, details, project_root, analyzer.url, project_key
    )

    project_report = add_language_details(project_report, selected, coverage_problem)
    project_report["test_coverage"] = test_coverage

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
