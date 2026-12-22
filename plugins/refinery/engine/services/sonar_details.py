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
from core.config import SetupError
from services.sonar_api import PermissionDenied, sonar_get
from services.sonar_data import NO_RATINGS

logger = logging.getLogger(__name__)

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

# Analysis tokens can run an analysis, but SonarQube never lets them read
# a project's ratings and measures, whatever their owner may do.
TOKEN_PROBLEM = (
    "The SonarQube token is not allowed to read ratings and measures. Create a token of the type "
    "User Token in SonarQube (My Account > Security), save it in the plugin settings "
    "(/plugin > refinery > Configure) and restart Claude Code or the Claude app. If it already is a User Token, "
    "its user needs the Browse permission on the project."
)

# Quality gate metrics whose own name does not read well in a report.
GATE_METRIC_NAMES = {
    "violations": "issues",
    "duplicated_lines_density": "duplicated lines",
    "security_hotspots_reviewed": "reviewed security hotspots"
}
NO_COVERAGE_SENT = (
    "Refinery does not send test coverage to SonarQube, so this does not show how well the code is tested."
)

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

# A missing detail never fails an analysis.
OPTIONAL_ERRORS = (SetupError, NotAvailable, OSError, ValueError, TypeError, AttributeError)

def fetch_optional(name, function, *args):
    """The function's result, or None when SonarQube does not provide it."""

    try:
        return function(*args)
    except OPTIONAL_ERRORS as error:
        logger.warning("SonarQube's %s left out of the report: %s", name, error)
        return None

def fetch_all_measures(base_url, project_key, api_timeout):
    """Returns (project, files, problem); problem says why there are no ratings."""

    for name, metrics in (("ratings", RATING_METRICS), ("older ratings", LEGACY_RATING_METRICS)):
        try:
            measures = fetch_measures(base_url, project_key, api_timeout, metrics)
        except PermissionDenied as error:
            logger.warning("SonarQube's ratings left out of the report: %s", error)
            return None, {}, TOKEN_PROBLEM
        except OPTIONAL_ERRORS as error:
            logger.warning("SonarQube's %s left out of the report: %s", name, error)
        else:
            return *measures, None

    return None, {}, NO_RATINGS

def describe_condition(condition):
    """One failed condition: "Coverage on new code: 0.0% (at least 80% required)."."""

    metric = condition["metricKey"]
    name = metric.removeprefix("new_")
    label = GATE_METRIC_NAMES.get(name, name.replace("_", " ")).capitalize()
    scope = " on new code" if metric.startswith("new_") else ""
    unit = "%" if "coverage" in name or name.endswith(("_density", "_reviewed")) else ""

    def show(value):
        if value is None:
            return "unknown"

        return to_rating(value) or value if name.endswith("_rating") else f"{value}{unit}"

    limit = show(condition.get("errorThreshold"))
    # The comparator says when the condition fails.
    rule = f"at least {limit} required" if condition.get("comparator") == "LT" else f"at most {limit} allowed"

    if name.endswith("_rating"):
        rule = f"{limit} or better required"

    text = f"{label}{scope}: {show(condition.get('actualValue'))} ({rule})."

    return f"{text} {NO_COVERAGE_SENT}" if "coverage" in name else text

def fetch_quality_gate(base_url, project_key, api_timeout):
    """Returns (status, problems); problems has a sentence for each failed condition."""

    data = get_json(base_url, "/api/qualitygates/project_status", {"projectKey": project_key}, api_timeout)
    gate = data.get("projectStatus") or {}

    return gate.get("status"), [
        describe_condition(condition)
        for condition in gate.get("conditions") or []
        if condition.get("status") == "ERROR" and condition.get("metricKey")
    ]

def get_sonar_details(base_url, project_key, rule_keys, api_timeout):
    """
    {"project": ..., "files": {path: ...}, "quality_gate": "OK" | "ERROR" | None,
    "quality_gate_problems": [str], "rules": {key: {"name", "why"}}, "ratings_problem": str | None}. Parts
    SonarQube does not provide are None (project) or empty.
    """

    project, files, ratings_problem = fetch_all_measures(base_url, project_key, api_timeout)
    gate, gate_problems = fetch_optional(
        "quality gate", fetch_quality_gate, base_url, project_key, api_timeout
    ) or (None, [])
    rules = {}

    for rule_key in sorted(set(rule_keys))[:MAX_RULES]:
        rule = fetch_optional(f"description of {rule_key}", fetch_rule, base_url, rule_key, api_timeout)

        if rule is not None:
            rules[rule_key] = rule

    return {
        "project": project,
        "files": files,
        "quality_gate": gate,
        "quality_gate_problems": gate_problems,
        "rules": rules,
        "ratings_problem": ratings_problem
    }
