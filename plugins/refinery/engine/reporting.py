import json
import logging
from pathlib import Path
from datetime import datetime
from config import get_project_data_dir
from scoring import calculate_project_score

logger = logging.getLogger(__name__)

PROJECT_REPORT_FOLDER = "_project"

def create_project_report(file_reports, graph, threshold, unscored_issue_count):
    """
    file_reports: relative source path → file report (see scoring.score_file).
    graph: DependencyGraph of the project.
    """

    project_score, project_passed = calculate_project_score(file_reports)

    files = {}

    for path, file_report in sorted(file_reports.items()):
        files[path] = {
            **file_report,
            "module": graph.names.get(path),
            # None: nobody could read them, which is not the same as none.
            "imports": None if path in graph.unknown_links else sorted(graph.imports.get(path, ())),
            "imported_by": sorted(graph.dependents.get(path, ())),
            "tests": sorted(graph.tests_for.get(path, ())),
            "parse_error": path in graph.syntax_errors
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
            "cycles": graph.cycles,
            "untested_files": graph.untested_files(),
            "dynamic_imports": graph.dynamic_imports,
            "parse_errors": graph.syntax_errors,
            "unknown_links": sorted(graph.unknown_links),
            "unreadable_files": graph.unreadable_files,
            "excluded_files": graph.excluded_files,
            "duplicate_modules": graph.duplicate_names,
            "unnamed_files": graph.unnamed_files
        }
    }

def save_report(
    final_report,
    project_root,
    source_file_path,
    report_dir,
    readable=None
):

    root_path = Path(project_root).resolve()
    source_path = Path(source_file_path).resolve()

    if not source_path.is_relative_to(root_path):
        raise ValueError("Source file is outside the project directory.")

    relative_path = source_path.relative_to(root_path)

    target_dir = get_project_data_dir(root_path, report_dir, *relative_path.parts)

    return write_report_file(
        target_dir,
        final_report,
        final_report["score"],
        readable
    )

def save_project_report(project_report, project_root, report_dir, readable=None):
    # Project reports are stored next to the single file reports:
    # <project>/.refinery/reports/_project/score_<n>.<timestamp>.json
    target_dir = get_project_data_dir(project_root, report_dir, PROJECT_REPORT_FOLDER)

    return write_report_file(
        target_dir,
        project_report,
        # Without a score when a part of the project could not be analyzed.
        "unknown" if project_report["project_score"] is None else project_report["project_score"],
        readable
    )

def get_readable_path(report_path):
    """The readable report next to a JSON report."""

    return str(Path(report_path).with_suffix(".md"))

def write_report_file(target_dir, report, score, readable=None):
    """readable: the same report as Markdown text, saved next to the JSON file."""

    target_dir.mkdir(parents=True, exist_ok=True)

    report_content = json.dumps(
        report,
        indent=4,
        sort_keys=True,
        ensure_ascii=False
    )

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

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

    if readable is not None:
        Path(get_readable_path(report_path)).write_text(readable, encoding="utf-8")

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