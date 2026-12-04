import json
import logging
from pathlib import Path
from datetime import datetime
from config import get_data_dir
from scoring import calculate_project_score

logger = logging.getLogger(__name__)

PROJECT_REPORT_FOLDER = "_project"

def create_report(issues, score, total_penalty, severity_counts, issue_reports, threshold):
    final_report = {
        "total_issues": len(issues),
        "score": score,
        "threshold": threshold,
        "passed": score >= threshold,
        "total_penalty": total_penalty,
        "severity_counts": severity_counts,
        "issues": issue_reports
    } 
    return final_report

def create_project_report(file_reports, graph, threshold, unscored_issue_count):
    """
    file_reports: relative source path → file report (see scoring.score_file).
    graph: DependencyGraph of the project.
    Paths are used everywhere in the report because users know their
    files by path, not by module name.
    """

    project_score, project_passed = calculate_project_score(file_reports)

    module_paths = graph.modules
    path_modules = {path: module for module, path in module_paths.items()}

    def to_paths(module_names):
        return sorted(module_paths[name] for name in module_names)

    files = {}

    for path, file_report in sorted(file_reports.items()):
        module_name = path_modules.get(path)

        files[path] = {
            **file_report,
            "module": module_name,
            "imports": to_paths(graph.imports[module_name]) if module_name else [],
            "imported_by": to_paths(graph.dependents[module_name]) if module_name else [],
            "tests": sorted(graph.tests_for[module_name]) if module_name else [],
            "parse_error": path in graph.parse_errors
        }

    return {
        "project_score": project_score,
        "threshold": threshold,
        "passed": project_passed,
        "total_penalty": sum(report["total_penalty"] for report in file_reports.values()),
        "total_issues": sum(report["total_issues"] for report in file_reports.values()),
        "file_count": len(file_reports),
        "failed_files": sorted(
            path for path, report in file_reports.items()
            if not report["passed"]
        ),
        "unscored_issue_count": unscored_issue_count,
        "files": files,
        "dependency_graph": {
            "import_edges": sum(len(targets) for targets in graph.imports.values()),
            "cycles": [to_paths(cycle) for cycle in graph.cycles],
            "untested_files": to_paths(graph.untested_modules()),
            "dynamic_imports": graph.dynamic_imports,
            "parse_errors": graph.parse_errors,
            "duplicate_modules": graph.duplicate_modules,
            "unnamed_files": graph.unnamed_files
        }
    }

def save_report(
    final_report,
    project_key,
    project_root,
    source_file_path,
    report_dir
):

    root_path = Path(project_root).resolve()
    source_path = Path(source_file_path).resolve()

    if not source_path.is_relative_to(root_path):
        raise ValueError("Source file is outside the project directory.")

    relative_path = source_path.relative_to(root_path)

    project_folder = get_project_folder_name(project_key)

    target_dir = (
        get_data_dir()
        / report_dir
        / project_folder
        / relative_path
    )

    return write_report_file(
        target_dir,
        final_report,
        final_report["score"]
    )

def save_project_report(project_report, project_key, report_dir):
    # Project reports are stored next to the single file reports:
    # reports/<project_folder>/_project/score_<n>.<timestamp>.json
    project_folder = get_project_folder_name(project_key)

    target_dir = (
        get_data_dir()
        / report_dir
        / project_folder
        / PROJECT_REPORT_FOLDER
    )

    return write_report_file(
        target_dir,
        project_report,
        project_report["project_score"]
    )

def write_report_file(target_dir, report, score):
    target_dir.mkdir(parents=True, exist_ok=True)

    report_content = json.dumps(
        report,
        indent=4,
        sort_keys=True,
        ensure_ascii=False
    )

    for existing_report in sorted(target_dir.glob("*.json")):

        if not existing_report.is_file():
            continue

        existing_content = existing_report.read_text(
            encoding="utf-8"
        )

        if existing_content == report_content:

            logger.info(
                "Existing report reused: %s",
                existing_report
            )

            return str(existing_report)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M")

    report_name = f"score_{score}.{timestamp}"

    report_path = target_dir / f"{report_name}.json"

    counter = 1

    while report_path.exists():

        report_path = target_dir / f"{report_name}_{counter}.json"

        counter += 1

    report_path.write_text(
        report_content,
        encoding="utf-8"
    )

    logger.info("Analysis report saved to: %s", report_path)

    return str(report_path)

def get_project_folder_name(project_key: str) -> str:

    safe_characters = "abcdefghijklmnopqrstuvwxyz0123456789_-"

    folder_name = ""

    for character in project_key:

        if character in safe_characters:
            folder_name += character

        else:
            folder_name += f"%{ord(character):02X}"

    reserved_names = {
        "con", "prn", "aux", "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10))
    }

    if folder_name.lower() in reserved_names:
        folder_name = f"%{ord(folder_name[0]):02X}" + folder_name[1:]

    if not folder_name or len(folder_name) > 255:
        raise ValueError("Invalid project folder name length.")

    return folder_name