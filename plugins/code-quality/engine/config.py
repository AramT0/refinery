"""
Settings and data locations.

- Defaults ship with the engine in config.json and sonar-project.properties.
- User settings override them from the data folder (config.json,
  sonar-project.properties, .env).
- A project can override a few safe settings in .code-quality.json
  at its root, e.g. a different threshold.

The data folder holds backups, reports and scanner files, so nothing
is written into the engine folder or the analyzed project:
- CODE_QUALITY_HOME, when set
- Windows: %LOCALAPPDATA%\\code-quality
- macOS: ~/Library/Application Support/code-quality
- Linux: $XDG_DATA_HOME/code-quality or ~/.local/share/code-quality
"""

import json
import logging
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

ENGINE_ROOT = Path(__file__).resolve().parent

APP_FOLDER_NAME = "code-quality"
PROJECT_CONFIG_NAME = ".code-quality.json"

# Settings a project may change for itself. Anything that decides how
# code is run or installed (sandbox image, dependency installation,
# limits, LLM timeouts) stays with the user, because the project's files
# are not trusted.
PROJECT_SETTINGS = {
    "threshold": int,
    "max_attempts": int,
    "max_files_per_run": int,
    "severity_weights": dict,
    "test_timeout": int,
    "project_test_timeout": int,
    # Excluding files only narrows what is scored and changed.
    "exclude": list
}

SEVERITIES = {"BLOCKER", "HIGH", "MEDIUM", "LOW", "INFO"}

class SetupError(RuntimeError):
    """A setup problem with a message that tells the user how to fix it."""

def get_data_dir():
    configured = os.getenv("CODE_QUALITY_HOME")

    if configured:
        return Path(configured).expanduser().resolve()

    if os.name == "nt":
        base = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")

    return base / APP_FOLDER_NAME

def get_env_files():
    """
    .env files in the order they are loaded. The first value found for a
    variable wins, and variables already set in the environment (for
    example in the MCP server registration) win over all files.
    """

    files = []

    configured = os.getenv("CODE_QUALITY_ENV")

    if configured:
        files.append(Path(configured).expanduser())

    files.append(get_data_dir() / ".env")

    # A source checkout keeps .env in the repository root
    # (<repo>/plugins/code-quality/engine).
    files.append(ENGINE_ROOT.parents[2] / ".env")

    return files

# Variables the plugin passes from its settings. An option the user left
# empty arrives as an empty string (or, in some versions, as the
# unreplaced "${user_config...}" text); both mean "not set".
PLUGIN_VARIABLES = ("SONAR_TOKEN", "SONAR_HOST_URL", "CLAUDE_PATH", "CODE_QUALITY_HOME")

def clear_unset_variables():
    for name in PLUGIN_VARIABLES:
        value = os.environ.get(name)

        if value is not None and (not value.strip() or value.startswith("${")):
            del os.environ[name]

# Where SONAR_TOKEN came from, recorded the first time it is found:
# "environment" (plugin settings or the process environment) or the
# path of the .env file. Reported by check_setup.
token_source = None

def initialize_environment():
    global token_source

    clear_unset_variables()

    if token_source is None and os.getenv("SONAR_TOKEN"):
        token_source = "environment"

    for env_path in get_env_files():
        if env_path.is_file():
            load_dotenv(env_path, override=False)
            logger.debug("Environment file loaded: %s", env_path)

            if token_source is None and os.getenv("SONAR_TOKEN"):
                token_source = str(env_path)

    if not os.getenv("SONAR_TOKEN"):
        raise SetupError(
            "SONAR_TOKEN is not configured. Create a token in SonarQube "
            "(My Account > Security) and enter it in the plugin settings "
            "(run /plugin, open code-quality and choose Configure), or set "
            f"SONAR_TOKEN in {get_data_dir() / '.env'}."
        )

