import json
import os
import re
import subprocess
import time
import logging
import sysconfig
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from bootstrap import file_lock, SetupFailed
from core.config import get_data_dir, SetupError
from core.paths import get_project_folder_name
from core.services import CodeAnalyzer
from services.file_manager import resolve_project_path
from services.sonar_api import sonar_get
from services.sonar_details import get_sonar_details

logger = logging.getLogger(__name__)

SCANNER_WORK_DIR = "scannerwork"
ISSUES_PAGE_SIZE = 500
MAX_ISSUES = 10000
# The first scan downloads a Java runtime, so the limit is generous. It
# only stops a hung scanner from holding the project's run lock forever.
SCAN_TIMEOUT = 1800
# Not scan.lock: older versions take that file itself for a lock.
SCAN_LOCK_NAME = "scanner.lock"
RESULTS_LOCK_NAME = "results.lock"

def to_relative_paths(paths, project_root):
    """Accepts one path or a list; absolute paths must be inside project_root."""

    if paths is None:
        return []

    if isinstance(paths, (str, Path)):
        paths = [paths]

    root_path = Path(project_root).resolve()
    relative_paths = []

    for path in paths:
        path = Path(path)

        if path.is_absolute():
            path = path.resolve().relative_to(root_path)

        relative_paths.append(path.as_posix())

    return relative_paths

def create_scan_copy(project_root, relative_paths, copy_dir):
    """
    Copies only the given Python files. The scanner reads settings such as
    the Java program to launch from pyproject.toml, sonar-project.properties
    and .coveragerc in its base folder. The analyzed project is not trusted,
    so the scanner never sees any of its files except the code.
    """

    for relative_path in relative_paths:
        destination = Path(copy_dir) / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(resolve_project_path(project_root, relative_path), destination)

# The only place where some analyzers say that a file is broken: they
# still count its lines, and no issue would make it look perfect.
UNPARSED_FILE = re.compile(r"Unable to parse source file : '(.+)'")

def get_scanner_path():
    """
    pysonar is installed as a script of the Python environment that runs
    the engine. The scripts folder is asked from Python itself: it is not
    always the folder of the executable (the plugin starts the server
    through venv/bin/python on every system, while Windows keeps scripts
    in venv/Scripts).
    """

    scanner_name = "pysonar.exe" if os.name == "nt" else "pysonar"

    return Path(sysconfig.get_path("scripts")) / scanner_name

def run_sonar_scan(
    sources,
    project_key: str,
    project_root: str,
    base_url: str,
    tests=None,
    coverage=None,
    unparsed=None
):
    """
    sources: one absolute path (analyze_code) or a list of paths relative
    to project_root (project analysis).
    tests: optional list of test file paths. Test files are analyzed with
    test rules, so they are not reported as source code issues.
    coverage: optional, SonarQube setting → content of the coverage file.
    unparsed: optional set, filled with the files the scanner could not
    parse, as relative paths.
    Returns the URL of the SonarQube task that processes the analysis.

    The scanner runs on a copy of the Python files (see create_scan_copy)
    and keeps its working files in the data folder, so the project's own
    settings files are never read and nothing is written into the project.
    """

    logger.info("Starting SonarScanner analysis.")

    # A clear "not reachable" message beats the scanner's own error output.
    sonar_get(f"{base_url}/api/system/status", {}, 10)

    scanner_path = get_scanner_path()

    if not scanner_path.is_file():
        raise SetupError(
            f"SonarScanner (pysonar) was not found at {scanner_path}. "
            "Install the engine's requirements into the Python that runs the MCP server."
        )

    logger.debug("SonarScanner executable: %s", scanner_path)

    project_dir = get_data_dir() / SCANNER_WORK_DIR / get_project_folder_name(project_key)
    project_dir.mkdir(parents=True, exist_ok=True)

    # A folder of its own for every scan (BUG-03): two scans of projects
    # with the same key, or a scan that runs while an earlier one is
    # still cleaning up, never share settings, working files or the task
    # file, so a scan can never read another scan's task URL.
    work_dir = Path(tempfile.mkdtemp(prefix="scan_", dir=project_dir))

    try:
        return run_scan_in(
            work_dir, scanner_path, sources, tests, project_key, project_root, base_url, coverage or {}, unparsed
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

def run_scan_in(
    work_dir, scanner_path, sources, tests, project_key, project_root, base_url, coverage, unparsed=None
):
    metadata_path = work_dir / "report-task.txt"

    source_paths = to_relative_paths(sources, project_root)
    test_paths = to_relative_paths(tests, project_root)

    # A pyproject.toml owned by the engine replaces the project's own;
    # pysonar expects the folder that contains it. The file lists go in
    # it, not on the command line, which Windows limits to 32,767
    # characters and where a path starting with "-" reads as an option
    # (BUG-10). pysonar passes them on to the scanner engine through its
    # standard input, which has no such limit.
    settings_dir = work_dir / "settings"
    settings_dir.mkdir(exist_ok=True)
    coverage_files = {setting: f"refinery-coverage-{number}.xml" for number, setting in enumerate(coverage)}
    (settings_dir / "pyproject.toml").write_text(
        create_scan_settings(source_paths, test_paths, coverage_files),
        encoding="utf-8"
    )

    with tempfile.TemporaryDirectory() as copy_dir:
        create_scan_copy(project_root, source_paths + test_paths, copy_dir)

        for setting, name in coverage_files.items():
            (Path(copy_dir) / name).write_text(coverage[setting], encoding="utf-8")

        command = [
            str(scanner_path),
            "--sonar-project-key", project_key,
            "--sonar-project-base-dir", copy_dir,
            "--toml-path", str(settings_dir),
            "--sonar-host-url", base_url,
            "--sonar-working-directory", str(work_dir / "work"),
            "--sonar-scanner-metadata-filepath", str(metadata_path)
        ]

        try:
            with scan_lock():
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=True,
                    timeout=SCAN_TIMEOUT
                )
        except subprocess.TimeoutExpired as error:
            raise SetupError(
                f"SonarScanner did not finish within {SCAN_TIMEOUT} seconds. "
                "Check that SonarQube is running, then try again."
            ) from error
        except subprocess.CalledProcessError as error:
            logger.error("SonarScanner failed: %s", error)
            logger.error("Scanner stdout:\n%s", redact(error.stdout))
            logger.error("Scanner stderr:\n%s", redact(error.stderr))
            raise SetupError(
                f"SonarScanner failed (exit code {error.returncode}). "
                f"Last output:\n{redact((error.stdout or '') + (error.stderr or ''))[-1500:]}"
            ) from error

    logger.debug(result.stderr)

    if unparsed is not None:
        unparsed.update(UNPARSED_FILE.findall(f"{result.stdout}\n{result.stderr}"))

    logger.info(
        "SonarScanner completed. Return code: %s",
        result.returncode
    )

    return get_task_url(metadata_path, base_url)

