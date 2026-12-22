"""
What SonarQube itself says about an analysis, for the report: its A to E
ratings, code measures, quality gate and rule descriptions.

These details explain an analysis; they are not needed to make one. When
SonarQube does not return them (an older version, a token without the
permission), the report says so and the analysis still succeeds.
"""

import logging
import os
import re
from html.parser import HTMLParser
from urllib.parse import quote
from config import SetupError
from sonar import sonar_get

logger = logging.getLogger(__name__)

QUALITIES = ("reliability", "security", "maintainability")

# The ratings of the current rating mode, and the older metrics for
# servers that do not know them.
RATING_METRICS = {
    "reliability": "software_quality_reliability_rating",
    "security": "software_quality_security_rating",
    "maintainability": "software_quality_maintainability_rating"
}
LEGACY_RATING_METRICS = {
    "reliability": "reliability_rating",
    "security": "security_rating",
    "maintainability": "sqale_rating"
}

# report name → (metric, type)
CODE_METRICS = {
    "lines_of_code": ("ncloc", int),
    "complexity": ("complexity", int),
    "cognitive_complexity": ("cognitive_complexity", int),
    "duplicated_lines_percent": ("duplicated_lines_density", float)
}

PAGE_SIZE = 500
# One request per rule: SonarQube's rule search cannot be limited to a
# list of rules. A report rarely has more than a few dozen.
MAX_RULES = 100
MAX_RULE_TEXT = 400

RATING_LETTERS = {1: "A", 2: "B", 3: "C", 4: "D", 5: "E"}

class NotAvailable(Exception):
    """SonarQube's answer does not have the expected content."""

def get_json(base_url, path, params, api_timeout):
    headers = {"Authorization": f"Bearer {os.getenv('SONAR_TOKEN')}"}
    data = sonar_get(f"{base_url}{path}", headers, api_timeout, params).json()

    if not isinstance(data, dict):
        raise NotAvailable(f"unexpected answer from {path}")

    return data

def to_rating(value):
    """SonarQube's "3.0" → "C"; None when it is missing or unknown."""

    try:
        return RATING_LETTERS.get(int(float(value)))
    except (TypeError, ValueError):
        return None

def to_number(value, number_type):
    try:
        return number_type(float(value))
    except (TypeError, ValueError):
        return None

def read_measures(component, rating_metrics):
    """
    {"ratings": {...}, "measures": {...}} of one file or project.
    SonarQube leaves a measure out when it is zero, except lines of code
    and ratings; a rating that is missing stays None.
    """

    values = {
        measure.get("metric"): measure.get("value")
        for measure in component.get("measures") or []
    }

    measures = {}

    for name, (metric, number_type) in CODE_METRICS.items():
        default = None if metric == "ncloc" else 0
        measures[name] = to_number(values.get(metric, default), number_type)

    return {
        "ratings": {quality: to_rating(values.get(metric)) for quality, metric in rating_metrics.items()},
        "measures": measures
    }

def fetch_measures(base_url, project_key, api_timeout, rating_metrics):
    """Returns (project, files): the measures of the project and of each source file."""

    metric_keys = ",".join([
        *rating_metrics.values(),
        *(metric for metric, _ in CODE_METRICS.values())
    ])
    files = {}
    page = 1

    while True:
        data = get_json(base_url, "/api/measures/component_tree", {
            "component": project_key,
            "metricKeys": metric_keys,
            "qualifiers": "FIL",
            "ps": PAGE_SIZE,
            "p": page
        }, api_timeout)
        components = data.get("components") or []

        for component in components:
            if component.get("path"):
                files[component["path"]] = read_measures(component, rating_metrics)

        if not components or page * PAGE_SIZE >= (data.get("paging") or {}).get("total", 0):
            break

        page += 1

    project = get_json(base_url, "/api/measures/component", {
        "component": project_key,
        "metricKeys": metric_keys
    }, api_timeout)

    return read_measures(project.get("component") or {}, rating_metrics), files

class TextExtractor(HTMLParser):
    """The text of a rule description, up to its first heading or code example."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.stopped = False

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3", "h4", "pre") and "".join(self.parts).strip():
            self.stopped = True
        elif tag in ("p", "li", "br"):
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.stopped:
            self.parts.append(data)

def html_to_text(html, limit=MAX_RULE_TEXT):
    extractor = TextExtractor()
    extractor.feed(html or "")
    extractor.close()

    text = re.sub(r"\s+", " ", "".join(extractor.parts)).strip()

    if len(text) <= limit:
        return text

    return text[:limit].rsplit(" ", 1)[0] + "…"

def fetch_rule(base_url, rule_key, api_timeout):
    rule = get_json(base_url, "/api/rules/show", {"key": rule_key}, api_timeout).get("rule") or {}
    sections = {
        section.get("key"): section.get("content")
        for section in rule.get("descriptionSections") or []
    }
    description = sections.get("introduction") or sections.get("root_cause") or next(iter(sections.values()), "")

    return {
        "name": rule.get("name") or rule_key,
        "why": html_to_text(description)
    }

def fetch_optional(name, function, *args):
    """The function's result, or None when SonarQube does not provide it."""

    try:
        return function(*args)
    except (SetupError, NotAvailable, OSError, ValueError, TypeError, AttributeError) as error:
        logger.warning("SonarQube's %s left out of the report: %s", name, error)
        return None

def fetch_quality_gate(base_url, project_key, api_timeout):
    data = get_json(base_url, "/api/qualitygates/project_status", {"projectKey": project_key}, api_timeout)

    return (data.get("projectStatus") or {}).get("status")

def get_sonar_details(base_url, project_key, rule_keys, api_timeout):
    """
    {"project": ..., "files": {path: ...}, "quality_gate": "OK" | "ERROR" | None,
    "rules": {key: {"name", "why"}}}. Parts SonarQube does not provide are
    None (project) or empty.
    """

    measures = (
        fetch_optional("ratings", fetch_measures, base_url, project_key, api_timeout, RATING_METRICS)
        or fetch_optional("older ratings", fetch_measures, base_url, project_key, api_timeout, LEGACY_RATING_METRICS)
    )
    project, files = measures or (None, {})
    rules = {}

    for rule_key in sorted(set(rule_keys))[:MAX_RULES]:
        rule = fetch_optional(f"description of {rule_key}", fetch_rule, base_url, rule_key, api_timeout)

        if rule is not None:
            rules[rule_key] = rule

    return {
        "project": project,
        "files": files,
        "quality_gate": fetch_optional("quality gate", fetch_quality_gate, base_url, project_key, api_timeout),
        "rules": rules
    }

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
