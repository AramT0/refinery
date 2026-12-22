"""
Adds SonarQube's own view to an analysis report, and writes the report
as a page people can read.

Two scales stand side by side and are never mixed into one number:
SonarQube's A to E ratings, and Refinery's 0 to 100 score, which counts
the open issues and shows small steps the ratings do not.
"""

from collections import defaultdict
from file_manager import read_source_code, resolve_project_path, SourceEncodingError
from languages import DISPLAY_NAMES, PYTHON, get_language, is_script
from scoring import SEVERITY_ORDER, calculate_project_score, get_scored_severity
from sonar_details import NO_RATINGS, QUALITIES, get_issue_url, parse_effort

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
MAX_TABLE_FILES = 200

def get_file_status(file_report, ratings, threshold):
    """
    Returns (status, reasons). The ratings alone are not enough: a
    BLOCKER maintainability issue can leave a file at A / A / A, because
    that rating compares the estimated fix time with the file's size.
    """

    reasons = []

    if file_report.get("parse_error"):
        return NEEDS_ATTENTION, [
            file_report["parse_error_reason"] if is_script(file_report.get("path", ""))
            else "Python cannot parse the file, so SonarQube could not check it"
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
        return read_source_code(resolve_project_path(project_root, path)).splitlines()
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

def add_language_details(report, scripts, coverage_problem):
    """
    Adds each file's language and a summary per language. The project has
    a score only when every source file was analyzed; an average over the
    rest would look better, or worse, than the project is.
    scripts: languages.ScriptFiles. coverage_problem: why it is unknown
    whether SonarQube analyzed the JavaScript and TypeScript files.
    """

    files = {path: {**item, "language": get_language(path)} for path, item in report["files"].items()}

    for path, item in files.items():
        if is_script(path) and item.get("module") is None:
            # Unknown, not empty: an analysis reads only Python's imports.
            item.update(imports=None, imported_by=None, tests=None)

    languages = {}

    for language, name in DISPLAY_NAMES.items():
        own = {path: item for path, item in files.items() if item["language"] == language}
        missing = {path: why for path, why in scripts.not_analyzed.items() if get_language(path) == language}

        if not own and not missing:
            continue

        problem = coverage_problem if language != PYTHON and own else None
        complete = not missing and problem is None
        languages[language] = {
            "display_name": name,
            "score": calculate_project_score(own)[0] if own and problem is None else None,
            "status": get_group_status(own.values(), complete),
            "complete": complete,
            "file_count": len(own),
            "total_issues": sum(item["total_issues"] for item in own.values()),
            "not_analyzed": group_by_reason(missing),
            "excluded_files": [path for path in scripts.excluded_files if get_language(path) == language],
            "skipped_file_count": sum(get_language(path) == language for path in scripts.skipped_files)
        }

    # Python's excluded files are in dependency_graph, as before.
    languages.get(PYTHON, {}).pop("excluded_files", None)
    languages.get(PYTHON, {}).pop("skipped_file_count", None)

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

# ---------------------------------------------------------------------
# The readable report
# ---------------------------------------------------------------------

def format_effort(minutes):
    if not minutes:
        return "–"

    hours, rest = divmod(minutes, 60)

    return " ".join(part for part in (f"{hours} h" if hours else "", f"{rest} min" if rest else "") if part)

def escape(text):
    """Text from code or SonarQube, safe in a Markdown line or table cell."""

    text = " ".join(str(text).split())

    for character in "\\`*_[]<>|#":
        text = text.replace(character, "\\" + character)

    return text

def format_code(code):
    # Longer than any run of backticks inside, so code cannot end the span.
    fence = "`"

    while fence in code:
        fence += "`"

    return f"{fence} {code} {fence}"

def format_ratings(ratings):
    return [(ratings or {}).get(quality) or "–" for quality in QUALITIES]

def format_score(score):
    return "–" if score is None else f"{score} / 100"

def render_languages(report):
    """The score per language, and every file that is missing from the report."""

    languages = report.get("languages") or {}
    lines = []

    if report.get("coverage_problem"):
        lines += [f"**Not confirmed:** {report['coverage_problem']} Their scores below may be too high.", ""]

    if len(languages) > 1:
        lines += ["## Languages", "", *table(
            ["Language", "Files", "Issues", "Refinery score", "Status"],
            [
                [item["display_name"], item["file_count"], item["total_issues"], format_score(item["score"]),
                 STATUS_LABELS[item["status"]]]
                for item in languages.values()
            ]
        )]

    missing = [(item["display_name"], group) for item in languages.values() for group in item["not_analyzed"]]

    if missing:
        lines += ["## Not analyzed", "", "These files are missing from the scores, so the project has no overall score.", ""]

        for name, group in missing:
            more = group["file_count"] - len(group["files"])
            lines.append(
                f"- **{name}, {group['file_count']} file(s):** {escape(group['reason'])} "
                + ", ".join(escape(path) for path in group["files"]) + (f" and {more} more" if more else "")
            )

        lines.append("")

    return lines

def sort_files(files):
    """Most urgent first, then the lowest score."""

    return sorted(
        files.items(),
        key=lambda item: (STATUS_ORDER.index(item[1]["status"]), item[1]["score"], item[0])
    )

def sort_issues(issues):
    return sorted(issues, key=lambda issue: (
        SEVERITY_ORDER.index(issue["severity"]) if issue["severity"] else len(SEVERITY_ORDER),
        issue["line"] or 0
    ))

def table(headers, rows):
    return [
        "| " + " | ".join(headers) + " |",
        "|" + "---|" * len(headers),
        *("| " + " | ".join(str(cell) for cell in row) + " |" for row in rows),
        ""
    ]

def render_issue(issue):
    location = f"line {issue['line']}" if issue["line"] else "whole file"
    lines = [
        f"- **{issue['severity'] or 'UNKNOWN'}** · {location} · {escape(issue['message'])}",
    ]

    if issue["code"]:
        lines.append(f"  - Code: {format_code(issue['code'])}")

    rule = f"  - Rule: {escape(issue['rule_name'] or issue['rule'])} ({escape(issue['rule'])})"
    affects = ", ".join(sorted({
        str(impact["softwareQuality"]).lower() for impact in issue["impacts"] if impact.get("softwareQuality")
    }))

    if affects:
        rule += f" · affects {escape(affects)}"

    lines.append(rule)
    last = f"  - Estimated fix time: {format_effort(issue['effort_minutes'])}"

    if issue["url"]:
        last += f" · [Open in SonarQube]({issue['url']})"

    return [*lines, last]

def render_file(path, report):
    lines = [f"### {escape(path)}", ""]
    reasons = "; ".join(report["status_reasons"])
    lines.append(f"**{STATUS_LABELS[report['status']]}**" + (f": {escape(reasons)}" if reasons else ""))
    lines.append("")

    measures = report["measures"] or {}
    known = [
        f"{label}: {measures[name]:g}{unit}"
        for name, label, unit in (
            ("lines_of_code", "Lines of code", ""),
            ("complexity", "complexity", ""),
            ("cognitive_complexity", "cognitive complexity", ""),
            ("duplicated_lines_percent", "duplicated", "%")
        )
        if measures.get(name) is not None
    ]

    if known:
        lines += [" · ".join(known), ""]

    if report.get("imported_by"):
        lines += [f"Imported by {len(report['imported_by'])} file(s), so a change here can affect them.", ""]

    for issue in sort_issues(report["issues"]):
        lines += render_issue(issue)

    return [*lines, ""]

def render_total(report, weights):
    """The closing section: the overall result and how the score was calculated."""

    is_project = "dependency_graph" in report
    counts = report["severity_counts"]
    rows = [
        [severity, counts[severity], weights[severity], counts[severity] * weights[severity]]
        for severity in SEVERITY_ORDER
    ]
    points = sum(row[-1] for row in rows)
    lines = [
        "## Whole project" if is_project else "## Whole file",
        "",
        *table(
            ["Reliability", "Security", "Maintainability", "Refinery score", "Status"],
            [[*format_ratings(report["sonar_ratings"]), f"**{format_score(report['project_score'])}**",
              STATUS_LABELS[report["status"]]]]
        ),
        "Points lost in the Refinery score:",
        "",
        *table(
            ["Severity", "Issues", "Points each", "Points lost"],
            [*rows, ["**Total**", f"**{report['total_issues']}**", "", f"**{points}**"]]
        )
    ]

    if report["project_score"] is None:
        lines.append(
            "Each file starts at 100 and loses the points of its own issues, but never goes below 0. "
            "There is no project score, because not every file is known to be analyzed."
        )
    elif is_project:
        lines.append(
            f"Each file starts at 100 and loses the points of its own issues, but never goes below 0. "
            f"The project score is the average of its {report['file_count']} file score(s), rounded down: "
            f"**{report['project_score']}**."
        )
    else:
        lines.append(f"The file starts at 100 and loses {points} point(s), but never goes below 0: **{report['project_score']}**.")

    return [*lines, ""]

def render_report(title, report, weights):
    """
    report: a project report with details (see add_project_details).
    weights: the points lost per severity (the severity_weights setting).
    """

    counts = report["severity_counts"]
    gate = {"OK": "Passed", "ERROR": "Failed"}.get(report["sonar_quality_gate"], "–")
    lines = [
        f"# Code quality report: {escape(title)}",
        "",
        *table(
            ["", "Reliability", "Security", "Maintainability", "Refinery score"],
            [["**Overall**", *format_ratings(report["sonar_ratings"]), format_score(report["project_score"])]]
        ),
        f"- **Files:** {report['file_count']} (" + ", ".join(
            f"{STATUS_LABELS[status].lower()}: {report['status_counts'][status]}" for status in STATUS_ORDER
        ) + ")",
        f"- **Issues:** {report['total_issues']} (" + ", ".join(
            f"{counts[severity]} {severity}" for severity in SEVERITY_ORDER
        ) + ")",
        f"- **Estimated fix time:** {format_effort(report['effort_minutes'])}",
        f"- **SonarQube quality gate:** {gate}. By default it judges new code only, so it can pass while older issues remain.",
        ""
    ]

    if report["sonar_ratings"] is None:
        lines += [f"**No SonarQube ratings:** {report['sonar_ratings_problem'] or NO_RATINGS}", ""]

    lines += render_languages(report)

    ordered = sort_files(report["files"])
    # A single file's report has no project to sum up.
    total_row = [[
        "**Whole project**", *(f"**{rating}**" for rating in format_ratings(report["sonar_ratings"])),
        "–" if report["project_score"] is None else f"**{report['project_score']}**", f"**{report['total_issues']}**", f"**{STATUS_LABELS[report['status']]}**"
    ]] if "dependency_graph" in report else []
    lines += ["## Files", "", *table(
        ["File", "Reliability", "Security", "Maintainability", "Score", "Issues", "Status"],
        [
            [escape(path), *format_ratings(item["sonar_ratings"]), item["score"], item["total_issues"],
             STATUS_LABELS[item["status"]]]
            for path, item in ordered[:MAX_TABLE_FILES]
        ] + total_row
    )]

    if len(ordered) > MAX_TABLE_FILES:
        lines += [f"{len(ordered) - MAX_TABLE_FILES} more files are in the JSON report.", ""]

    detailed = [(path, item) for path, item in ordered if item["issues"] or item["status"] != CLEAN]

    if detailed:
        lines += ["## Details", ""]

        for path, item in detailed:
            lines += render_file(path, item)

    if report["rules"]:
        lines += ["## Why these rules matter", ""]

        for key, rule in sorted(report["rules"].items()):
            why = f": {escape(rule['why'])}" if rule["why"] else ""
            lines.append(f"- **{escape(rule['name'])}** ({escape(key)}){why}")

        lines.append("")

    graph = report.get("dependency_graph") or {}
    notes = [
        ("Files without tests", graph.get("untested_files")),
        ("Files with syntax errors", graph.get("parse_errors")),
        ("Files that could not be read", graph.get("unreadable_files")),
        ("Excluded files", [
            *(graph.get("excluded_files") or []),
            *(path for item in (report.get("languages") or {}).values() for path in item.get("excluded_files", []))
        ])
    ]

    if any(paths for _, paths in notes):
        lines += ["## Also worth knowing", ""]
        lines += [
            f"- **{label}:** " + ", ".join(escape(path) for path in paths)
            for label, paths in notes if paths
        ]
        lines.append("")

    lines += [
        "## How to read this",
        "",
        "- **Ratings** are SonarQube's own, from A (best) to E.",
        f"- **The Refinery score** starts at 100 and loses points for each open issue. The target is {report['threshold']}.",
        "- **Needs attention:** a rating below A, a BLOCKER or HIGH issue, or a syntax error.",
        "- **Can improve:** all ratings are A, but the score is below the target.",
        "- **Clean:** all ratings are A and the score reaches the target.",
        "",
        *render_total(report, weights)
    ]

    return "\n".join(lines)
