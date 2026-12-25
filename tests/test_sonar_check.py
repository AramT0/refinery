"""The check skill's SonarQube step, with a small web server in place of SonarQube and a stand-in for Docker."""

import json
import threading
import time
import urllib.parse
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest
import check
import prepare
import run
import sonar
import verdict
from prepare import CouldNotCheck
from run import Container, Step

SETTINGS = {
    "image": "python:3.12", "install": None, "build": None, "test": "pytest", "start": None,
    "sonar": {"sonar.sources": "shop"}, "coverage": {"sonar.python.coverage.reportPaths": "coverage.xml"}
}

class FakeSonarQube:
    """answers: path → a dict, or a number for an HTTP error, whose text names the project."""

    def __init__(self):
        self.calls = []
        self.tokens = set()
        self.answers = {
            "authentication/validate": {"valid": True},
            "ce/component": {"queue": [], "current": {"status": "SUCCESS"}},
            "qualitygates/project_status": {"projectStatus": {"status": "OK", "conditions": []}},
            "qualitygates/get_by_project": {"qualityGate": {"name": "Sonar way"}},
            "qualityprofiles/search": {"profiles": [
                {"language": "py", "languageName": "Python", "name": "Refinery", "activeRuleCount": 409},
                {"language": "go", "languageName": "Go", "name": "Refinery", "activeRuleCount": 23}
            ]},
            "measures/component": {"component": {"measures": [{"value": "py=48"}]}}
        }

    def names(self):
        return [path for path, _ in self.calls]

    def answer(self, handler, parameters):
        path = urllib.parse.urlsplit(handler.path).path.removeprefix("/api/")
        self.calls.append((path, dict(urllib.parse.parse_qsl(parameters))))
        self.tokens.add(handler.headers["Authorization"])
        answer = self.answers.get(path, {})
        is_error = isinstance(answer, int)
        handler.send_response(answer if is_error else 200)

        if answer == 302:
            handler.send_header("Location", "/api/elsewhere")

        handler.end_headers()
        handler.wfile.write(parameters.encode() if is_error else json.dumps(answer).encode())

@pytest.fixture
def fake():
    sonarqube = FakeSonarQube()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            sonarqube.answer(self, urllib.parse.urlsplit(self.path).query)

        def do_POST(self):
            sonarqube.answer(self, self.rfile.read(int(self.headers["Content-Length"])).decode())

        def log_message(self, *arguments):
            pass

    web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    sonarqube.url = f"http://127.0.0.1:{web.server_port}"
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield sonarqube
    web.shutdown()
    web.server_close()

@pytest.fixture
def server(fake, monkeypatch):
    monkeypatch.setenv("SONAR_TOKEN", "secret-token")
    monkeypatch.setenv("SONAR_HOST_URL", fake.url)

    return sonar.connect()

@pytest.fixture
def docker(monkeypatch):
    """Records the docker commands. results: first word of the command → (exit code, output)."""

    class Docker:
        calls, environments, results = [], [], {}

    fake = Docker()
    fake.calls, fake.environments, fake.results = [], [], {}

    def run_docker(*arguments, timeout=None, env=None):
        fake.calls.append(arguments)
        fake.environments.append(env)
        return fake.results.get(arguments[0], (0, ""))

    monkeypatch.setattr(sonar, "run_docker", run_docker)
    monkeypatch.setattr(run, "run_docker", run_docker)
    monkeypatch.setattr(sonar, "ensure_image", lambda image: None)

    return fake

def fake_steps(monkeypatch, passed=True):
    calls = []

    def run_steps(settings, copy, names, finish):
        calls.append((copy, names))

        if passed:
            finish(Container("main-container"))

        return [Step("build", "make", passed, 0 if passed else 1, "", 1)]

    monkeypatch.setattr(sonar, "run_steps", run_steps)

    return calls

def get_scans(docker):
    return [call for call in docker.calls if call[0] == "run"]

# ---------------------------------------------------------------------
# The two scans
# ---------------------------------------------------------------------

def test_main_is_scanned_first_and_the_branch_with_its_coverage(server, fake, docker, monkeypatch):
    calls = fake_steps(monkeypatch)
    gate = sonar.judge(server, SETTINGS, Container("branch-container"), "main-copy")
    main, branch = get_scans(docker)

    assert gate.passed
    assert calls == [("main-copy", ("build",))]
    assert "main-container:ro" in main and "branch-container:ro" in branch
    assert "-Dsonar.python.coverage.reportPaths=coverage.xml" in branch
    assert not any("coverage" in argument for argument in main)

