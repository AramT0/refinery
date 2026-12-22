"""
What an improvement returns: its result, and the changes that need approval.
"""

from services.pending_reviews import save_review
from languages import find_language

def compare_issues(initial_report, final_report):
    """How many of the first report's issues are fixed or remain, and how many are new."""

    def keys(report):
        return {
            issue["key"]
            for file_report in report["files"].values()
            for issue in file_report.get("issues", [])
            if issue.get("key")
        }

    # SonarQube keeps an issue's key from one analysis to the next, also
    # when its line moves.
    before, after = keys(initial_report), keys(final_report)

    return {"fixed": len(before - after), "remaining": len(before & after), "new": len(after - before)}

def create_project_result(status, config, initial_report=None, report=None, details=None):
    """
    details: attempt, rollbacks, rejected, skipped, test_origins,
    backup_paths and changed_files collected by improve_project.
    """

    details = details or {}
    skipped = details.get("skipped", {})
    changed_files = details.get("changed_files", [])
    test_origins = details.get("test_origins", {})

    files = []

    if initial_report is not None and report is not None:
        for path, initial_file in sorted(initial_report["files"].items()):
            final_file = report["files"].get(path, {})

            files.append({
                "path": path,
                "initial_score": initial_file["score"],
                "final_score": final_file.get("score"),
                "initial_ratings": initial_file.get("sonar_ratings"),
                "final_ratings": final_file.get("sonar_ratings"),
                "final_status": final_file.get("status"),
                "passed": final_file.get("passed"),
                "changed": path in changed_files,
                "test_origin": test_origins.get(path),
                "skipped_reason": skipped.get(path)
            })

    return {
        "status": status,
        # Tests that already failed before any change; changes were
        # only accepted if they did not add new failures.
        "known_test_failures": config["sandbox"].get("known_failures", []),
        # What the user should know about the test sandbox, e.g. packages
        # that were left out.
        "sandbox_notes": config["sandbox"].get("notes", []),
        "initial_project_score": initial_report["project_score"] if initial_report else None,
        "final_project_score": report["project_score"] if report else None,
        "initial_ratings": initial_report.get("sonar_ratings") if initial_report else None,
        "final_ratings": report.get("sonar_ratings") if report else None,
        "issue_changes": compare_issues(initial_report, report) if initial_report and report else None,
        "passed": report["passed"] if report else False,
        "threshold": config["threshold"],
        "attempts": details.get("attempt", 0),
        "max_attempts": config["max_attempts"],
        "rollbacks": details.get("rollbacks", 0),
        "files": files,
        "rejected_candidates": details.get("rejected", []),
        "report_path": report["report_path"] if report else None,
        "readable_report_path": report.get("readable_report_path") if report else None,
        "backup_paths": details.get("backup_paths", [])
    }

def create_review_payload(project_root, project_key, candidates, manifest, generated_tests):
    """
    The change set for the user to review. It is saved under its
    review_id, which is all apply_approved_changes needs.
    """

    payload = {
        "changes": [
            {
                "path": path,
                "proposed_code": candidates[path],
                "original_hash": manifest[path]
            }
            for path in sorted(candidates)
        ],
        "generated_tests": [
            {"path": test_path, "code": test_code}
            for test_path, test_code in sorted(generated_tests.items())
        ],
        "project_key": project_key,
        "project_root": str(project_root)
    }

    payload["review_id"] = save_review(project_root, payload)

    return payload

def get_review_reason(config, details, candidates):
    """Why the candidates need the user's approval, or None when they do not."""

    for path in candidates:
        if find_language(path).always_review:
            return find_language(path).key

    if any(details["test_origins"][path] == "generated" for path in candidates):
        return "generated_tests"

    # The project's tests only check what they cover, so a user can
    # choose to review every change, not just those on generated tests.
    return "review_all_changes" if config.get("review_all_changes") else None
