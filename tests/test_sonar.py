import os
from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest
import requests
from core.config import SetupError
from services.sonar_data import get_issue_file_path
from services.sonarqube import run_sonar_scan, get_sonar_issues, redact

def create_response(issues, total):
    response = MagicMock()
    response.json.return_value = {
        "issues": issues,
        "paging": {"total": total}
    }
    return response

def test_issues_collected_from_all_pages():
    first_page = [{"key": str(number)} for number in range(500)]
    second_page = [{"key": "500"}, {"key": "501"}]

    with patch(
        "services.sonar_api.requests.Session.get",
        side_effect=[
            create_response(first_page, 502),
            create_response(second_page, 502)
        ]
    ) as mock_get:
        issues = get_sonar_issues("http://localhost:9000", "shop", 10)

    assert len(issues) == 502
    assert mock_get.call_count == 2
    assert mock_get.call_args_list[1].kwargs["params"]["p"] == 2

def test_single_page_request():
    with patch(
        "services.sonar_api.requests.Session.get",
        return_value=create_response([{"key": "1"}], 1)
    ) as mock_get:
        issues = get_sonar_issues("http://localhost:9000", "shop", 10)

    assert len(issues) == 1
    assert mock_get.call_count == 1

def test_issue_file_path():
    assert get_issue_file_path(
        {"component": "shop:shop/cart.py"}, "shop"
    ) == "shop/cart.py"

    # A project key may contain ":" itself.
    assert get_issue_file_path(
        {"component": "org:shop:shop/cart.py"}, "org:shop"
    ) == "shop/cart.py"

    assert get_issue_file_path({"component": "other:cart.py"}, "shop") is None

PROJECT_FILES = {
    "shop/cart.py": "x = 1\n",
    "shop/pricing.py": "y = 2\n",
    "tests/test_cart.py": "def test_x():\n    pass\n",
    "calculator.py": "z = 3\n",
    # Settings a hostile project could use to make the scanner run a program.
    "pyproject.toml": "[tool.sonar]\nscanner.javaExePath = \"/bin/sh\"\n",
    "sonar-project.properties": "sonar.scanner.javaExePath=cmd.exe\n",
    ".coveragerc": "[run]\nomit = *\n",
    "data.json": "{}\n"
}

@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"

    for relative_path, content in PROJECT_FILES.items():
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    return root

def fake_scanner(task_url, seen):
    # Records what the scanner would see and writes the task file
    # where the command tells it to.
    def run(command, **kwargs):
        base_dir = Path(command[command.index("--sonar-project-base-dir") + 1])
        seen["files"] = sorted(path.relative_to(base_dir).as_posix() for path in base_dir.rglob("*") if os.path.isfile(path))
        seen["base_dir"] = base_dir
        # Read while the scan runs: its folder is removed afterwards.
        seen["settings"] = scan_settings(command)
        seen["work_dir"] = Path(command[command.index("--sonar-working-directory") + 1]).parent

        metadata_path = Path(command[command.index("--sonar-scanner-metadata-filepath") + 1])
        metadata_path.write_text(f"projectKey=shop\nceTaskUrl={task_url}\n", encoding="utf-8")
        return MagicMock(returncode=0, stdout="", stderr="")

    return run

def scan_settings(command):
    """The [tool.sonar] settings the engine gave the scanner."""
    import tomllib

    toml_dir = Path(command[command.index("--toml-path") + 1])

    return tomllib.loads((toml_dir / "pyproject.toml").read_text(encoding="utf-8")).get("tool", {}).get("sonar", {})

def run_scan(project_root, sources, tests=None, task_url="http://localhost:9000/api/ce/task?id=1", coverage=None):
    seen = {}

    with (
        patch("services.sonarqube.sonar_get"),
        patch("services.sonarqube.Path.is_file", return_value=True),
        patch("services.sonarqube.subprocess.run", side_effect=fake_scanner(task_url, seen)) as mock_run
    ):
        result = run_sonar_scan(sources, "shop", str(project_root), "http://localhost:9000", tests=tests, coverage=coverage)

    return mock_run.call_args.args[0], result, seen

