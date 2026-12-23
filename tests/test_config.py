import json
import pytest
from core.config import (
    get_config,
    get_data_dir,
    get_project_data_dir,
    get_sonar_properties,
    initialize_environment,
    SetupError
)

def write_json(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content), encoding="utf-8")

def test_data_dir_from_environment(data_dir):
    assert get_data_dir() == data_dir.resolve()

def test_default_config_without_overrides(tmp_path):
    config = get_config(tmp_path)

    assert config["threshold"] == 96
    assert config["sandbox"]["image"] is None

def test_user_config_overrides_defaults(data_dir):
    write_json(data_dir / "config.json", {"threshold": 90, "sandbox": {"memory": "512m"}})

    config = get_config()

    assert config["threshold"] == 90
    # Nested settings are merged, not replaced.
    assert config["sandbox"]["memory"] == "512m"
    assert config["sandbox"]["image"] is None

def test_project_settings_applied(tmp_path):
    write_json(tmp_path / ".refinery.json", {"threshold": 80, "severity_weights": {"LOW": 0}})

    config = get_config(tmp_path)

    assert config["threshold"] == 80
    assert config["severity_weights"]["LOW"] == 0
    assert config["severity_weights"]["HIGH"] == 10

def test_project_cannot_change_how_code_runs(tmp_path):
    # A project's files are not trusted, so it cannot pick the sandbox image.
    write_json(tmp_path / ".refinery.json", {
        "sandbox": {"image": "evil"},
        "llm_timeout": 1,
        "install_project_dependencies": False
    })

    config = get_config(tmp_path)

    assert config["sandbox"]["image"] is None
    assert config["llm_timeout"] == 120
    assert config["install_project_dependencies"] is True

@pytest.mark.parametrize("settings", [
    {"threshold": "high"},
    {"threshold": 0},
    {"threshold": 101},
    {"threshold": True},
    {"severity_weights": {"CRITICAL": 5}},
    {"severity_weights": {"LOW": -1}},
])
def test_invalid_project_settings(tmp_path, settings):
    write_json(tmp_path / ".refinery.json", settings)

    with pytest.raises(SetupError):
        get_config(tmp_path)

def test_unreadable_project_settings(tmp_path):
    (tmp_path / ".refinery.json").write_text("{not json", encoding="utf-8")

    with pytest.raises(SetupError, match="cannot be read"):
        get_config(tmp_path)

def test_missing_token_explains_fix(data_dir, monkeypatch):
    monkeypatch.delenv("SONAR_TOKEN", raising=False)

    with pytest.raises(SetupError, match="My Account > Security") as error:
        initialize_environment()

    assert ".env" not in str(error.value)

def test_data_dir_is_the_plugin_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("REFINERY_HOME")
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path))

    assert get_data_dir() == tmp_path.resolve()

def test_data_dir_outside_the_plugin(monkeypatch, tmp_path):
    monkeypatch.delenv("REFINERY_HOME")
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", "${CLAUDE_PLUGIN_DATA}")
    monkeypatch.setattr("core.config.Path.home", lambda: tmp_path)

    assert get_data_dir() == tmp_path / ".refinery"

def test_project_data_dir_is_created_with_a_gitignore(tmp_path):
    folder = get_project_data_dir(tmp_path, "reports", "_project")

    assert folder == tmp_path.resolve() / ".refinery" / "reports" / "_project"
    assert folder.is_dir()
    assert (tmp_path / ".refinery" / ".gitignore").is_file()

