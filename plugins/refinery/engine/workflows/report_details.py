"""
Adds SonarQube's own view to an analysis report.

Two scales stand side by side and are never mixed into one number:
SonarQube's A to E ratings, and Refinery's 0 to 100 score, which counts
the open issues and shows small steps the ratings do not.
"""

from collections import defaultdict
from services.file_manager import SourceEncodingError, read_source_code, resolve_project_path, split_lines
from services.sonar_data import QUALITIES, get_issue_url, parse_effort
from languages import find_language, get_display_names, get_language
from project.scoring import SEVERITY_ORDER, calculate_project_score, get_scored_severity

# A file's status, most urgent first.
NEEDS_ATTENTION = "needs_attention"
CAN_IMPROVE = "can_improve"
CLEAN = "clean"

STATUS_LABELS = {
    NEEDS_ATTENTION: "Needs attention",
    CAN_IMPROVE: "Can improve",
    CLEAN: "Clean"
}
STATUS_ORDER = tuple(STATUS_LABELS)

# A project or language of which not every file could be analyzed. Never
# the status of a single file.
INCOMPLETE = "incomplete"
STATUS_LABELS[INCOMPLETE] = "Incomplete"
MAX_LISTED_FILES = 20

SEVERE = ("BLOCKER", "HIGH")
MAX_CODE_LENGTH = 160

def get_file_status(file_report, ratings, threshold):
    """
    Returns (status, reasons). The ratings alone are not enough: a
    BLOCKER maintainability issue can leave a file at A / A / A, because
    that rating compares the estimated fix time with the file's size.
    """

    reasons = []

    if file_report.get("parse_error"):
        language = find_language(file_report["path"])

        return NEEDS_ATTENTION, [
            f"{get_display_names()[get_language(file_report['path'])]} cannot parse the file, "
            "so SonarQube could not check it" if language.knows_syntax_errors
            else file_report["parse_error_reason"]
        ]

    for quality in QUALITIES:
        rating = (ratings or {}).get(quality)

        if rating not in (None, "A"):
            reasons.append(f"{quality} is rated {rating}")

    for severity in SEVERE:
        count = file_report["severity_counts"][severity]

        if count:
            reasons.append(f"{count} {severity} issue{'s' if count > 1 else ''}")

    if reasons:
        return NEEDS_ATTENTION, reasons

    if file_report["score"] < threshold:
        return CAN_IMPROVE, [f"score {file_report['score']} is below the target of {threshold}"]

    return CLEAN, []

def read_lines(project_root, path):
    try:
        return split_lines(read_source_code(resolve_project_path(project_root, path)))
    except (OSError, ValueError, SourceEncodingError):
        return []

def get_code_line(lines, number):
    if not isinstance(number, int) or not 1 <= number <= len(lines):
        return None

    code = lines[number - 1].strip()

    return code if len(code) <= MAX_CODE_LENGTH else code[:MAX_CODE_LENGTH] + "…"

def add_issue_details(file_report, raw_issues, lines, rules, base_url, project_key):
    """raw_issues: SonarQube's own issues, in the order of file_report["issues"]."""

    issues = []

    for issue, raw in zip(file_report["issues"], raw_issues, strict=True):
        issues.append({
            **issue,
            "key": raw.get("key"),
            "severity": get_scored_severity(issue["impacts"], issue["rule"]),
            "rule_name": rules.get(issue["rule"], {}).get("name"),
            "code": get_code_line(lines, issue["line"]),
            "effort_minutes": parse_effort(raw.get("effort")),
            "url": get_issue_url(base_url, project_key, raw.get("key"))
        })

    return issues

def add_file_details(file_report, raw_issues, details, path, project_root, base_url, project_key, threshold):
    found = details["files"].get(path) or {}
    # SonarQube rates a file it cannot parse A, because it found nothing.
    ratings = None if file_report.get("parse_error") else found.get("ratings")
    status, reasons = get_file_status({**file_report, "path": path}, ratings, threshold)
    issues = add_issue_details(
        file_report, raw_issues, read_lines(project_root, path), details["rules"], base_url, project_key
    )

    return {
        **file_report,
        "issues": issues,
        "status": status,
        "status_reasons": reasons,
        "sonar_ratings": ratings,
        "measures": found.get("measures"),
        "effort_minutes": sum(issue["effort_minutes"] or 0 for issue in issues)
    }

