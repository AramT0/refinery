"""
Lets SonarQube judge only the code that a branch changes.

The free SonarQube has no pull request analysis. Two scans in a project
of their own do the same: main alone is the baseline, and everything the
second scan adds to it is new code, which the quality gate judges.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from prepare import CouldNotCheck
from run import STEP_TIMEOUT, ensure_image, run_docker, run_steps

SCANNER_IMAGE = "sonarsource/sonar-scanner-cli:11"
# Keeps the analyzers that the scanner downloads from the server.
CACHE_VOLUME = "refinery-check-sonar-cache"
REQUEST_TIMEOUT = 30
ANALYSIS_TIMEOUT = 5 * 60
MAX_ISSUES = 50
KEY_PREFIX = "refinery-check-"
THIS_COMPUTER = ("localhost", "127.0.0.1", "::1")
PROJECT_KEY = re.compile(KEY_PREFIX + "[0-9a-f]{12}")

# Where the scan goes and how it is compared is not up to the project.
RESERVED = (
    "sonar.host", "sonar.token", "sonar.login", "sonar.password", "sonar.organization", "sonar.projectKey",
    "sonar.projectBaseDir", "sonar.scanner", "sonar.scm", "sonar.working", "sonar.userHome", "sonar.newCode",
    "sonar.branch", "sonar.pullrequest", "sonar.qualitygate",
    # Names a program that the scanner starts, which could read the token.
    "sonar.nodejs"
)

@dataclass
class Gate:
    """SonarQube's answer. problems: the failed conditions; issues: what it found in the new code."""

    passed: bool
    problems: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    notes: list = field(default_factory=list)

class NoRedirects(urllib.request.HTTPRedirectHandler):
    # A redirect would take the token to another server.
    def redirect_request(self, *arguments):
        return None

class SonarQube:
    def __init__(self, url, token):
        self.url = url.rstrip("/")
        self.token = token
        # A proxy cannot reach this computer, and would see the token.
        is_here = urllib.parse.urlsplit(url).hostname in THIS_COMPUTER
        proxies = [urllib.request.ProxyHandler({})] if is_here else []
        self.opener = urllib.request.build_opener(NoRedirects, *proxies)

    def request(self, path, method="GET", **parameters):
        """Returns the answer as a dict."""

        data = urllib.parse.urlencode(parameters)
        request = urllib.request.Request(
            f"{self.url}/api/{path}" + (f"?{data}" if method == "GET" else ""),
            data=data.encode() if method == "POST" else None, method=method
        )

        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")

        try:
            with self.opener.open(request, timeout=REQUEST_TIMEOUT) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            raise CouldNotCheck(f"SonarQube refused {path} (HTTP {error.code}). {explain(error)}") from error
        # URLError is an OSError, JSON's error a ValueError.
        except (OSError, ValueError) as error:
            raise CouldNotCheck(f"SonarQube at {self.url} does not answer: {error}") from error

def explain(error):
    if error.code == 401:
        return "The token is not valid. Set a User Token in the plugin's settings."

    text = error.read(500).decode("utf-8", errors="replace")

    # To a user without rights on it, SonarQube says that the new project does not exist.
    if error.code == 403 or error.code == 404 and KEY_PREFIX in text:
        return (
            "The token's user may not do that. It must be allowed to create projects and to administer the ones it "
            "creates. An administrator of SonarQube sets that, see step 1 of Refinery's README."
        )

    return text

def connect():
    """The server and token of the plugin's settings. The token is never printed or written to a file."""

    def read(name):
        value = os.environ.get(name, "").strip()

        # A setting without a value arrives as its own placeholder.
        return "" if value.startswith("${") else value

    token = read("SONAR_TOKEN")

    if not token:
        raise CouldNotCheck(
            "There is no SonarQube token. Set it in the plugin's settings (/plugin, refinery, Configure)."
        )

    server = SonarQube(read("SONAR_HOST_URL") or "http://localhost:9000", token)

    if server.request("authentication/validate").get("valid") is not True:
        raise CouldNotCheck("SonarQube does not accept the token. Set a new User Token in the plugin's settings.")

    return server