def test_project_data_dir_never_written_through_a_link(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    project = tmp_path / "project"
    project.mkdir()

    try:
        (project / ".refinery").symlink_to(outside, target_is_directory=True)
    except OSError:
        # Windows allows symlinks only with extra rights; a junction
        # (the other kind of folder link) needs none.
        _winapi = pytest.importorskip("_winapi")
        _winapi.CreateJunction(str(outside), str(project / ".refinery"))

    with pytest.raises(SetupError, match="is a link"):
        get_project_data_dir(project, "backups")

    assert list(outside.iterdir()) == []

def test_sonar_host_default(monkeypatch):
    monkeypatch.delenv("SONAR_HOST_URL", raising=False)

    assert get_sonar_properties()["sonar.host.url"] == "http://localhost:9000"

def test_sonar_host_from_environment(monkeypatch):
    monkeypatch.setenv("SONAR_HOST_URL", "http://sonar.local:9000/")

    assert get_sonar_properties()["sonar.host.url"] == "http://sonar.local:9000"


def test_project_cannot_raise_user_limits(tmp_path):
    import json
    from core.config import get_config

    project = tmp_path / "project"
    project.mkdir()
    (project / ".refinery.json").write_text(
        json.dumps({"max_attempts": 50, "project_test_timeout": 5}),
        encoding="utf-8"
    )

    base = get_config()
    config = get_config(project)

    # Raising is capped at the user's value; lowering is allowed.
    assert config["max_attempts"] == base["max_attempts"]
    assert config["project_test_timeout"] == 5


def test_exclude_from_user_and_project(tmp_path, monkeypatch):
    import json
    from core.config import get_config, get_data_dir

    get_data_dir().mkdir(parents=True, exist_ok=True)
    (get_data_dir() / "config.json").write_text(json.dumps({"exclude": ["docs"]}), encoding="utf-8")

    project = tmp_path / "project"
    project.mkdir()
    (project / ".refinery.json").write_text(json.dumps({"exclude": ["typing_tests/*"]}), encoding="utf-8")

    # A project adds its patterns to the user's.
    assert get_config(project)["exclude"] == ["docs", "typing_tests/*"]

@pytest.mark.parametrize("patterns", [
    "docs",
    [1],
    ["/etc/*"],
    ["C:/x/*"],
    ["../other/*"],
    ["docs/../../x"],
    [""]
])
def test_invalid_exclude_rejected(tmp_path, patterns):
    import json
    from core.config import get_config, SetupError

    project = tmp_path / "project"
    project.mkdir()
    (project / ".refinery.json").write_text(json.dumps({"exclude": patterns}), encoding="utf-8")

    with pytest.raises(SetupError):
        get_config(project)


@pytest.mark.parametrize("value", ["", "   ", "${user_config.sonar_token}"])
def test_empty_plugin_option_counts_as_unset(monkeypatch, tmp_path, value):
    from core.config import initialize_environment, SetupError

    monkeypatch.setenv("SONAR_TOKEN", value)

    with pytest.raises(SetupError, match="plugin settings"):
        initialize_environment()


def test_plugin_score_settings_override_user_config(data_dir, monkeypatch):
    write_json(data_dir / "config.json", {"threshold": 90, "severity_weights": {"LOW": 1}})
    monkeypatch.setenv("REFINERY_THRESHOLD", "98")
    monkeypatch.setenv("REFINERY_WEIGHT_HIGH", "15")

    config = get_config()

    assert config["threshold"] == 98
    assert config["severity_weights"]["HIGH"] == 15
    # Weights not set in the plugin keep the value from config.json or the defaults.
    assert config["severity_weights"]["LOW"] == 1
    assert config["severity_weights"]["BLOCKER"] == 20


@pytest.mark.parametrize("value", ["", "   ", "${user_config.threshold}"])
def test_empty_plugin_score_setting_keeps_config(data_dir, monkeypatch, value):
    write_json(data_dir / "config.json", {"threshold": 90})
    monkeypatch.setenv("REFINERY_THRESHOLD", value)
    monkeypatch.setenv("REFINERY_WEIGHT_LOW", value)

    config = get_config()

    assert config["threshold"] == 90
    assert config["severity_weights"]["LOW"] == 2


def test_plugin_number_with_decimal_point(monkeypatch, tmp_path):
    monkeypatch.setenv("REFINERY_THRESHOLD", "95.0")
    monkeypatch.setenv("REFINERY_WEIGHT_INFO", "0")

    config = get_config(tmp_path)

    assert config["threshold"] == 95
    assert isinstance(config["threshold"], int)
    assert config["severity_weights"]["INFO"] == 0


@pytest.mark.parametrize("name, value", [
    ("REFINERY_THRESHOLD", "0"),
    ("REFINERY_THRESHOLD", "101"),
    ("REFINERY_THRESHOLD", "95.5"),
    ("REFINERY_THRESHOLD", "high"),
    ("REFINERY_WEIGHT_HIGH", "-1"),
    ("REFINERY_WEIGHT_LOW", "nan"),
])
def test_invalid_plugin_score_setting_explains_fix(monkeypatch, tmp_path, name, value):
    monkeypatch.setenv(name, value)

    with pytest.raises(SetupError, match="choose Configure"):
        get_config(tmp_path)


def test_project_settings_win_over_plugin_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("REFINERY_THRESHOLD", "98")
    monkeypatch.setenv("REFINERY_WEIGHT_LOW", "3")
    write_json(tmp_path / ".refinery.json", {"threshold": 80})

    config = get_config(tmp_path)

    assert config["threshold"] == 80
    assert config["severity_weights"]["LOW"] == 3


def test_plugin_options_match_the_engine():
    # Every score option in plugin.json reaches the engine through .mcp.json
    # under a variable the engine reads.
    from pathlib import Path
    from core.config import PLUGIN_SCORE_OPTIONS

    plugin = Path(__file__).resolve().parents[1] / "plugins" / "refinery"
    options = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["userConfig"]
    env = json.loads((plugin / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["engine"]["env"]

    for name in PLUGIN_SCORE_OPTIONS:
        key = env[name].removeprefix("${user_config.").removesuffix("}")
        assert options[key]["type"] == "number"


# ---------------------------------------------------------------------
# The merged settings are checked as a whole (BUG-11)
# ---------------------------------------------------------------------

import pytest

@pytest.mark.parametrize("user_settings, message", [
    ({"severity_weights": {"HIGH": -10}}, "severity_weights.HIGH must be a whole number from 0 to 100"),
    ({"severity_weights": {"HIGH": 150}}, "severity_weights.HIGH"),
    ({"severity_weights": {"CRITICAL": 5}}, "must give a weight for each"),
    ({"threshold": 0}, "threshold must be a whole number from 1 to 100"),
    ({"threshold": 96.5}, "threshold"),
    ({"max_attempts": 0}, "max_attempts must be a whole number above 0"),
    ({"llm_timeout": "120"}, "llm_timeout"),
    ({"review_all_changes": "yes"}, "review_all_changes must be true or false"),
    ({"log_level": "LOUD"}, "log_level"),
])
def test_invalid_user_settings_refused(user_settings, message):
    import json
    from core.config import get_config, get_data_dir, SetupError

    get_data_dir().mkdir(parents=True, exist_ok=True)
    (get_data_dir() / "config.json").write_text(json.dumps(user_settings), encoding="utf-8")

    with pytest.raises(SetupError, match=message):
        get_config()

def test_scores_stay_between_0_and_100_with_valid_settings():
    from core.config import get_config
    from project.scoring import score_file

    config = get_config()
    issue = {"rule": "r", "message": "m", "status": "OPEN", "line": 1,
             "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]}

    assert 0 <= score_file([issue], config["severity_weights"], config["threshold"])["score"] <= 100

def test_project_weight_above_100_refused(tmp_path):
    import json
    from core.config import get_config, SetupError

    (tmp_path / ".refinery.json").write_text(json.dumps({"severity_weights": {"LOW": 101}}), encoding="utf-8")

    with pytest.raises(SetupError, match="severity_weights"):
        get_config(tmp_path)

def test_old_test_timeout_setting_still_loads(tmp_path, caplog):
    import json
    from core.config import get_config

    (tmp_path / ".refinery.json").write_text(json.dumps({"test_timeout": 5}), encoding="utf-8")

    config = get_config(tmp_path)

    assert config["project_test_timeout"] == 300
    assert "Project setting ignored, not allowed: test_timeout" in caplog.text

def test_server_starts_with_invalid_plugin_settings(monkeypatch, caplog):
    # BUG-11: REFINERY_THRESHOLD=96.5 used to stop the server before it logged.
    from unittest.mock import patch
    import mcp_server

    monkeypatch.setenv("REFINERY_THRESHOLD", "96.5")

    with patch.object(mcp_server.mcp, "run") as mock_run, patch("mcp_server.setup_logging"):
        mcp_server.main()

    mock_run.assert_called_once()
    assert "Settings invalid" in caplog.text

@pytest.mark.parametrize("settings, message", [
    ({"review_all_change": True}, "review_all_change is not a setting. Did you mean review_all_changes?"),
    ({"sandbox": {"memroy": "1g"}}, "sandbox.memroy is not a setting. Did you mean sandbox.memory?"),
    ({"sandbox": {"node": {"cpu": "1"}}}, "sandbox.node.cpu is not a setting. Did you mean sandbox.node.cpus?"),
    ({"xyz": 1}, "xyz is not a setting."),
])
def test_misspelled_user_setting_is_reported(data_dir, settings, message):
    write_json(data_dir / "config.json", settings)

    with pytest.raises(SetupError) as raised:
        get_config()

    assert message in str(raised.value)
    assert ("Did you mean" in str(raised.value)) == ("Did you mean" in message)

def test_old_setting_in_the_users_file_still_loads(data_dir, caplog):
    write_json(data_dir / "config.json", {"test_timeout": 5})

    assert get_config()["project_test_timeout"] == 300
    assert "test_timeout is no longer used" in caplog.text

@pytest.mark.parametrize("settings, message", [
    ({"sandbox": {"memory": 512}}, 'sandbox.memory must be text in quotes, such as "1g", not 512.'),
    ({"sandbox": {"cpus": 1}}, 'sandbox.cpus must be text in quotes, such as "2", not 1.'),
    ({"sandbox": {"cleanup_timeout": "10"}}, "sandbox.cleanup_timeout must be a whole number above 0, not '10'."),
    ({"sandbox": {"pids_limit": 0}}, "sandbox.pids_limit must be a whole number above 0, not 0."),
    ({"sandbox": {"pids_limit": True}}, "sandbox.pids_limit must be a whole number above 0, not True."),
    ({"sandbox": {"image": 5}}, "sandbox.image must be text in quotes, or null, not 5."),
    ({"sandbox": {"node": {"memory": 2}}}, 'sandbox.node.memory must be text in quotes, such as "2g", not 2.'),
    ({"sandbox": "large"}, "sandbox must be a group of settings in { }, not 'large'."),
    ({"sandbox": {"node": None}}, "sandbox.node must be a group of settings in { }, not None."),
    ({"report_dir": 5}, 'report_dir must be text in quotes, such as "reports", not 5.'),
    ({"llm_model": 5}, "llm_model must be the name of a model in quotes, or null, not 5."),
])
def test_wrong_type_of_a_user_setting_is_explained(data_dir, settings, message):
    write_json(data_dir / "config.json", settings)

    with pytest.raises(SetupError) as raised:
        get_config()

    assert message in str(raised.value)

def test_no_model_is_a_valid_setting(data_dir):
    write_json(data_dir / "config.json", {"llm_model": None})

    assert get_config()["llm_model"] is None

def test_settings_file_with_a_byte_order_mark(data_dir):
    # As Windows PowerShell 5.1 writes it with "-Encoding utf8".
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "config.json").write_text('{"threshold": 90}', encoding="utf-8-sig")

    assert get_config()["threshold"] == 90