def test_scan_with_sources_and_tests(project):
    command, task_url, seen = run_scan(
        project,
        ["shop/cart.py", "shop/pricing.py"],
        tests=["tests/test_cart.py"]
    )

    assert task_url == "http://localhost:9000/api/ce/task?id=1"

    assert seen["settings"] == {"sources": "shop/cart.py,shop/pricing.py", "tests": "tests/test_cart.py"}
    # The file lists are never on the command line (BUG-10).
    assert "--sonar-sources" not in command and "--sonar-tests" not in command

def test_scan_gets_the_coverage_file(project):
    _, _, seen = run_scan(project, ["shop/cart.py"], coverage={"sonar.python.coverage.reportPaths": "<coverage/>"})

    assert seen["files"] == ["refinery-coverage-0.xml", "shop/cart.py"]
    assert seen["settings"] == {"sources": "shop/cart.py", "python.coverage.reportPaths": "refinery-coverage-0.xml"}

def test_scan_single_file_uses_relative_path(project):
    command, _, seen = run_scan(project, str(project / "calculator.py"))

    assert seen["settings"] == {"sources": "calculator.py"}
    assert seen["files"] == ["calculator.py"]

def test_scanner_never_sees_project_settings(project):
    # pysonar reads pyproject.toml, sonar-project.properties and .coveragerc
    # from its base folder, including the program it launches.
    command, _, seen = run_scan(project, ["shop/cart.py", "shop/pricing.py"], tests=["tests/test_cart.py"])

    assert seen["files"] == ["shop/cart.py", "shop/pricing.py", "tests/test_cart.py"]
    assert seen["base_dir"] != project

    # Only the engine's own settings: the file lists, nothing else.
    assert set(seen["settings"]) == {"sources", "tests"}
    # The temporary copy is removed after the scan.
    assert not seen["base_dir"].exists()