def test_every_check_has_a_project_of_its_own_that_is_deleted(server, fake, docker, monkeypatch):
    fake_steps(monkeypatch)
    sonar.judge(server, SETTINGS, Container("a"), "b")
    sonar.judge(server, SETTINGS, Container("a"), "b")
    created = [values["project"] for path, values in fake.calls if path == "projects/create"]
    deleted = [values["project"] for path, values in fake.calls if path == "projects/delete"]

    assert len(set(created)) == 2
    assert created == deleted
    assert all(sonar.PROJECT_KEY.fullmatch(key) for key in created)

def test_the_project_is_deleted_after_a_failed_scan(server, fake, docker, monkeypatch):
    fake_steps(monkeypatch)
    docker.results["run"] = (1, "no space left")

    with pytest.raises(CouldNotCheck, match="no space left"):
        sonar.judge(server, SETTINGS, Container("a"), "b")

    assert "projects/delete" in fake.names()

def test_the_token_is_in_no_command(server, docker, monkeypatch):
    fake_steps(monkeypatch)
    sonar.judge(server, SETTINGS, Container("a"), "b")

    assert "secret-token" not in str(docker.calls)
    assert {"SONAR_TOKEN": "secret-token"} in docker.environments

def test_the_projects_own_scanner_settings_are_not_read(server, docker, monkeypatch):
    fake_steps(monkeypatch)
    # Also when a reserved one got through the check of the settings.
    sonar.judge(server, {**SETTINGS, "sonar": {"sonar.host.url": "http://evil"}}, Container("a"), "b")

    for scan in get_scans(docker):
        assert "-Dproject.settings=/dev/null" in scan
        assert "http://evil" not in str(scan)

def test_main_that_cannot_be_built_is_no_baseline(server, docker, monkeypatch):
    fake_steps(monkeypatch, passed=False)

    with pytest.raises(CouldNotCheck, match="Main alone fails at the build step"):
        sonar.judge(server, SETTINGS, Container("a"), "b")

def test_a_missing_coverage_file(server, fake, docker):
    docker.results["exec"] = (1, "")

    with pytest.raises(CouldNotCheck, match="did not write the coverage file coverage.xml"):
        sonar.judge(server, SETTINGS, Container("a"), "b")

    assert "projects/create" not in fake.names()

def test_an_analysis_that_sonarqube_cannot_process(server, fake, docker):
    fake.answers["ce/component"] = {"current": {"status": "FAILED", "errorMessage": "broken"}}

    with pytest.raises(CouldNotCheck, match="broken"):
        sonar.scan(server, "key", Container("a"), {})

def test_an_analysis_that_takes_too_long(server, fake, docker, monkeypatch):
    fake.answers["ce/component"] = {"queue": [{}], "current": {"status": "SUCCESS"}}
    monkeypatch.setattr(sonar, "ANALYSIS_TIMEOUT", -1)

    with pytest.raises(CouldNotCheck, match="did not finish"):
        sonar.scan(server, "key", Container("a"), {})

def test_only_old_projects_of_the_check_are_removed(server, fake):
    fake.answers["projects/search"] = {"components": [
        {"key": "refinery-check-0123456789ab"}, {"key": "refinery-check-demo"}, {"key": "my-refinery-check-0123456789ab"}
    ]}
    sonar.remove_old_projects(server)

    assert [values["project"] for path, values in fake.calls if path == "projects/delete"] == [
        "refinery-check-0123456789ab"
    ]

def test_old_projects_without_a_scan_are_removed_too(server, fake, monkeypatch):
    # An old one, one of today, and one of an older version, which says nothing.
    ends = {"a": " 2020-01-01", "b": f" {sonar.get_date(time.time())}", "c": ""}
    keys = {letter: f"refinery-check-{letter * 12}" for letter in ends}
    empty = [{"key": keys[letter], "name": keys[letter] + end} for letter, end in ends.items()]
    calls = []

    def request(path, method="GET", **parameters):
        calls.append((path, parameters))
        return {"components": empty if "onProvisionedOnly" in parameters else []}

    monkeypatch.setattr(server, "request", request)
    sonar.remove_old_projects(server)

    assert [values["project"] for path, values in calls if path == "projects/delete"] == ["refinery-check-aaaaaaaaaaaa"]

def test_the_name_of_a_project_says_how_old_it_is(server, fake):
    with sonar.open_project(server) as key:
        pass

    created = next(values for path, values in fake.calls if path == "projects/create")

    assert created["name"] == f"{key} {sonar.get_date(time.time())}"

def test_a_project_that_cannot_be_deleted_does_not_hide_the_answer(server, fake):
    fake.answers["projects/delete"] = 500

    with sonar.open_project(server) as key:
        assert key

    assert "projects/delete" in fake.names()

