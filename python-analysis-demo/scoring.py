import logging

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