def get_date(seconds):
    return time.strftime("%Y-%m-%d", time.gmtime(seconds))

def remove_old_projects(server):
    """The projects of checks that were stopped halfway, a day or more ago."""

    yesterday = get_date(time.time() - 24 * 60 * 60)

    try:
        found = server.request("projects/search", q=KEY_PREFIX, analyzedBefore=yesterday, ps=100)
        # Stopped before the first scan. SonarQube does not say how old these are, but their name does.
        empty = server.request("projects/search", q=KEY_PREFIX, onProvisionedOnly="true", ps=100)
        old = [
            project for project in empty.get("components", [])
            if "" < project.get("name", "").partition(" ")[2] < yesterday
        ]

        for project in [*found.get("components", []), *old]:
            # Never one that somebody named themselves.
            if PROJECT_KEY.fullmatch(project["key"]):
                server.request("projects/delete", "POST", project=project["key"])
    except CouldNotCheck:
        # Not every user may list all projects; the check works without.
        pass

@contextmanager
def open_project(server):
    """
    A project for one check. SonarQube takes a project's first scan as
    the baseline, so a project that is used again would blame this branch
    for what others have merged since.
    """

    remove_old_projects(server)
    key = f"{KEY_PREFIX}{uuid.uuid4().hex[:12]}"
    server.request("projects/create", "POST", project=key, name=f"{key} {get_date(time.time())}", visibility="private")

    try:
        server.request("new_code_periods/set", "POST", project=key, type="PREVIOUS_VERSION")

        yield key
    finally:
        # The answer counts more; a later check removes what is left.
        with suppress(CouldNotCheck):
            server.request("projects/delete", "POST", project=key)

def shares_network():
    """Whether a container can use this computer's own network. Docker Desktop, also under WSL, has a virtual one."""

    return sys.platform == "linux" and run_docker("info", "--format", "{{.OperatingSystem}}")[1] != "Docker Desktop"

def get_address(url):
    """(address, docker options) with which a container reaches the server."""

    parts = urllib.parse.urlsplit(url)

    if parts.hostname not in THIS_COMPUTER:
        return url, ()

    if shares_network():
        return url, ("--network", "host")

    # Docker's name for this computer.
    port = parts.port or (443 if parts.scheme == "https" else 80)

    return parts._replace(netloc=f"host.docker.internal:{port}").geturl(), ()

def scan(server, key, place, properties):
    """Scans the files of a Container or Folder and waits until SonarQube has processed them."""

    url, network = get_address(server.url)
    fixed = {
        "sonar.host.url": url,
        "sonar.projectKey": key,
        "sonar.projectBaseDir": "/app",
        "sonar.working.directory": "/tmp/scan",
        # Without Git's dates, SonarQube compares with the scan before.
        "sonar.scm.disabled": "true",
        # Instead of the project's own file, which could send the token elsewhere.
        "project.settings": "/dev/null"
    }
    code, output = run_docker(
        "run", "--rm", *place.mount, "--volume", f"{CACHE_VOLUME}:/opt/sonar-scanner/.sonar",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        # Some Linux systems (SELinux) would hide the folder of a local run.
        "--security-opt", "label=disable", *network, "--env", "SONAR_TOKEN", SCANNER_IMAGE,
        *(f"-D{name}={value}" for name, value in {**properties, **fixed}.items()),
        timeout=STEP_TIMEOUT, env={"SONAR_TOKEN": server.token}
    )

    if code != 0:
        raise CouldNotCheck(f"The SonarQube scan failed: {output[-1500:]}")

    deadline = time.monotonic() + ANALYSIS_TIMEOUT

    while True:
        state = server.request("ce/component", component=key)
        status = (state.get("current") or {}).get("status")

        if not state.get("queue") and status == "SUCCESS":
            return

        if status in ("FAILED", "CANCELED"):
            raise CouldNotCheck(f"SonarQube could not process the scan: {state['current'].get('errorMessage')}")

        if time.monotonic() > deadline:
            raise CouldNotCheck(f"SonarQube did not finish within {ANALYSIS_TIMEOUT} seconds.")

        time.sleep(1)

