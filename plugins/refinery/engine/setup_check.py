"""
Checks everything the engine needs and tells the user how to fix
what is missing. Used by the check_setup MCP tool.
"""

import logging
import os
import subprocess
import sys
import uuid
import config
from bootstrap import MINIMUM_PYTHON
from sonar import get_scanner_path
from config import (
    SetupError,
    get_config,
    get_data_dir,
    get_sonar_properties,
    initialize_environment
)
from llm import call_llm, find_claude
from sandbox_image import ensure_docker, image_exists
from sonar import sonar_get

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

    if config.token_source in (None, "environment"):
        return "SONAR_TOKEN is set (from the plugin settings or the environment)"

    return f"SONAR_TOKEN is set (from {config.token_source})"

def check_sonarqube():
    config = get_config()
    base_url = get_sonar_properties()["sonar.host.url"]

    status = sonar_get(f"{base_url}/api/system/status", {}, config["api_timeout"]).json()

    if status.get("status") != "UP":
        raise SetupError(f"SonarQube at {base_url} is not ready yet (status: {status.get('status')}). Wait a minute and try again.")

    headers = {"Authorization": f"Bearer {os.getenv('SONAR_TOKEN', '')}"}
    valid = sonar_get(f"{base_url}/api/authentication/validate", headers, config["api_timeout"]).json()

    if not valid.get("valid"):
        raise SetupError(f"SonarQube at {base_url} does not accept SONAR_TOKEN. Create a new token under My Account > Security.")

    return f"SonarQube {status.get('version', '')} at {base_url}, token accepted"

def check_scanner():
    scanner_path = get_scanner_path()

    if not scanner_path.is_file():
        raise SetupError(f"SonarScanner (pysonar) was not found at {scanner_path}. Install the engine's requirements.")

    return str(scanner_path)

def check_docker():
    ensure_docker()

    image = get_config()["sandbox"]["image"]

    if image_exists(image):
        return f"Docker is running, sandbox image {image} is ready"

    return f"Docker is running; sandbox image {image} will be built on the first run"

def check_claude():
    path = find_claude()

    result = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)

    if result.returncode != 0:
        raise SetupError(f"'{path} --version' failed: {result.stderr.strip()[:300]}")

    return f"{result.stdout.strip()} at {path}"

def check_claude_sign_in():
    answer = call_llm("Reply with the single word OK.", get_config()["llm_timeout"])

    if not answer.strip():
        raise SetupError("Claude Code returned an empty answer. Run 'claude' in a terminal to check it works.")

    return "Claude Code answered a test prompt"

def check_setup(include_claude_sign_in=True):
    checks = [
        check("Python", check_python),
        check("Data folder", check_data_dir),
        check("SonarQube token", check_token),
        check("SonarScanner", check_scanner),
        check("Docker", check_docker),
        check("Claude Code CLI", check_claude)
    ]

    token_ok = checks[2]["ok"]

    checks.insert(3, check("SonarQube server", check_sonarqube) if token_ok else {
        "name": "SonarQube server",
        "ok": False,
        "detail": "Skipped until SONAR_TOKEN is set."
    })

    if include_claude_sign_in and checks[-1]["ok"]:
        checks.append(check("Claude Code sign-in", check_claude_sign_in))

    ready = all(item["ok"] for item in checks)

    logger.info("Setup check finished. Ready: %s", ready)

    return {
        "ready": ready,
        "checks": checks,
        "data_dir": str(get_data_dir())
    }
