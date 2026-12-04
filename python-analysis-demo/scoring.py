import logging
import math

logger = logging.getLogger(__name__)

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
        impacts = issue.get("impacts", [])                                                       
        report = {
            "rule": issue["rule"],
            "message": issue["message"],
            "line": issue.get("line"),
            "status": issue["status"],
            "impacts": impacts
        }   
        issue_reports.append(report)
        for impact in impacts:
            severity = impact["severity"]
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