def create_scan_settings(source_paths, test_paths, coverage_files):
    """
    The [tool.sonar] settings with the scanned files. coverage_files:
    SonarQube setting → name of the coverage file. SonarQube separates
    paths with commas, so a path that contains one cannot be scanned and
    is refused before anything runs.
    """

    with_comma = [path for path in source_paths + test_paths if "," in path]

    if with_comma:
        raise ValueError(
            f"SonarQube cannot scan files whose path contains a comma: {', '.join(with_comma[:5])}. "
            "Rename them or leave them out with the exclude setting."
        )

    def toml_string(paths):
        # A JSON string is a valid TOML basic string.
        return json.dumps(",".join(paths), ensure_ascii=False)

    lines = ["[tool.sonar]", "sources = " + toml_string(source_paths)]

    if test_paths:
        lines.append("tests = " + toml_string(test_paths))

    # The section's name already stands for "sonar.".
    lines += [
        f"{json.dumps(setting.removeprefix('sonar.'))} = {toml_string([name])}"
        for setting, name in coverage_files.items()
    ]

    return "\n".join(lines) + "\n"

@contextmanager
def scan_lock():
    """
    One scanner run at a time for all projects. Every scan unpacks the
    scanner's Java runtime into the same cache folder (~/.sonar/cache),
    and two scans that start together can fail there ("Failed to prepare
    unzip directory"). The project run lock only keeps runs on the same
    project apart.
    """

    lock_path = get_data_dir() / SCANNER_WORK_DIR / SCAN_LOCK_NAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    with wait_for_lock(
        lock_path,
        SCAN_TIMEOUT,
        f"Waited {SCAN_TIMEOUT} seconds for another SonarQube scan to finish. Try again later."
    ):
        yield

@contextmanager
def wait_for_lock(lock_path, timeout, busy_message):
    try:
        with file_lock(lock_path, timeout, busy_message):
            yield
    except SetupFailed as error:
        raise SetupError(str(error)) from error

def redact(text):
    # The token must never appear in logs or error messages.
    token = os.getenv("SONAR_TOKEN")

    if text and token:
        return text.replace(token, "<SONAR_TOKEN>")

    return text or ""

def is_same_server(url, base_url):
    task = urlsplit(url)
    server = urlsplit(base_url)

    return (task.scheme, task.netloc) == (server.scheme, server.netloc)

def get_task_url(metadata_path, base_url):
    """
    Reads the task URL written by the scanner. The token is sent to this
    URL, so it must point at the configured SonarQube server.
    """

    with open(metadata_path, "r", encoding="utf-8") as file:
        for line in file:
            if line.startswith("ceTaskUrl="):
                task_url = line.split("=", 1)[1].strip()

                if not is_same_server(task_url, base_url):
                    raise ValueError(
                        f"Analysis task URL does not belong to the SonarQube server {base_url}."
                    )

                return task_url

    raise ValueError("Analysis task URL not found.")