def read_properties(properties_path):
    properties = {}

    with open(properties_path, "r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()

            if not line or line.startswith("#") or "=" not in line:
                continue

            key, value = line.split("=", 1)
            properties[key.strip()] = value.strip()

    return properties

def get_sonar_properties():
    properties = read_properties(ENGINE_ROOT / "sonar-project.properties")

    user_properties = get_data_dir() / "sonar-project.properties"

    if user_properties.is_file():
        properties.update(read_properties(user_properties))

    if os.getenv("SONAR_HOST_URL"):
        properties["sonar.host.url"] = os.environ["SONAR_HOST_URL"]

    properties["sonar.host.url"] = properties["sonar.host.url"].rstrip("/")

    return properties

def merge_settings(base, override):
    merged = dict(base)

    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_settings(merged[key], value)
        else:
            merged[key] = value

    return merged

def read_json_settings(settings_path):
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SetupError(f"Settings file cannot be read: {settings_path} ({error})") from error

    if not isinstance(settings, dict):
        raise SetupError(f"Settings file must contain a JSON object: {settings_path}")

    return settings

def is_valid_project_setting(key, value):
    expected_type = PROJECT_SETTINGS[key]

    # bool is a subclass of int, so it is rejected for number settings.
    if expected_type is int:
        return isinstance(value, int) and not isinstance(value, bool) and value > 0

    if key == "severity_weights":
        return (
            isinstance(value, dict)
            and set(value) <= SEVERITIES
            and all(isinstance(weight, int) and not isinstance(weight, bool) and weight >= 0 for weight in value.values())
        )

    if key == "exclude":
        return is_valid_exclude(value)

    return isinstance(value, expected_type)

def is_valid_exclude(value):
    # Relative glob patterns only, e.g. "typing_tests/*".
    return isinstance(value, list) and all(
        isinstance(pattern, str)
        and pattern.strip()
        and not pattern.startswith(("/", "\\"))
        and ":" not in pattern
        and ".." not in pattern.replace("\\", "/").split("/")
        for pattern in value
    )

def read_project_settings(project_root):
    settings_path = Path(project_root) / PROJECT_CONFIG_NAME

    if not settings_path.is_file():
        return {}

    settings = read_json_settings(settings_path)
    accepted = {}

    for key, value in settings.items():
        if key not in PROJECT_SETTINGS:
            logger.warning("Project setting ignored, not allowed: %s", key)
            continue

        if not is_valid_project_setting(key, value):
            raise SetupError(f"Invalid value for {key} in {settings_path}: {value!r}")

        accepted[key] = value

    if "threshold" in accepted and accepted["threshold"] > 100:
        raise SetupError(f"threshold must be between 1 and 100 in {settings_path}")

    if accepted:
        logger.info("Project settings applied: %s", sorted(accepted))

    return accepted

# A project may lower these limits but never raise them above the
# user's own settings: a cloned repository should not be able to make
# a run longer or more expensive than the user allows.
CAPPED_PROJECT_SETTINGS = (
    "max_attempts",
    "max_files_per_run",
    "test_timeout",
    "project_test_timeout"
)

def cap_project_settings(project_settings, config):
    capped = dict(project_settings)

    for key in CAPPED_PROJECT_SETTINGS:
        if key in capped and key in config and capped[key] > config[key]:
            logger.warning(
                "Project setting %s=%s is above the user limit %s; using %s.",
                key,
                capped[key],
                config[key],
                config[key]
            )
            capped[key] = config[key]

    return capped

def get_config(project_root=None):
    config = read_json_settings(ENGINE_ROOT / "config.json")

    user_config = get_data_dir() / "config.json"

    if user_config.is_file():
        config = merge_settings(config, read_json_settings(user_config))

    if not is_valid_exclude(config.get("exclude", [])):
        raise SetupError("exclude must be a list of relative path patterns, e.g. [\"docs/*\"].")

    if project_root is not None:
        project_settings = cap_project_settings(read_project_settings(project_root), config)

        # A project's patterns are added to the user's, not swapped for them.
        if "exclude" in project_settings:
            project_settings["exclude"] = config.get("exclude", []) + project_settings["exclude"]

        config = merge_settings(config, project_settings)

    return config
