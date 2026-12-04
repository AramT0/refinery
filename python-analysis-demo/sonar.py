import os
import requests
import subprocess
import time
import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

def run_sonar_scan(
    source_file_path: str,
    project_key: str,
    project_root: str,
    base_url: str
):
    logger.info("Starting SonarScanner analysis.")

    scanner_name = "pysonar.exe" if os.name == "nt" else "pysonar"

    scanner_path = Path(sys.executable).parent / scanner_name

    if not scanner_path.is_file():
        raise FileNotFoundError(
            f"SonarScanner executable not found: {scanner_path}"
        )

    logger.debug("SonarScanner executable: %s", scanner_path)

    try:
        result = subprocess.run(
            [
                str(scanner_path),
                "--sonar-project-key", project_key,
                "--sonar-sources", source_file_path,
                "--sonar-project-base-dir", project_root,
                "--sonar-host-url", base_url
            ],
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

def get_task_url(project_root: str) -> str:
    task_file_path = (
        Path(project_root) / ".scannerwork" / "report-task.txt"
    )

    with open(task_file_path, "r", encoding="utf-8") as file:
        for line in file:
            if line.startswith("ceTaskUrl="):
                result = line.split("=", 1)
                result = result[1].strip()
                return result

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

    params = {
        "componentKeys": project_key,
        "resolved": "false"
    }
              
    token = os.getenv("SONAR_TOKEN")
    headers = {"Authorization": f"Bearer {token}"}
    try:
        response = requests.get(url, params=params, headers=headers, timeout=api_timeout)
        logger.debug("API response status code: %s", response.status_code)
        response.raise_for_status()
    except requests.exceptions.RequestException as error:
        logger.error("Failed to retrieve SonarQube issues: %s", error)
        raise
        
    data = response.json()
    issues = data["issues"]
    logger.info("Retrieved %s SonarQube issues.", len(issues))
    return issues