def wait_for_analysis(task_url, max_wait_time, api_timeout, polling_interval):
    logger.info("Waiting for SonarQube analysis to complete.")
    token = os.getenv("SONAR_TOKEN")
    headers = {"Authorization": f"Bearer {token}"}
    start_time = time.monotonic() 
    while True:
        elapsed_time = time.monotonic() - start_time
        if elapsed_time >= max_wait_time:
            raise TimeoutError(
                f"SonarQube did not finish processing the analysis within {max_wait_time} seconds. "
                "Try again, or raise max_wait_time in your config.json."
            )
        response = sonar_get(task_url, headers, api_timeout)
        task_info = response.json()
        status = task_info["task"]["status"]
        logger.debug("Analysis status: %s", status)
        if status == "SUCCESS":
            logger.info(
                "SonarQube analysis completed successfully in %.2f seconds.",
                time.monotonic() - start_time
            )
            return status
        elif status in ["FAILED", "CANCELED"]:
            raise RuntimeError("SonarQube analysis failed or was canceled.")
        elif status in ["PENDING", "IN_PROGRESS"]:
            time.sleep(polling_interval)
        else:
            raise ValueError(f"Unknown analysis status: {status}")
   
def get_sonar_issues(base_url, project_key, api_timeout):
    logger.info("Retrieving SonarQube issues for project: %s", project_key)
    url = f"{base_url}/api/issues/search"

    token = os.getenv("SONAR_TOKEN")
    headers = {"Authorization": f"Bearer {token}"}

    issues = []
    seen_keys = set()
    page = 1

    # The API returns at most ISSUES_PAGE_SIZE issues per request, so the
    # pages are requested until all issues are collected. A list that is
    # not provably complete is an error, never a result: one missing
    # issue could be the only one in a changed file (BUG-01).
    while True:
        params = {
            "componentKeys": project_key,
            "resolved": "false",
            "ps": ISSUES_PAGE_SIZE,
            "p": page
        }

        response = sonar_get(url, headers, api_timeout, params)

        data = response.json()
        page_issues = data.get("issues")
        total = (data.get("paging") or {}).get("total")

        if not isinstance(page_issues, list) or not isinstance(total, int):
            raise RuntimeError(
                "SonarQube's issue list has no issues or no total count, so it cannot be "
                "shown to be complete. Check the SonarQube server version, then try again."
            )

        # SonarQube does not return results beyond the first 10,000 issues.
        if total > MAX_ISSUES:
            raise RuntimeError(
                f"SonarQube reports {total} issues, more than the {MAX_ISSUES} it can list. "
                "Narrow the analysis with the exclude setting, then try again."
            )

        new_issues = 0

        for issue in page_issues:
            key = issue.get("key")

            if key is not None and key in seen_keys:
                continue

            if key is not None:
                seen_keys.add(key)

            issues.append(issue)
            new_issues += 1

        if len(issues) >= total:
            break

        if new_issues == 0:
            raise RuntimeError(
                f"SonarQube listed {len(issues)} of {total} issues and then stopped "
                "(an empty or repeated page). The issues may have changed during the "
                "request; run the analysis again."
            )

        page += 1

    logger.info("Retrieved %s SonarQube issues.", len(issues))
    return issues

class SonarQube(CodeAnalyzer):
    def __init__(self, url, max_wait_time, api_timeout, polling_interval):
        self.url = url
        self.max_wait_time = max_wait_time
        self.api_timeout = api_timeout
        self.polling_interval = polling_interval
        # Files the scanner could not parse in the last analysis.
        self.unparsed = set()

    @contextmanager
    def keep_results(self, project_key):
        lock_path = get_data_dir() / SCANNER_WORK_DIR / get_project_folder_name(project_key) / RESULTS_LOCK_NAME
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        timeout = SCAN_TIMEOUT + self.max_wait_time

        with wait_for_lock(
            lock_path,
            timeout,
            f"Waited {timeout} seconds for another run with the same project key ({project_key}). Try again later, "
            "or give this project a key of its own."
        ):
            yield

    def find_issues(self, project_root, project_key, sources, tests=None, coverage=None):
        self.unparsed = set()
        task_url = run_sonar_scan(sources, project_key, project_root, self.url, tests, coverage, self.unparsed)
        wait_for_analysis(task_url, self.max_wait_time, self.api_timeout, self.polling_interval)

        return get_sonar_issues(self.url, project_key, self.api_timeout)

    def get_details(self, project_key, rule_keys):
        details = get_sonar_details(self.url, project_key, rule_keys, self.api_timeout)

        # Without measures, a file counts as not analyzed.
        for path in self.unparsed:
            if path in details["files"]:
                details["files"][path] = {**details["files"][path], "measures": {}}

        return details
