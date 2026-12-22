import json
import os
import requests
import subprocess
import time
import logging
import sysconfig
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from bootstrap import acquire_lock, SetupFailed
from config import get_data_dir, SetupError
from reporting import get_project_folder_name
from file_manager import resolve_project_path

logger = logging.getLogger(__name__)

SCANNER_WORK_DIR = "scannerwork"
ISSUES_PAGE_SIZE = 500
MAX_ISSUES = 10000
# The first scan downloads a Java runtime, so the limit is generous. It
# only stops a hung scanner from holding the project's run lock forever.
SCAN_TIMEOUT = 1800
SCAN_LOCK_NAME = "scan.lock"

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
    tests=None
):
    """
    sources: one absolute path (analyze_code) or a list of paths relative
    to project_root (project analysis).
    tests: optional list of test file paths. Test files are analyzed with
    test rules, so they are not reported as source code issues.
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
            work_dir, scanner_path, sources, tests, project_key, project_root, base_url
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

def run_scan_in(work_dir, scanner_path, sources, tests, project_key, project_root, base_url):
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
    (settings_dir / "pyproject.toml").write_text(
        create_scan_settings(source_paths, test_paths),
        encoding="utf-8"
    )

    with tempfile.TemporaryDirectory() as copy_dir:
        create_scan_copy(project_root, source_paths + test_paths, copy_dir)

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

    logger.info(
        "SonarScanner completed. Return code: %s",
        result.returncode
    )

    return get_task_url(metadata_path, base_url)

def create_scan_settings(source_paths, test_paths):
    """
    The [tool.sonar] settings with the scanned files. SonarQube separates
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

    try:
        acquire_lock(
            lock_path,
            SCAN_TIMEOUT,
            f"Waited {SCAN_TIMEOUT} seconds for another SonarQube scan to finish. "
            f"Try again later. If no scan is running, delete {lock_path}."
        )
    except SetupFailed as error:
        raise SetupError(str(error)) from error

    try:
        yield
    finally:
        lock_path.unlink(missing_ok=True)

def redact(text):
    # The token must never appear in logs or error messages.
    token = os.getenv("SONAR_TOKEN")

    if text and token:
        return text.replace(token, "<SONAR_TOKEN>")

    return text or ""

class PermissionDenied(SetupError):
    """The token is valid, but may not read what was asked for (HTTP 403)."""

def sonar_get(url, headers, api_timeout, params=None):
    """GET request to SonarQube with errors a user can act on."""

    server = "{0.scheme}://{0.netloc}".format(urlsplit(url))

    try:
        response = requests.get(url, params=params, headers=headers, timeout=api_timeout)
    except requests.exceptions.ConnectionError as error:
        raise SetupError(
            f"SonarQube is not reachable at {server}. Start it (for example "
            "'docker compose up -d') or set SONAR_HOST_URL to its address."
        ) from error
    except requests.exceptions.Timeout as error:
        raise SetupError(
            f"SonarQube at {server} did not answer within {api_timeout} seconds."
        ) from error

    logger.debug("API response status code: %s", response.status_code)

    if response.status_code == 403:
        raise PermissionDenied(
            f"SonarQube at {server} accepts the token, but does not allow it to use "
            f"{urlsplit(url).path} (HTTP 403). Check SONAR_TOKEN: it must be a User Token "
            "of a user who may browse and analyze the project."
        )

    if response.status_code == 401:
        raise SetupError(
            f"SonarQube at {server} rejected the token (HTTP {response.status_code}). "
            "Check SONAR_TOKEN: it must be a valid User Token."
        )

    if not response.ok:
        raise SetupError(
            f"SonarQube at {server} returned HTTP {response.status_code} for {urlsplit(url).path}."
        )

    return response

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
            raise TimeoutError("Analysis waiting time exceeded.")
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

def get_issue_file_path(issue, project_key):
    # A component key looks like "project_key:shop/cart.py".
    # The project key itself may contain ":", so the known prefix is removed
    # instead of splitting on the first ":".
    component = issue.get("component", "")
    prefix = f"{project_key}:"

    if not component.startswith(prefix):
        return None

    return component[len(prefix):]