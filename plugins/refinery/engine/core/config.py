"""
Settings and data locations.

- Defaults ship with the engine in config.json.
- User settings override them from config.json in the data folder.
- A project can override a few safe settings in .refinery.json
  at its root, e.g. a different threshold.
- SONAR_TOKEN and SONAR_HOST_URL come only from the environment, which
  the plugin fills from its settings.
- The threshold and severity weights can also be set in the plugin
  settings (REFINERY_THRESHOLD, REFINERY_WEIGHT_*). Those win over
  config.json; a project's .refinery.json still wins over them.

Data lives in two places, both chosen without asking the OS:
- The plugin's data folder holds what belongs to the user: config.json,
  proposals waiting for review and scanner work files. Claude Code
  passes it as CLAUDE_PLUGIN_DATA; REFINERY_HOME overrides it.
- <project>/.refinery/ holds what belongs to a project: reports,
  backups and the run lock.
"""

import difflib
import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

ENGINE_ROOT = Path(__file__).resolve().parent.parent

APP_FOLDER_NAME = ".refinery"
PROJECT_CONFIG_NAME = ".refinery.json"
DEFAULT_SONAR_HOST_URL = "http://localhost:9000"

def get_engine_version():
    """The version in the plugin's manifest, e.g. "0.50.0"; "unknown" when the engine runs without it."""

    try:
        manifest = json.loads((ENGINE_ROOT.parent / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        return str(manifest["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"

# Settings a project may change for itself. Anything that decides how
# code is run or installed (sandbox image, dependency installation,
# limits, LLM timeouts) stays with the user, because the project's files
# are not trusted.
PROJECT_SETTINGS = {
    "threshold": int,
    "max_attempts": int,
    "max_files_per_run": int,
    "severity_weights": dict,
    "project_test_timeout": int,
    # Excluding files only narrows what is scored and changed.
    "exclude": list,
    # Only a file inside the project, and only read for its line numbers.
    "coverage_report": str
}

SEVERITIES = {"BLOCKER", "HIGH", "MEDIUM", "LOW", "INFO"}

class SetupError(RuntimeError):
    """A setup problem with a message that tells the user how to fix it."""

def get_data_dir():
    for name in ("REFINERY_HOME", "CLAUDE_PLUGIN_DATA"):
        value = os.getenv(name, "")

        if value.strip() and not value.startswith("${"):
            return Path(value).expanduser().resolve()

    # Outside the plugin: development and the integration scripts.
    return Path.home() / APP_FOLDER_NAME

def get_project_data_dir(project_root, *parts):
    """
    <project>/.refinery/<parts>, created when needed. A .gitignore inside
    keeps the folder out of git without touching the project's own.
    """

    base = Path(project_root).resolve() / APP_FOLDER_NAME

    # A cloned repository could ship .refinery, or a folder in it, as a
    # link to another place on the disk; nothing is written through one.
    if base.is_symlink() or base.is_junction():
        raise SetupError(f"{base} is a link. Delete it, so Refinery can keep the project's data there.")

    base.mkdir(exist_ok=True)

    ignore_file = base / ".gitignore"

    if not ignore_file.exists() and not ignore_file.is_symlink():
        ignore_file.write_text("# Created by Refinery: keeps this folder out of git.\n*\n", encoding="utf-8")

    folder = base.joinpath(*parts)
    folder.mkdir(parents=True, exist_ok=True)

    if not folder.resolve().is_relative_to(base):
        raise SetupError(f"{folder} leads outside {base}. Delete it, so Refinery can keep the project's data there.")

    return folder

# Variables the plugin passes from its settings. An option the user left
# empty arrives as an empty string (or, in some versions, as the
# unreplaced "${user_config...}" text); both mean "not set".
PLUGIN_VARIABLES = ("SONAR_TOKEN", "SONAR_HOST_URL", "CLAUDE_PATH", "REFINERY_HOME")

def clear_unset_variables():
    for name in PLUGIN_VARIABLES:
        value = os.environ.get(name)

        if value is not None and (not value.strip() or value.startswith("${")):
            del os.environ[name]

def is_unset_option(value):
    return value is None or not value.strip() or value.startswith("${")

# Score settings the user can change in the plugin settings
# (/plugin → refinery → Configure). The plugin passes them as these
# variables. An empty option keeps the value from config.json.
# variable → (setting, severity or None, lowest, highest, label)
PLUGIN_SCORE_OPTIONS = {
    "REFINERY_THRESHOLD": ("threshold", None, 1, 100, "Passing score"),
    "REFINERY_WEIGHT_BLOCKER": ("severity_weights", "BLOCKER", 0, 100, "Points lost per BLOCKER issue"),
    "REFINERY_WEIGHT_HIGH": ("severity_weights", "HIGH", 0, 100, "Points lost per HIGH issue"),
    "REFINERY_WEIGHT_MEDIUM": ("severity_weights", "MEDIUM", 0, 100, "Points lost per MEDIUM issue"),
    "REFINERY_WEIGHT_LOW": ("severity_weights", "LOW", 0, 100, "Points lost per LOW issue"),
    "REFINERY_WEIGHT_INFO": ("severity_weights", "INFO", 0, 100, "Points lost per INFO issue")
}

def parse_whole_number(text):
    """
    "96", "96.0" → 96. Claude Code may pass a number option with a
    decimal point; anything that is not a whole number is refused.
    """

    try:
        number = float(text.strip())
    except ValueError:
        return None

    if not number.is_integer():
        return None

    return int(number)

def read_plugin_score_settings():
    settings = {}

    for name, (key, severity, lowest, highest, label) in PLUGIN_SCORE_OPTIONS.items():
        value = os.environ.get(name)

        if is_unset_option(value):
            continue

        number = parse_whole_number(value)

        if number is None or not lowest <= number <= highest:
            raise SetupError(
                f"{label} in the plugin settings must be a whole number from {lowest} to {highest}, "
                f"not {value.strip()!r}. Run /plugin, open refinery and choose Configure."
            )

        if severity is None:
            settings[key] = number
        else:
            settings.setdefault(key, {})[severity] = number

    if settings:
        logger.debug("Plugin score settings applied: %s", settings)

    return settings

def initialize_environment():
    clear_unset_variables()

    if not os.getenv("SONAR_TOKEN"):
        message = (
            "SONAR_TOKEN is not configured. Create a token in SonarQube "
            "(My Account > Security, type User Token) and enter it in the plugin settings "
            "(run /plugin, open refinery and choose Configure)."
        )

        raise SetupError(message)

def get_sonar_properties():
    url = os.getenv("SONAR_HOST_URL") or DEFAULT_SONAR_HOST_URL
    return {"sonar.host.url": url.rstrip("/")}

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
        # "-sig": Windows PowerShell 5.1 starts UTF-8 files with a byte order mark.
        settings = json.loads(settings_path.read_text(encoding="utf-8-sig"))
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
            and all(is_whole_number(weight, 0, MAX_WEIGHT) for weight in value.values())
        )

    if key == "exclude":
        return is_valid_exclude(value)

    if key == "coverage_report":
        return is_project_path(value)

    return isinstance(value, expected_type)

MAX_WEIGHT = 100

def is_whole_number(value, lowest, highest=None):
    # bool is a subclass of int, so it is never a number here.
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= lowest
        and (highest is None or value <= highest)
    )

# The settings every layer together must end with (BUG-11): a user's
# config.json is checked as strictly as a project's .refinery.json.
POSITIVE_SETTINGS = (
    "max_attempts", "max_wait_time", "api_timeout", "polling_interval", "llm_timeout",
    "test_generation_max_attempts", "max_project_files", "max_files_per_run",
    "max_context_chars", "project_test_timeout", "max_parallel_llm_calls", "max_file_size_kb"
)
BOOLEAN_SETTINGS = (
    "install_project_dependencies", "allow_known_test_failures",
    "review_all_changes", "save_generated_tests"
)
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

# Kept only so old settings files still load; nothing uses it.
DEPRECATED_SETTINGS = {
    "test_timeout": "Sandbox test runs use project_test_timeout"
}

def find_unknown_settings(settings, known, prefix=""):
    """A sentence for each key of settings that known does not have, e.g. a misspelled one."""

    problems = []

    for key, value in settings.items():
        # find_config_problems reports unknown severities itself.
        if key == "severity_weights" or (not prefix and key in DEPRECATED_SETTINGS):
            continue

        if key not in known:
            similar = difflib.get_close_matches(key, known, n=1)
            hint = f" Did you mean {prefix}{similar[0]}?" if similar else ""
            problems.append(f"{prefix}{key} is not a setting.{hint}")

        elif isinstance(value, dict) and isinstance(known[key], dict):
            problems.extend(find_unknown_settings(value, known[key], f"{prefix}{key}."))

    return problems

def find_type_problems(settings, known, prefix=""):
    """
    A sentence for each value of settings of another type than in known,
    the engine's defaults. Docker takes its limits as text or as numbers,
    and fails without a clear reason when one is the other.
    """

    problems = []

    for key, default in known.items():
        if key not in settings:
            continue

        name = f"{prefix}{key}"
        value = settings[key]

        if isinstance(default, dict):
            if isinstance(value, dict):
                problems.extend(find_type_problems(value, default, f"{name}."))
            else:
                problems.append(f"{name} must be a group of settings in {{ }}, not {value!r}.")

        elif default is None and not isinstance(value, (str, type(None))):
            problems.append(f"{name} must be text in quotes, or null, not {value!r}.")

        elif isinstance(default, str) and not isinstance(value, str):
            problems.append(f'{name} must be text in quotes, such as "{default}", not {value!r}.')

        elif isinstance(default, int) and not is_whole_number(value, 1):
            problems.append(f"{name} must be a whole number above 0, not {value!r}.")

    return problems

def find_config_problems(config):
    """Every problem of the merged settings, as short sentences."""

    problems = []

    if not is_whole_number(config.get("threshold"), 1, 100):
        problems.append(f"threshold must be a whole number from 1 to 100, not {config.get('threshold')!r}.")

    weights = config.get("severity_weights")

    if not isinstance(weights, dict) or set(weights) != SEVERITIES:
        problems.append(f"severity_weights must give a weight for each of {sorted(SEVERITIES)}.")
    else:
        for severity, weight in sorted(weights.items()):
            if not is_whole_number(weight, 0, MAX_WEIGHT):
                problems.append(
                    f"severity_weights.{severity} must be a whole number from 0 to {MAX_WEIGHT}, not {weight!r}."
                )

    for key in POSITIVE_SETTINGS:
        if key in config and not is_whole_number(config[key], 1):
            problems.append(f"{key} must be a whole number above 0, not {config[key]!r}.")

    for key in BOOLEAN_SETTINGS:
        if key in config and not isinstance(config[key], bool):
            problems.append(f"{key} must be true or false, not {config[key]!r}.")

    coverage_report = config.get("coverage_report")

    if coverage_report is not None and not is_project_path(coverage_report):
        problems.append(
            f"coverage_report must be a path inside the project, such as \"coverage.xml\", not {coverage_report!r}."
        )

    if not isinstance(config.get("llm_model"), (str, type(None))):
        problems.append(f"llm_model must be the name of a model in quotes, or null, not {config['llm_model']!r}.")

    if config.get("log_level", "INFO") not in LOG_LEVELS:
        problems.append(f"log_level must be one of {', '.join(LOG_LEVELS)}, not {config.get('log_level')!r}.")

    return problems

def is_project_path(value):
    """A relative path or pattern that stays inside the project."""

    return (
        isinstance(value, str)
        and bool(value.strip())
        and not value.startswith(("/", "\\"))
        and ":" not in value
        and ".." not in value.replace("\\", "/").split("/")
    )

def is_valid_exclude(value):
    # Relative glob patterns only, e.g. "typing_tests/*".
    return isinstance(value, list) and all(is_project_path(pattern) for pattern in value)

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

    user_problems = []

    if user_config.is_file():
        user_settings = read_json_settings(user_config)
        user_problems = find_unknown_settings(user_settings, config) + find_type_problems(
            # The other settings have checks of their own (see find_config_problems).
            user_settings, {key: config[key] for key in ("sandbox", "report_dir")}
        )
        config = merge_settings(config, user_settings)

    # The plugin settings are the easy way to change the score settings,
    # so they win over config.json. A project can still set its own.
    config = merge_settings(config, read_plugin_score_settings())

    if not is_valid_exclude(config.get("exclude", [])):
        raise SetupError("exclude must be a list of relative path patterns, e.g. [\"docs/*\"].")

    if project_root is not None:
        project_settings = cap_project_settings(read_project_settings(project_root), config)

        # A project's patterns are added to the user's, not swapped for them.
        if "exclude" in project_settings:
            project_settings["exclude"] = config.get("exclude", []) + project_settings["exclude"]

        config = merge_settings(config, project_settings)

    problems = user_problems + find_config_problems(config)

    if problems:
        raise SetupError(
            "The settings are not valid: " + " ".join(problems) + f" Check {user_config}"
            + (f" and {Path(project_root) / PROJECT_CONFIG_NAME}" if project_root is not None else "")
            + " and the plugin settings (run /plugin, open refinery and choose Configure)."
        )

    for key, replacement in DEPRECATED_SETTINGS.items():
        if key in config:
            logger.warning("Setting %s is no longer used and is ignored. %s.", key, replacement)

    return config

def get_default_config():
    """The engine's own settings, without any user, plugin or project layer."""

    return read_json_settings(ENGINE_ROOT / "config.json")