def test_source_outside_project_rejected(project, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")

    with pytest.raises(ValueError):
        run_scan(project, str(outside))

    with pytest.raises(ValueError):
        run_scan(project, ["../outside.py"])

def test_scanner_files_kept_in_data_folder(project, data_dir):
    command, _, _ = run_scan(project, ["shop/cart.py"])

    work_dir = Path(command[command.index("--sonar-working-directory") + 1])

    assert work_dir.is_relative_to(data_dir)
    assert Path(command[command.index("--sonar-scanner-metadata-filepath") + 1]).is_relative_to(data_dir)
    assert not (project / ".scannerwork").exists()

@pytest.mark.parametrize("task_url", [
    "http://attacker.example/api/ce/task?id=1",
    "https://localhost:9000/api/ce/task?id=1",
    "http://localhost:9001/api/ce/task?id=1",
])
def test_task_url_on_other_server_rejected(project, task_url):
    # The token is sent to the task URL, so it must be the configured server.
    with pytest.raises(ValueError, match="does not belong"):
        run_scan(project, ["shop/cart.py"], task_url=task_url)

def test_stale_task_file_not_reused(project, data_dir):
    stale = data_dir / "scannerwork" / "shop" / "report-task.txt"
    stale.parent.mkdir(parents=True)
    stale.write_text("ceTaskUrl=http://localhost:9000/api/ce/task?id=old\n", encoding="utf-8")

    def scanner_writes_nothing(command, **kwargs):
        return MagicMock(returncode=0, stderr="")

    with (
        patch("services.sonarqube.sonar_get"),
        patch("services.sonarqube.Path.is_file", return_value=True),
        patch("services.sonarqube.subprocess.run", side_effect=scanner_writes_nothing),
        pytest.raises(FileNotFoundError)
    ):
        run_sonar_scan(["shop/cart.py"], "shop", str(project), "http://localhost:9000")

def failing_response(status_code):
    response = MagicMock(ok=False, status_code=status_code)
    return response

@pytest.mark.parametrize("outcome, message", [
    (requests.exceptions.ConnectionError("refused"), "not reachable at http://localhost:9000"),
    (requests.exceptions.Timeout("slow"), "did not answer"),
    (failing_response(401), "rejected the token"),
    (failing_response(403), "must be a User Token"),
    (failing_response(500), "HTTP 500"),
])
def test_sonarqube_errors_explained(outcome, message):
    kwargs = {"side_effect": outcome} if isinstance(outcome, Exception) else {"return_value": outcome}

    with (
        patch("services.sonar_api.requests.Session.get", **kwargs),
        pytest.raises(SetupError, match=message)
    ):
        get_sonar_issues("http://localhost:9000", "shop", 10)

def test_token_redacted(monkeypatch):
    monkeypatch.setenv("SONAR_TOKEN", "squ_secret123")

    assert redact("auth failed for squ_secret123") == "auth failed for <SONAR_TOKEN>"

def test_scanner_failure_explained(project, monkeypatch):
    import subprocess
    monkeypatch.setenv("SONAR_TOKEN", "squ_secret123")
    error = subprocess.CalledProcessError(1, ["pysonar"], output="", stderr="ERROR: token squ_secret123 invalid")

    with (
        patch("services.sonarqube.sonar_get"),
        patch("services.sonarqube.Path.is_file", return_value=True),
        patch("services.sonarqube.subprocess.run", side_effect=error),
        pytest.raises(SetupError) as raised
    ):
        run_sonar_scan(["shop/cart.py"], "shop", str(project), "http://localhost:9000")

    assert "SonarScanner failed" in str(raised.value)
    assert "squ_secret123" not in str(raised.value)

def test_hung_scanner_stopped(project):
    import subprocess
    timeout = subprocess.TimeoutExpired(cmd="pysonar", timeout=1800)

    with (
        patch("services.sonarqube.sonar_get"),
        patch("services.sonarqube.Path.is_file", return_value=True),
        patch("services.sonarqube.subprocess.run", side_effect=timeout) as mock_run,
        pytest.raises(SetupError, match="did not finish")
    ):
        run_sonar_scan(["shop/cart.py"], "shop", str(project), "http://localhost:9000")

    assert mock_run.call_args.kwargs["timeout"] > 0

def test_scan_stops_when_sonarqube_unreachable(project):
    with (
        patch("services.sonar_api.requests.Session.get", side_effect=requests.exceptions.ConnectionError("refused")),
        patch("services.sonarqube.subprocess.run") as mock_run,
        pytest.raises(SetupError, match="not reachable")
    ):
        run_sonar_scan(["shop/cart.py"], "shop", str(project), "http://localhost:9000")

    mock_run.assert_not_called()

def test_scan_lock_released_after_scan(project, monkeypatch):
    monkeypatch.setattr("services.sonarqube.SCAN_TIMEOUT", 0)

    run_scan(project, ["shop/cart.py"])
    run_scan(project, ["shop/cart.py"])

def test_scan_waits_for_a_running_scan(project, monkeypatch):
    from services.sonarqube import scan_lock

    monkeypatch.setattr("services.sonarqube.SCAN_TIMEOUT", 0)

    with (
        scan_lock(),
        patch("services.sonarqube.sonar_get"),
        patch("services.sonarqube.subprocess.run") as mock_run,
        pytest.raises(SetupError, match="another SonarQube scan"),
    ):
        run_sonar_scan(["shop/cart.py"], "shop", str(project), "http://localhost:9000")

    mock_run.assert_not_called()


# ---------------------------------------------------------------------
# An incomplete issue list is an error, never a result (BUG-01)
# ---------------------------------------------------------------------

def page_of(start, count):
    return [{"key": str(number)} for number in range(start, start + count)]

@pytest.mark.parametrize("pages, message", [
    # More issues than SonarQube can list.
    ([create_response(page_of(0, 500), 10001)], "more than the 10000"),
    # An empty page before the total is reached.
    ([create_response(page_of(0, 500), 501), create_response([], 501)], "500 of 501"),
    # The same page again.
    ([create_response(page_of(0, 500), 501), create_response(page_of(0, 500), 501)], "500 of 501"),
    # No total count.
    ([MagicMock(**{"json.return_value": {"issues": []}})], "no total count"),
])
def test_incomplete_issue_list_raises(pages, message):
    with (
        patch("services.sonar_api.requests.Session.get", side_effect=pages),
        pytest.raises(RuntimeError, match=message)
    ):
        get_sonar_issues("http://localhost:9000", "shop", 10)

@pytest.mark.parametrize("total", [0, 499, 500, 501, 10000])
def test_complete_issue_lists(total):
    pages = [
        create_response(page_of(start, min(500, total - start)), total)
        for start in range(0, max(total, 1), 500)
    ]

    with patch("services.sonar_api.requests.Session.get", side_effect=pages):
        issues = get_sonar_issues("http://localhost:9000", "shop", 10)

    assert len(issues) == total
    assert len({issue["key"] for issue in issues}) == total

def test_issue_repeated_across_pages_counted_once():
    pages = [
        create_response(page_of(0, 500), 501),
        create_response(page_of(499, 2), 501)
    ]

    with patch("services.sonar_api.requests.Session.get", side_effect=pages):
        issues = get_sonar_issues("http://localhost:9000", "shop", 10)

    assert [issue["key"] for issue in issues] == [str(number) for number in range(501)]


def test_long_file_lists_fit(project):
    # BUG-10: 400 names of 90 characters exceed Windows' 32,767-character
    # command line (kept short enough for Windows' 260-character paths).
    names = [f"lib_{number:03d}_{'a' * 80}.py" for number in range(400)] + ["-first.py"]

    for name in names:
        (project / name).write_text("x = 1\n", encoding="utf-8")

    command, _, seen = run_scan(project, names)

    assert seen["settings"]["sources"].split(",") == names
    assert sum(len(part) + 1 for part in command) < 2000

def test_path_with_a_comma_refused_before_scanning(project):
    (project / "part,b.py").write_text("x = 1\n", encoding="utf-8")

    with (
        patch("services.sonarqube.sonar_get"),
        patch("services.sonarqube.Path.is_file", return_value=True),
        patch("services.sonarqube.subprocess.run") as mock_run,
        pytest.raises(ValueError, match="contains a comma")
    ):
        run_sonar_scan(["part,b.py"], "shop", str(project), "http://localhost:9000")

    mock_run.assert_not_called()


def test_every_scan_has_its_own_folder_and_cleans_it_up(project, data_dir):
    # BUG-03: scans with the same project key never share their files.
    _, _, first = run_scan(project, ["shop/cart.py"])
    _, _, second = run_scan(project, ["shop/cart.py"])

    assert first["work_dir"] != second["work_dir"]
    assert first["work_dir"].parent == data_dir / "scannerwork" / "shop"
    assert not first["work_dir"].exists()
    assert not second["work_dir"].exists()

def test_scan_reads_only_its_own_task_file(project, data_dir):
    # A concurrent scan with the same key writes its task file meanwhile.
    def scanner(command, **kwargs):
        other = data_dir / "scannerwork" / "shop" / "scan_other"
        other.mkdir(parents=True, exist_ok=True)
        (other / "report-task.txt").write_text("ceTaskUrl=http://localhost:9000/api/ce/task?id=other\n", encoding="utf-8")

        metadata_path = Path(command[command.index("--sonar-scanner-metadata-filepath") + 1])
        metadata_path.write_text("ceTaskUrl=http://localhost:9000/api/ce/task?id=mine\n", encoding="utf-8")
        return MagicMock(returncode=0, stderr="")

    with (
        patch("services.sonarqube.sonar_get"),
        patch("services.sonarqube.Path.is_file", return_value=True),
        patch("services.sonarqube.subprocess.run", side_effect=scanner)
    ):
        task_url = run_sonar_scan(["shop/cart.py"], "shop", str(project), "http://localhost:9000")

    assert task_url.endswith("id=mine")

def test_sonarqube_scans_waits_and_reads_the_issues():
    from services.sonarqube import SonarQube

    sonar = SonarQube("http://sonar", max_wait_time=60, api_timeout=10, polling_interval=2)

    with (
        patch("services.sonarqube.run_sonar_scan", return_value="task") as scan,
        patch("services.sonarqube.wait_for_analysis") as wait,
        patch("services.sonarqube.get_sonar_issues", return_value=["issue"]) as issues,
        patch("services.sonarqube.get_sonar_details", return_value={}) as details
    ):
        assert sonar.find_issues("root", "shop", ["a.py"], tests=["test_a.py"]) == ["issue"]
        sonar.get_details("shop", ["python:S1"])

    scan.assert_called_once_with(["a.py"], "shop", "root", "http://sonar", ["test_a.py"], None, set())
    wait.assert_called_once_with("task", 60, 10, 2)
    issues.assert_called_once_with("http://sonar", "shop", 10)
    details.assert_called_once_with("http://sonar", "shop", ["python:S1"], 10)

def test_slow_analysis_names_the_setting_to_raise():
    from services.sonarqube import wait_for_analysis

    pending = MagicMock(**{"json.return_value": {"task": {"status": "PENDING"}}})

    with (
        patch("services.sonarqube.sonar_get", return_value=pending),
        patch("services.sonarqube.time.sleep"),
        pytest.raises(TimeoutError, match="0.01 seconds.*max_wait_time")
    ):
        wait_for_analysis("task", 0.01, 10, 0)

def test_default_wait_fits_large_projects():
    from core.config import get_default_config

    assert get_default_config()["max_wait_time"] == 300

def test_runs_with_the_same_key_get_their_own_results(data_dir):
    # SonarQube keeps one result per project key, whichever folder it came from.
    import threading
    import time
    from services.sonarqube import SonarQube

    server = {}
    results = {}
    start = threading.Barrier(2)

    def scan(sources, project_key, project_root, *args):
        server["latest"] = project_root
        return "task"

    def run(folder):
        sonar = SonarQube("http://sonar", 60, 10, 2)
        start.wait()

        with sonar.keep_results("shop"):
            issues = sonar.find_issues(folder, "shop", ["a.py"])
            results[folder] = (issues, sonar.get_details("shop", []))

    with (
        patch("services.sonarqube.run_sonar_scan", side_effect=scan),
        patch("services.sonarqube.wait_for_analysis", side_effect=lambda *args: time.sleep(0.2)),
        patch("services.sonarqube.get_sonar_issues", side_effect=lambda *args: server["latest"]),
        patch("services.sonarqube.get_sonar_details", side_effect=lambda *args: server["latest"])
    ):
        threads = [threading.Thread(target=run, args=(folder,)) for folder in ("A", "B")]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

    assert results == {"A": ("A", "A"), "B": ("B", "B")}

def test_other_keys_do_not_wait(data_dir, monkeypatch):
    from services.sonarqube import SonarQube

    monkeypatch.setattr("services.sonarqube.SCAN_TIMEOUT", 0)
    sonar = SonarQube("http://sonar", 0, 10, 2)

    with sonar.keep_results("shop"), sonar.keep_results("other"):
        with pytest.raises(SetupError, match="same project key"), sonar.keep_results("shop"):
            pass

def test_requests_share_one_connection():
    # On Windows a new connection to "localhost" takes 2 seconds.
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from services.sonar_api import sonar_get

    connections = set()
    cookies = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            connections.add(self.client_address)
            cookies.append(self.headers.get("Cookie"))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.send_header("Set-Cookie", "session=1")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    try:
        for _ in range(3):
            assert sonar_get(f"http://127.0.0.1:{server.server_port}/api", {}, 5).json() == {}
    finally:
        server.shutdown()
        server.server_close()

    assert len(connections) == 1
    # Each request signs in with its own token only.
    assert cookies == [None, None, None]

def test_file_the_scanner_could_not_parse_counts_as_not_analyzed(project):
    """SonarQube counts the lines of a broken Java file, although it found nothing in it."""

    from services.sonarqube import SonarQube

    seen = {}
    scanner = fake_scanner("http://localhost:9000/api/ce/task?id=1", seen)
    logs = ["ERROR: Unable to parse source file : 'shop/cart.py'\nERROR: Parse error at line 2\n", ""]

    def scan(command, **kwargs):
        scanner(command, **kwargs)
        return MagicMock(returncode=0, stdout=logs.pop(0), stderr="")

    def details(*args):
        return {"files": {"shop/cart.py": {"measures": {"lines_of_code": 3}}}}

    sonar = SonarQube("http://localhost:9000", 1, 1, 0)

    with (
        patch("services.sonarqube.subprocess.run", side_effect=scan),
        patch("services.sonarqube.sonar_get"),
        patch("services.sonarqube.wait_for_analysis"),
        patch("services.sonarqube.get_sonar_issues", return_value=[]),
        patch("services.sonarqube.get_sonar_details", side_effect=details)
    ):
        sonar.find_issues(str(project), "shop", ["shop/cart.py"])
        assert sonar.get_details("shop", [])["files"] == {"shop/cart.py": {"measures": {}}}

        # Repaired: the next scan starts from nothing.
        sonar.find_issues(str(project), "shop", ["shop/cart.py"])
        assert sonar.get_details("shop", []) == details()
