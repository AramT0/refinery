"""Reads what SonarQube returned. Nothing here contacts the server."""

import re
from urllib.parse import quote

QUALITIES = ("reliability", "security", "maintainability")

NO_RATINGS = "SonarQube did not return its ratings for this analysis."

def get_issue_file_path(issue, project_key):
    # A component key looks like "project_key:shop/cart.py".
    # The project key itself may contain ":", so the known prefix is removed
    # instead of splitting on the first ":".
    component = issue.get("component", "")
    prefix = f"{project_key}:"

    if not component.startswith(prefix):
        return None

    return component[len(prefix):]

def get_issue_url(base_url, project_key, issue_key):
    if not issue_key:
        return None

    key = quote(issue_key, safe="")

    return f"{base_url.rstrip('/')}/project/issues?id={quote(project_key, safe='')}&issues={key}&open={key}"

def parse_effort(effort):
    """SonarQube's estimated fix time in minutes: "1h30min" → 90. A day is 8 hours."""

    parts = re.fullmatch(r"(?:(\d+)d)?\s*(?:(\d+)h)?\s*(?:(\d+)min)?", (effort or "").strip())

    if parts is None or not any(parts.groups()):
        return None

    days, hours, minutes = (int(part or 0) for part in parts.groups())

    return (days * 8 + hours) * 60 + minutes