def add_project_details(report, raw_issues_by_file, details, project_root, base_url, project_key):
    files = {
        path: add_file_details(
            file_report, raw_issues_by_file[path], details, path,
            project_root, base_url, project_key, report["threshold"]
        )
        for path, file_report in report["files"].items()
    }
    status_counts = {status: 0 for status in STATUS_ORDER}

    for file_report in files.values():
        status_counts[file_report["status"]] += 1

    project = details["project"] or {}

    return {
        **report,
        "files": files,
        "status": next((status for status in STATUS_ORDER if status_counts[status]), CLEAN),
        "status_counts": status_counts,
        "severity_counts": {
            severity: sum(file_report["severity_counts"][severity] for file_report in files.values())
            for severity in SEVERITY_ORDER
        },
        "sonar_ratings": project.get("ratings"),
        "sonar_ratings_problem": details["ratings_problem"],
        "sonar_quality_gate": details["quality_gate"],
        "sonar_quality_gate_problems": details["quality_gate_problems"],
        "measures": project.get("measures"),
        "effort_minutes": sum(file_report["effort_minutes"] for file_report in files.values()),
        "rules": details["rules"]
    }

def group_by_reason(not_analyzed):
    """path → reason, as [{"reason", "file_count", "files"}]; files is cut in large projects."""

    paths = defaultdict(list)

    for path, reason in sorted(not_analyzed.items()):
        paths[reason].append(path)

    return [
        {"reason": reason, "file_count": len(files), "files": files[:MAX_LISTED_FILES]}
        for reason, files in paths.items()
    ]

def get_group_status(files, complete):
    status = next((status for status in STATUS_ORDER if any(f["status"] == status for f in files)), CLEAN)

    # What was found stays true, but "clean" would claim too much.
    return status if complete or status == NEEDS_ATTENTION else INCOMPLETE

def add_language_details(report, selected, coverage_problem):
    """
    Adds each file's language and a summary per language. The project has
    a score only when every source file was analyzed; an average over the
    rest would look better, or worse, than the project is.
    selected: core.scan.AnalysisFiles. coverage_problem: why it is unknown
    whether SonarQube analyzed the files the engine cannot check itself.
    """

    files = {path: {**item, "language": get_language(path)} for path, item in report["files"].items()}
    languages = {}

    for language, name in get_display_names().items():
        own = {path: item for path, item in files.items() if item["language"] == language}
        missing = {path: why for path, why in selected.not_analyzed.items() if get_language(path) == language}

        if not own and not missing:
            continue

        is_asked = any(not find_language(path).knows_syntax_errors for path in own)
        problem = coverage_problem if is_asked else None
        complete = not missing and problem is None
        languages[language] = {
            "display_name": name,
            "score": calculate_project_score(own)[0] if own and problem is None else None,
            "status": get_group_status(own.values(), complete),
            "complete": complete,
            "file_count": len(own),
            "total_issues": sum(item["total_issues"] for item in own.values()),
            "not_analyzed": group_by_reason(missing),
            "excluded_files": [
                path for path in selected.collect("excluded_files") if get_language(path) == language
            ],
            "skipped_file_count": sum(get_language(path) == language for path in selected.skipped_files)
        }

    complete = all(language["complete"] for language in languages.values())

    return {
        **report,
        "files": files,
        "languages": languages,
        "complete": complete,
        "coverage_problem": coverage_problem,
        "project_score": report["project_score"] if complete else None,
        "passed": report["passed"] and complete,
        "status": get_group_status(files.values(), complete)
    }

def leave_out_clean_files(report):
    """
    The report for the conversation, without the clean files that have no
    issue: they fill it with text nobody needs. The saved report has them.
    """

    files = {
        path: item for path, item in report["files"].items()
        if item["status"] != CLEAN or item["issues"]
    }

    return {**report, "files": files, "clean_files_left_out": len(report["files"]) - len(files)}
