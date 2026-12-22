"""
Writes an analysis report as a page people can read.
"""

from services.sonar_data import NO_RATINGS, QUALITIES
from project.scoring import SEVERITY_ORDER
from workflows.report_details import CLEAN, STATUS_LABELS, STATUS_ORDER

MAX_TABLE_FILES = 200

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

def describe_test_coverage(test_coverage):
    if test_coverage["problem"]:
        return escape(test_coverage["problem"])

    return f"Sent to SonarQube from {escape(test_coverage['report'])} ({test_coverage['file_count']} file(s))."

def render_summary(title, report):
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
        *(f"  - {escape(problem)}" for problem in report["sonar_quality_gate_problems"]),
        f"- **Test coverage:** {describe_test_coverage(report['test_coverage'])}",
        ""
    ]

    if report["sonar_ratings"] is None:
        lines += [f"**No SonarQube ratings:** {report['sonar_ratings_problem'] or NO_RATINGS}", ""]

    return lines

def render_files(report):
    ordered = sort_files(report["files"])
    # A single file's report has no project to sum up.
    total_row = [[
        "**Whole project**", *(f"**{rating}**" for rating in format_ratings(report["sonar_ratings"])),
        "–" if report["project_score"] is None else f"**{report['project_score']}**",
        f"**{report['total_issues']}**", f"**{STATUS_LABELS[report['status']]}**"
    ]] if "dependency_graph" in report else []
    lines = ["## Files", "", *table(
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

    return lines

def render_rules(rules):
    if not rules:
        return []

    lines = ["## Why these rules matter", ""]

    for key, rule in sorted(rules.items()):
        why = f": {escape(rule['why'])}" if rule["why"] else ""
        lines.append(f"- **{escape(rule['name'])}** ({escape(key)}){why}")

    return [*lines, ""]

def render_graph_notes(graph):
    notes = [
        ("Files without tests", graph.get("untested_files")),
        ("Files with syntax errors", graph.get("parse_errors")),
        ("Files that could not be read", graph.get("unreadable_files")),
        ("Files whose imports could not be read", graph.get("unknown_links")),
        ("Excluded files", graph.get("excluded_files"))
    ]
    lines = [
        f"- **{label}:** " + ", ".join(escape(path) for path in paths)
        for label, paths in notes if paths
    ]

    return ["## Also worth knowing", "", *lines, ""] if lines else []

def render_legend(threshold):
    return [
        "## How to read this",
        "",
        "- **Ratings** are SonarQube's own, from A (best) to E.",
        f"- **The Refinery score** starts at 100 and loses points for each open issue. The target is {threshold}.",
        "- **Needs attention:** a rating below A, a BLOCKER or HIGH issue, or a syntax error.",
        "- **Can improve:** all ratings are A, but the score is below the target.",
        "- **Clean:** all ratings are A and the score reaches the target.",
        ""
    ]

def render_report(title, report, weights):
    """
    report: a project report with details (see add_project_details).
    weights: the points lost per severity (the severity_weights setting).
    """

    return "\n".join([
        *render_summary(title, report),
        *render_languages(report),
        *render_files(report),
        *render_rules(report["rules"]),
        *render_graph_notes(report.get("dependency_graph") or {}),
        *render_legend(report["threshold"]),
        *render_total(report, weights)
    ])
