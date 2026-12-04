import os
import requests
import subprocess
import time
import logging
import sys
from pathlib import Path
from urllib.parse import urlsplit
from config import get_data_dir
from reporting import get_project_folder_name

logger = logging.getLogger(__name__)

SCANNER_WORK_DIR = "scannerwork"
ISSUES_PAGE_SIZE = 500
MAX_ISSUES = 10000

def join_scanner_paths(paths):
    # SonarScanner accepts several paths separated by commas.
    if isinstance(paths, str):
        return paths

    return ",".join(paths)

def run_sonar_scan(
    sources,
    project_key: str,
    project_root: str,
    base_url: str,
    tests=None
):
    """
    sources: one path (v1.0) or a list of paths relative to project_root (v2.0).
    tests: optional list of test file paths. Test files are analyzed with
    test rules, so they are not reported as source code issues.
    Returns the URL of the SonarQube task that processes the analysis.

    The scanner's working files are kept in the data folder, so no
    .scannerwork folder is written into the user's project.
    """

    logger.info("Starting SonarScanner analysis.")

    scanner_name = "pysonar.exe" if os.name == "nt" else "pysonar"

    scanner_path = Path(sys.executable).parent / scanner_name

    if not scanner_path.is_file():
        raise FileNotFoundError(
            f"SonarScanner executable not found: {scanner_path}"
        )

    logger.debug("SonarScanner executable: %s", scanner_path)

    work_dir = get_data_dir() / SCANNER_WORK_DIR / get_project_folder_name(project_key)
    work_dir.mkdir(parents=True, exist_ok=True)

    metadata_path = work_dir / "report-task.txt"

    # A task file left from an earlier run must never be read as this one.
    metadata_path.unlink(missing_ok=True)

    command = [
        str(scanner_path),
        "--sonar-project-key", project_key,
        "--sonar-sources", join_scanner_paths(sources),
        "--sonar-project-base-dir", project_root,
        "--sonar-host-url", base_url,
        "--sonar-working-directory", str(work_dir / "work"),
        "--sonar-scanner-metadata-filepath", str(metadata_path)
    ]

    if tests:
        command += ["--sonar-tests", join_scanner_paths(tests)]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=True
        )

    except subprocess.CalledProcessError as error:
        logger.error("SonarScanner failed: %s", error)
        logger.error("Scanner stdout:\n%s", error.stdout)
        logger.error("Scanner stderr:\n%s", error.stderr)
        raise

    logger.debug(result.stderr)

    logger.info(
        "SonarScanner completed. Return code: %s",
        result.returncode
    )

    return get_task_url(metadata_path, base_url)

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
        try:
            response = requests.get(task_url, headers=headers, timeout=api_timeout)
            response.raise_for_status()
        except requests.exceptions.RequestException as error:
            logger.error("Analysis request failed: %s", error)
            raise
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
    page = 1

    # The API returns at most ISSUES_PAGE_SIZE issues per request,
    # so the pages are requested until all issues are collected.
    while True:
        params = {
            "componentKeys": project_key,
            "resolved": "false",
            "ps": ISSUES_PAGE_SIZE,
            "p": page
        }

        try:
            response = requests.get(url, params=params, headers=headers, timeout=api_timeout)
            logger.debug("API response status code: %s", response.status_code)
            response.raise_for_status()
        except requests.exceptions.RequestException as error:
            logger.error("Failed to retrieve SonarQube issues: %s", error)
            raise

        data = response.json()
        page_issues = data["issues"]
        issues.extend(page_issues)

        total = data.get("paging", {}).get("total", len(issues))

        if not page_issues or len(issues) >= total:
            break

        # SonarQube does not return results beyond the first 10,000 issues.
        if page * ISSUES_PAGE_SIZE >= MAX_ISSUES:
            logger.warning(
                "Issue limit reached. Retrieved %s of %s issues.",
                len(issues),
                total
            )
            break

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