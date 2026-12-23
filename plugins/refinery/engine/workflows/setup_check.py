"""
Checks everything the engine needs and tells the user how to fix
what is missing. Used by the check_setup MCP tool.
"""

import logging
import os
import subprocess
import sys
import uuid
import requests
from bootstrap import MINIMUM_PYTHON
from services.sonarqube import get_scanner_path
from core.config import (
    SetupError,
    get_config,
    get_data_dir,
    get_sonar_properties,
    initialize_environment
)
from services.claude import call_llm, find_claude
from services.docker import Docker, ensure_docker
from services.project_image import describe_outdated_images
from services.sonar_api import PermissionDenied, sonar_get
from services.sonar_details import TOKEN_PROBLEM

logger = logging.getLogger(__name__)

def check(name, function):
    """Runs one check. Returns {"name", "ok", "detail"}; never raises."""

    try:
        detail = function()
        return {"name": name, "ok": True, "detail": detail or "OK"}
    except SetupError as error:
        return {"name": name, "ok": False, "detail": str(error)}
    except Exception as error:
        logger.exception("Setup check failed: %s", name)
        return {"name": name, "ok": False, "detail": f"{type(error).__name__}: {error}"}

def check_python():
    # bootstrap.py already refuses an older Python before the server
    # starts; this check keeps the two from disagreeing.
    if sys.version_info < MINIMUM_PYTHON:
        raise SetupError(
            f"Python {'.'.join(map(str, MINIMUM_PYTHON))} or newer is required; "
            f"the MCP server runs on {sys.version.split()[0]}."
        )

    return f"Python {sys.version.split()[0]}"

def check_data_dir():
    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)

    probe = data_dir / f".write-test-{uuid.uuid4().hex}"
    probe.write_text("", encoding="utf-8")
    probe.unlink()

    return str(data_dir)

def check_token():
    initialize_environment()

    return "SONAR_TOKEN is set"

def find_sonarqube_containers():
    """Local containers made from a sonarqube image, as (name, state). Empty if Docker cannot tell."""

    try:
        result = subprocess.run(
            ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.State}}"],
            capture_output=True,
            text=True,
            timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return []

    if result.returncode != 0:
        return []

    containers = []

    for line in result.stdout.splitlines():
        parts = line.split("\t")

        if len(parts) == 3 and parts[1].split("/")[-1].startswith("sonarqube"):
            containers.append((parts[0], parts[2]))

    return containers

def explain_unreachable(base_url, error):
    containers = find_sonarqube_containers()
    running = [name for name, state in containers if state == "running"]

    if running:
        return SetupError(
            f"SonarQube container '{running[0]}' is running, but SonarQube at {base_url} does not answer yet: "
            "it is still starting, which takes a minute or two. Wait and try again. "
            f"If it stays like this, check 'docker logs {running[0]}' and that the port matches the SonarQube URL in the plugin settings."
        )

    if containers:
        name = containers[0][0]
        return SetupError(f"SonarQube container '{name}' is stopped ({containers[0][1]}). Start it with 'docker start {name}'.")

    return SetupError(f"{error} No SonarQube container was found on this machine; the README's Setup section shows a one-command quick start.")

def check_sonarqube():
    config = get_config()
    base_url = get_sonar_properties()["sonar.host.url"]

    try:
        status = sonar_get(f"{base_url}/api/system/status", {}, config["api_timeout"]).json()
    except SetupError as error:
        if isinstance(error.__cause__, requests.exceptions.ConnectionError):
            raise explain_unreachable(base_url, error) from error

        raise

    state = status.get("status")

    if state in ("STARTING", "RESTARTING", "DB_MIGRATION_RUNNING"):
        raise SetupError(f"SonarQube at {base_url} is still starting (status: {state}). Wait a minute and try again.")

    if state == "DB_MIGRATION_NEEDED":
        raise SetupError(f"SonarQube at {base_url} needs a database upgrade. Open {base_url}/setup to run it.")

    if state != "UP":
        raise SetupError(f"SonarQube at {base_url} is not ready (status: {state}). Check its logs, for example 'docker logs sonarqube'.")

    headers = {"Authorization": f"Bearer {os.getenv('SONAR_TOKEN', '')}"}
    valid = sonar_get(f"{base_url}/api/authentication/validate", headers, config["api_timeout"]).json()

    if not valid.get("valid"):
        raise SetupError(f"SonarQube at {base_url} does not accept SONAR_TOKEN. Create a new token of the type User Token under My Account > Security.")

    return f"SonarQube {status.get('version', '')} at {base_url}, token accepted"