def describe_condition(condition):
    name = condition["metricKey"].removeprefix("new_").replace("violations", "issues").replace("_", " ")
    limit = condition.get("errorThreshold")
    rule = f"at most {limit} allowed" if condition["comparator"] == "GT" else f"at least {limit} required"

    return f"{name} on new code: {condition.get('actualValue')} ({rule})"

def describe_rules(server, key):
    """Which rules judged the code: a small set finds less, and the team's server may use others."""

    measures = server.request("measures/component", component=key, metricKeys="ncloc_language_distribution")
    # "py=48;ts=12"
    sizes = next((measure["value"] for measure in measures["component"]["measures"]), "")
    languages = {part.partition("=")[0] for part in sizes.split(";") if part}

    if not languages:
        raise CouldNotCheck("SonarQube found no code to judge. Check sonar.sources in the project's settings.")

    profiles = server.request("qualityprofiles/search", project=key).get("profiles", [])
    used = [
        f"{profile['languageName']}: {profile['name']} ({profile['activeRuleCount']} rules)"
        for profile in profiles if profile["language"] in languages
    ]
    gate = server.request("qualitygates/get_by_project", project=key)["qualityGate"]["name"]

    return f"SonarQube judged with the quality gate {gate} and these rule sets: {', '.join(sorted(used))}."

def get_severity(issue):
    # Only a hotspot has none.
    return issue.get("severity") or f"HOTSPOT, {issue.get('vulnerabilityProbability')}"

def read_gate(server, key):
    status = server.request("qualitygates/project_status", projectKey=key)["projectStatus"]

    if status["status"] not in ("OK", "ERROR"):
        raise CouldNotCheck("SonarQube's quality gate has no conditions, so it cannot judge the code.")

    issues = server.request(
        "issues/search", components=key, inNewCodePeriod="true", resolved="false", ps=MAX_ISSUES,
        s="SEVERITY", asc="false"
    )
    hotspots = server.request("hotspots/search", project=key, inNewCodePeriod="true", ps=MAX_ISSUES)
    found = [*issues.get("issues", []), *hotspots.get("hotspots", [])]
    gate = Gate(
        status["status"] == "OK",
        [describe_condition(condition) for condition in status["conditions"] if condition["status"] == "ERROR"],
        [
            f"{issue['component'].partition(':')[2]}:{issue.get('line', 1)} [{get_severity(issue)}] {issue['message']} "
            f"({issue.get('rule') or issue.get('ruleKey')})"
            for issue in found
        ],
        [describe_rules(server, key)]
    )

    total = sum(answer.get("paging", {}).get("total", 0) for answer in (issues, hotspots))

    if total > len(found):
        gate.notes.append(f"SonarQube found {total} issues in the new code; only {len(found)} of them are listed.")

    if status.get("ignoredConditions"):
        gate.notes.append("The change is small, so SonarQube did not judge its coverage and duplication.")

    return gate

def find_missing_file(place, properties):
    """A coverage file that the tests did not write, or None. Only single, plain paths are looked up."""

    for path in properties.values():
        if not set(path) & set("*?,") and not place.has_file(path):
            return path

    return None

def judge(server, settings, place, main_copy):
    """place: the Container or Folder with the combined copy, after its tests. Returns a Gate."""

    missing = find_missing_file(place, settings["coverage"] or {})

    if missing:
        raise CouldNotCheck(f"The test step did not write the coverage file {missing}.")

    for paths in (settings["coverage"] or {}).values():
        for path in paths.split(","):
            place.adapt(path.strip())

    ensure_image(SCANNER_IMAGE)

    with open_project(server) as key:
        # Built like the branch, or SonarQube would know more about one of them.
        steps = run_steps(
            settings, main_copy, ("build",), lambda main_place: scan(server, key, main_place, settings["sonar"])
        )

        if not steps[-1].passed:
            raise CouldNotCheck(f"Main alone fails at the {steps[-1].name} step, so there is nothing to compare with.")

        scan(server, key, place, {**settings["sonar"], **(settings["coverage"] or {})})

        return read_gate(server, key)