@pytest.mark.parametrize("path, code", [("projects/create", 403), ("new_code_periods/set", 404)])
def test_a_user_without_rights_on_the_project(server, fake, path, code):
    fake.answers[path] = code

    with pytest.raises(CouldNotCheck, match="must be allowed to create projects"), sonar.open_project(server):
        pass

def test_a_user_who_may_not_list_projects(server, fake):
    fake.answers["projects/search"] = 403
    sonar.remove_old_projects(server)

# ---------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------

def test_a_failed_gate_says_why(server, fake):
    fake.answers["qualitygates/project_status"] = {"projectStatus": {"status": "ERROR", "conditions": [
        {"status": "ERROR", "metricKey": "new_violations", "comparator": "GT", "errorThreshold": "0", "actualValue": "2"},
        {"status": "ERROR", "metricKey": "new_coverage", "comparator": "LT", "errorThreshold": "80", "actualValue": "0.0"},
        {"status": "OK", "metricKey": "new_duplicated_lines_density", "comparator": "GT", "errorThreshold": "3"}
    ]}}
    fake.answers["issues/search"] = {"issues": [
        {"component": "key:shop/a.py", "line": 3, "message": "Unused.", "rule": "python:S1481", "severity": "MINOR"}
    ]}
    fake.answers["hotspots/search"] = {"hotspots": [
        {
            "component": "key:shop/b.py", "line": 9, "message": "Weak.", "ruleKey": "python:S4790",
            "vulnerabilityProbability": "LOW"
        }
    ]}
    gate = sonar.read_gate(server, "key")

    assert not gate.passed
    assert gate.problems == [
        "issues on new code: 2 (at most 0 allowed)", "coverage on new code: 0.0 (at least 80 required)"
    ]
    assert gate.issues == [
        "shop/a.py:3 [MINOR] Unused. (python:S1481)", "shop/b.py:9 [HOTSPOT, LOW] Weak. (python:S4790)"
    ]
    # Only the first ones are listed, so they must be the most serious.
    assert dict(fake.calls)["issues/search"].items() >= {"s": "SEVERITY", "asc": "false"}.items()

def test_the_answer_names_the_rules_of_the_projects_languages(server):
    assert sonar.read_gate(server, "key").notes == [
        "SonarQube judged with the quality gate Sonar way and these rule sets: Python: Refinery (409 rules)."
    ]

def test_no_code_is_never_a_passed_gate(server, fake):
    fake.answers["measures/component"] = {"component": {"measures": []}}

    with pytest.raises(CouldNotCheck, match="found no code"):
        sonar.read_gate(server, "key")

def test_a_gate_without_conditions_is_never_a_passed_gate(server, fake):
    fake.answers["qualitygates/project_status"] = {"projectStatus": {"status": "NONE", "conditions": []}}

    with pytest.raises(CouldNotCheck, match="no conditions"):
        sonar.read_gate(server, "key")

def test_a_small_change_is_mentioned(server, fake):
    fake.answers["qualitygates/project_status"]["projectStatus"]["ignoredConditions"] = True

    assert "did not judge its coverage" in sonar.read_gate(server, "key").notes[-1]

def test_a_list_that_is_cut_off_says_so(server, fake):
    issue = {"component": "key:a.py", "message": "x", "rule": "r"}
    fake.answers["issues/search"] = {"paging": {"total": 120}, "issues": [issue] * 50}
    fake.answers["hotspots/search"] = {"paging": {"total": 1}, "hotspots": [issue]}

    assert "found 121 issues in the new code; only 51" in sonar.read_gate(server, "key").notes[-1]

def test_the_gate_decides_only_after_the_steps():
    branch = prepare.Branch(None, "main", "a", "b", "tree")
    passed, failed = Step("test", "x", True, 0, "", 1), Step("test", "x", False, 1, "", 1)
    gate = sonar.Gate(False, ["issues on new code: 2"], ["a.py:1 Unused."])

    assert verdict.decide(branch, [passed], gate) == (
        "NOT READY", "SonarQube's quality gate failed: issues on new code: 2."
    )
    assert verdict.decide(branch, [passed], sonar.Gate(True))[0] == "READY"
    assert "test step failed" in verdict.decide(branch, [failed], None)[1]
    assert "  - a.py:1 Unused." in verdict.write_answer("NOT READY", "x", branch, [passed], gate=gate)

# ---------------------------------------------------------------------
# The server and its token
# ---------------------------------------------------------------------