def check_ratings():
    """
    Tries to read a measure, like the report does. An analysis token can
    list projects and analyze them, but never read their measures.
    """

    config = get_config()
    base_url = get_sonar_properties()["sonar.host.url"]
    headers = {"Authorization": f"Bearer {os.getenv('SONAR_TOKEN', '')}"}

    found = sonar_get(
        f"{base_url}/api/components/search", headers, config["api_timeout"], {"qualifiers": "TRK", "ps": 1}
    ).json()
    projects = found.get("components") or []

    if not projects:
        return "Not known yet: this can only be checked after the first analysis"

    try:
        sonar_get(
            f"{base_url}/api/measures/component",
            headers,
            config["api_timeout"],
            {"component": projects[0]["key"], "metricKeys": "ncloc"}
        )
    except PermissionDenied as error:
        raise SetupError(f"{TOKEN_PROBLEM} Everything else works; reports only miss these details.") from error

    return "The token can read SonarQube's ratings and measures"

def check_settings():
    get_config()

    return "config.json and the plugin settings are valid"

def check_scanner():
    scanner_path = get_scanner_path()

    if not scanner_path.is_file():
        raise SetupError(f"SonarScanner (pysonar) was not found at {scanner_path}. Install the engine's requirements.")

    return str(scanner_path)

def check_docker():
    ensure_docker()

    detail = "Docker is running. Each project gets its own test sandbox on its first improvement run"
    notice = describe_outdated_images(Docker())

    return f"{detail}. {notice}" if notice else detail

def check_claude():
    path = find_claude()

    result = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)

    if result.returncode != 0:
        raise SetupError(f"'{path} --version' failed: {result.stderr.strip()[:300]}")

    return f"{result.stdout.strip()} at {path}"

def check_claude_sign_in():
    config = get_config()
    answer = call_llm("Reply with the single word OK.", config["llm_timeout"], config.get("llm_model"))

    if not answer.strip():
        raise SetupError("Claude Code returned an empty answer. Run 'claude' in a terminal to check it works.")

    return "Claude Code answered a test prompt"

def check_setup(include_claude_sign_in=True):
    checks = [
        check("Python", check_python),
        check("Data folder", check_data_dir),
        check("Settings", check_settings),
        check("SonarQube token", check_token),
        check("SonarScanner", check_scanner),
        check("Docker", check_docker),
        check("Claude Code CLI", check_claude)
    ]

    token_ok = checks[3]["ok"]

    checks.insert(4, check("SonarQube server", check_sonarqube) if token_ok else {
        "name": "SonarQube server",
        "ok": False,
        "detail": "Skipped until SONAR_TOKEN is set."
    })

    if checks[4]["ok"]:
        # Only the report's details depend on it, so it never makes the
        # engine "not ready".
        checks.insert(5, {**check("SonarQube ratings", check_ratings), "optional": True})

    if include_claude_sign_in and checks[-1]["ok"]:
        checks.append(check("Claude Code sign-in", check_claude_sign_in))

    ready = all(item["ok"] or item.get("optional") for item in checks)

    logger.info("Setup check finished. Ready: %s", ready)

    return {
        "ready": ready,
        "checks": checks,
        "data_dir": str(get_data_dir())
    }
