import logging
import math

logger = logging.getLogger(__name__)

# Older SonarQube versions and some rules report only the legacy
# "severity" field instead of "impacts".
LEGACY_SEVERITIES = {
    "BLOCKER": "BLOCKER",
    "CRITICAL": "HIGH",
    "MAJOR": "MEDIUM",
    "MINOR": "LOW",
    "INFO": "INFO"
}

def get_impacts(issue):
    impacts = issue.get("impacts") or []

    if not impacts and issue.get("severity") in LEGACY_SEVERITIES:
        impacts = [{"severity": LEGACY_SEVERITIES[issue["severity"]]}]

    return impacts

# Most severe first.
SEVERITY_ORDER = ("BLOCKER", "HIGH", "MEDIUM", "LOW", "INFO")

def get_scored_severity(impacts, rule=None):
    """
    The one severity an issue is scored at: the most severe of its impacts.
    An issue can affect several qualities (for example HIGH reliability and
    HIGH maintainability); it is still one issue and is counted once.
    Returns None when no impact has a known severity.
    """

    known = []

    for impact in impacts:
        severity = impact.get("severity")

        if severity in SEVERITY_ORDER:
            known.append(severity)
        else:
            logger.warning("Unknown severity ignored: %s (%s)", severity, rule)

    if not known:
        return None

    return min(known, key=SEVERITY_ORDER.index)

def analyze_issues(issues):
    severity_counts = {
        "BLOCKER": 0,
        "HIGH": 0,
        "MEDIUM": 0,
        "LOW": 0,
        "INFO": 0
    }
    issue_reports = []
    for issue in issues: 
        impacts = get_impacts(issue)                                                       
        report = {
            "rule": issue["rule"],
            "message": issue["message"],
            "line": issue.get("line"),
            "status": issue["status"],
            "impacts": impacts
        }   
        issue_reports.append(report)

        severity = get_scored_severity(impacts, issue.get("rule"))

        if severity is not None:
            severity_counts[severity] += 1

    logger.debug("Severity counts: %s", severity_counts)

    return issue_reports, severity_counts

def calculate_score(severity_counts, severity_weights):
    total_penalty = 0
    for severity, count in severity_counts.items():
        total_penalty += severity_weights[severity] * count
    score = max(0, 100 - total_penalty)
    return score, total_penalty

def score_file(file_issues, severity_weights, threshold):
    issue_reports, severity_counts = analyze_issues(file_issues)

    score, total_penalty = calculate_score(
        severity_counts,
        severity_weights
    )

    return {
        "score": score,
        "passed": score >= threshold,
        "total_penalty": total_penalty,
        "total_issues": len(file_issues),
        "severity_counts": severity_counts,
        "issues": issue_reports
    }

def calculate_project_score(file_reports):
    """
    Project score: average of the file scores, rounded down to an integer.
    Rounding down keeps the score below 100 whenever any file has issues
    (e.g. 100, 100, 100, 98 → 99.5 → 99, not 100).
    The project passes only when every file passes, because an average
    can hide a single low-quality file.
    """

    if not file_reports:
        return 100, True

    scores = [report["score"] for report in file_reports.values()]

    project_score = math.floor(sum(scores) / len(scores))
    project_passed = all(report["passed"] for report in file_reports.values())

    return project_score, project_passed

def count_severity(report, severity):
    return sum(
        file_report.get("severity_counts", {}).get(severity, 0)
        for file_report in report["files"].values()
    )

def find_regression(old_report, new_report):
    """
    Why the analysis after a change is worse than before, or None. A
    lower total penalty alone is not enough (BUG-04): file scores stop
    at 0, so the total can fall while the project score falls, a file
    that passed fails, or a BLOCKER replaces several smaller issues.
    """

    lost_files = sorted(set(old_report["files"]) - set(new_report["files"]))

    # Without a report of its own, a file that SonarQube cannot read any
    # more would look like one without issues.
    if lost_files:
        return f"SonarQube could no longer analyze: {lost_files}."

    if new_report["total_penalty"] > old_report["total_penalty"]:
        return (
            f"Project penalty increased from {old_report['total_penalty']} "
            f"to {new_report['total_penalty']}."
        )

    scores = (old_report["project_score"], new_report["project_score"])

    if None not in scores and scores[1] < scores[0]:
        return (
            f"Project score fell from {old_report['project_score']} "
            f"to {new_report['project_score']}."
        )

    newly_failed = sorted(set(new_report["failed_files"]) - set(old_report["failed_files"]))

    if newly_failed:
        return f"Files that passed now fail: {newly_failed}."

    if count_severity(new_report, "BLOCKER") > count_severity(old_report, "BLOCKER"):
        return "The change added a BLOCKER issue."

    return None