@pytest.mark.parametrize("value", ["", "${user_config.sonar_token}"])
def test_without_a_token(monkeypatch, value):
    monkeypatch.setenv("SONAR_TOKEN", value)

    with pytest.raises(CouldNotCheck, match="no SonarQube token"):
        sonar.connect()

def test_a_token_that_is_not_valid(server, fake):
    fake.answers["authentication/validate"] = {"valid": False}

    with pytest.raises(CouldNotCheck, match="does not accept the token"):
        sonar.connect()

@pytest.mark.parametrize("code, message", [(401, "not valid"), (403, "may not do that"), (500, "HTTP 500")])
def test_refused_requests(server, fake, code, message):
    fake.answers["x"] = code

    with pytest.raises(CouldNotCheck, match=message):
        server.request("x")

def test_the_token_never_follows_a_redirect(server, fake):
    fake.answers["x"] = 302

    with pytest.raises(CouldNotCheck):
        server.request("x")

    assert "elsewhere" not in fake.names()
    assert fake.tokens == {"Bearer secret-token"}

@pytest.mark.parametrize("url, sees_it", [("http://localhost:9", False), ("http://sonar.invalid", True)])
def test_a_proxy_never_sees_requests_to_this_computer(fake, monkeypatch, url, sees_it):
    monkeypatch.setenv("http_proxy", fake.url)
    monkeypatch.delenv("no_proxy", raising=False)
    server = sonar.SonarQube(url, "secret-token")

    with suppress(CouldNotCheck):
        server.request("x")

    assert bool(fake.calls) == sees_it

def test_sonarqube_that_is_off():
    with pytest.raises(CouldNotCheck, match="does not answer"):
        sonar.SonarQube("http://127.0.0.1:9", "x").request("x")

@pytest.mark.parametrize("url, platform, docker, expected", [
    ("http://localhost:9000", "win32", "Docker Desktop", ("http://host.docker.internal:9000", ())),
    ("http://127.0.0.1:9000", "darwin", "Docker Desktop", ("http://host.docker.internal:9000", ())),
    # Also Linux inside of Windows (WSL).
    ("http://localhost:9000", "linux", "Docker Desktop", ("http://host.docker.internal:9000", ())),
    ("http://localhost:9000", "linux", "Ubuntu 24.04 LTS", ("http://localhost:9000", ("--network", "host"))),
    ("https://localhost", "win32", "Docker Desktop", ("https://host.docker.internal:443", ())),
    ("https://sonar.example.com", "win32", "Docker Desktop", ("https://sonar.example.com", ()))
])
def test_the_address_inside_a_container(monkeypatch, url, platform, docker, expected):
    monkeypatch.setattr(sonar.sys, "platform", platform)
    monkeypatch.setattr(sonar, "run_docker", lambda *arguments: (0, docker))

    assert sonar.get_address(url) == expected

# ---------------------------------------------------------------------
# Settings, and the steps before the scans
# ---------------------------------------------------------------------

@pytest.mark.parametrize("changes", [
    {"sonar": []}, {"sonar": {"sonar.sources": 1}}, {"sonar": {"sources": "a"}}, {"sonar": {"sonar.host.url": "http://x"}},
    {"sonar": {"sonar.Token": "x"}}, {"sonar": {"sonar.scanner.proxyHost": "x"}}, {"coverage": {"sonar.login": "x"}},
    {"sonar": {"sonar.a=b": "x"}}, {"sonar": {"sonar.nodejs.executable": "/app/x"}}, {"sonar": None}
])
def test_invalid_properties(changes):
    with pytest.raises(CouldNotCheck):
        check.check_properties({**SETTINGS, **changes})

def test_valid_properties():
    check.check_properties(SETTINGS)
    check.check_properties({**SETTINGS, "sonar": None, "coverage": None})
    check.check_properties({**SETTINGS, "coverage": None})

@pytest.mark.parametrize("exit_code, finished", [(0, ["box"]), (1, [])])
def test_the_scans_run_only_after_every_step_passed(tmp_path, monkeypatch, exit_code, finished):
    calls = []

    class Container:
        def __enter__(self):
            pass

        def __exit__(self, *arguments):
            return False

    monkeypatch.setattr(run, "ensure_docker", lambda: None)
    monkeypatch.setattr(run, "ensure_image", lambda image: None)
    monkeypatch.setattr(run, "is_running", lambda name: True)
    monkeypatch.setattr(run, "open_container", lambda name: Container())
    monkeypatch.setattr(
        run, "run_docker", lambda *arguments, **options: (exit_code if arguments[0] == "exec" else 0, "")
    )
    run.run_steps(SETTINGS, tmp_path / "copy", ("test",), lambda name: calls.append("box"))

    assert calls == finished
