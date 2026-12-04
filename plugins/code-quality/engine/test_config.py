import json
import pytest
from config import (
    get_config,
    get_data_dir,
    get_env_files,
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
    assert config["sandbox"]["image"] == "python-test-sandbox"

def test_user_config_overrides_defaults(data_dir):
    write_json(data_dir / "config.json", {"threshold": 90, "sandbox": {"memory": "512m"}})

    config = get_config()

    assert config["threshold"] == 90
    # Nested settings are merged, not replaced.
    assert config["sandbox"]["memory"] == "512m"
    assert config["sandbox"]["image"] == "python-test-sandbox"

def test_project_settings_applied(tmp_path):
    write_json(tmp_path / ".code-quality.json", {"threshold": 80, "severity_weights": {"LOW": 0}})

    config = get_config(tmp_path)

    assert config["threshold"] == 80
    assert config["severity_weights"]["LOW"] == 0
    assert config["severity_weights"]["HIGH"] == 10

def test_project_cannot_change_how_code_runs(tmp_path):
    # A project's files are not trusted, so it cannot pick the sandbox image.
    write_json(tmp_path / ".code-quality.json", {
        "sandbox": {"image": "evil"},
        "llm_timeout": 1,
        "install_project_dependencies": False
    })

    config = get_config(tmp_path)

    assert config["sandbox"]["image"] == "python-test-sandbox"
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
    write_json(tmp_path / ".code-quality.json", settings)

    with pytest.raises(SetupError):
        get_config(tmp_path)

def test_unreadable_project_settings(tmp_path):
    (tmp_path / ".code-quality.json").write_text("{not json", encoding="utf-8")

    with pytest.raises(SetupError, match="cannot be read"):
        get_config(tmp_path)

def test_environment_wins_over_env_files(data_dir, monkeypatch):
    write_env = data_dir / ".env"
    write_env.parent.mkdir(parents=True, exist_ok=True)
    write_env.write_text("SONAR_TOKEN=from-file\n", encoding="utf-8")
    monkeypatch.setenv("SONAR_TOKEN", "from-environment")

    initialize_environment()

    import os
    assert os.environ["SONAR_TOKEN"] == "from-environment"

def test_env_file_from_data_folder(data_dir, monkeypatch):
    monkeypatch.delenv("SONAR_TOKEN", raising=False)
    monkeypatch.setattr("config.ENGINE_ROOT", data_dir / "no-engine" / "engine")
    (data_dir / ".env").parent.mkdir(parents=True, exist_ok=True)
    (data_dir / ".env").write_text("SONAR_TOKEN=from-file\n", encoding="utf-8")

    initialize_environment()

    import os
    assert os.environ["SONAR_TOKEN"] == "from-file"
    monkeypatch.delenv("SONAR_TOKEN")

def test_missing_token_explains_fix(data_dir, monkeypatch):
    monkeypatch.delenv("SONAR_TOKEN", raising=False)
    monkeypatch.setattr("config.get_env_files", lambda: [])

    with pytest.raises(SetupError, match="My Account > Security"):
        initialize_environment()

def test_env_file_order(data_dir, monkeypatch):
    monkeypatch.setenv("CODE_QUALITY_ENV", str(data_dir / "custom.env"))

    files = get_env_files()

    assert files[0] == data_dir / "custom.env"
    assert files[1] == data_dir.resolve() / ".env"

def test_sonar_host_from_environment(monkeypatch):
    monkeypatch.setenv("SONAR_HOST_URL", "http://sonar.local:9000/")

    assert get_sonar_properties()["sonar.host.url"] == "http://sonar.local:9000"


def test_project_cannot_raise_user_limits(tmp_path):
    import json
    from config import get_config

    project = tmp_path / "project"
    project.mkdir()
    (project / ".code-quality.json").write_text(
        json.dumps({"max_attempts": 50, "test_timeout": 5}),
        encoding="utf-8"
    )

    base = get_config()
    config = get_config(project)

    # Raising is capped at the user's value; lowering is allowed.
    assert config["max_attempts"] == base["max_attempts"]
    assert config["test_timeout"] == 5


def test_exclude_from_user_and_project(tmp_path, monkeypatch):
    import json
    from config import get_config, get_data_dir

    get_data_dir().mkdir(parents=True, exist_ok=True)
    (get_data_dir() / "config.json").write_text(json.dumps({"exclude": ["docs"]}), encoding="utf-8")

    project = tmp_path / "project"
    project.mkdir()
    (project / ".code-quality.json").write_text(json.dumps({"exclude": ["typing_tests/*"]}), encoding="utf-8")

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
    from config import get_config, SetupError

    project = tmp_path / "project"
    project.mkdir()
    (project / ".code-quality.json").write_text(json.dumps({"exclude": patterns}), encoding="utf-8")

    with pytest.raises(SetupError):
        get_config(project)


@pytest.mark.parametrize("value", ["", "   ", "${user_config.sonar_token}"])
def test_empty_plugin_option_counts_as_unset(monkeypatch, tmp_path, value):
    from config import initialize_environment, SetupError

    monkeypatch.setenv("SONAR_TOKEN", value)
    monkeypatch.setattr("config.get_env_files", lambda: [])

    with pytest.raises(SetupError, match="plugin settings"):
        initialize_environment()

def test_env_file_used_when_plugin_option_empty(monkeypatch, tmp_path):
    import os
    from config import initialize_environment

    env_file = tmp_path / ".env"
    env_file.write_text("SONAR_TOKEN=from-file\n", encoding="utf-8")

    monkeypatch.setenv("SONAR_TOKEN", "")
    monkeypatch.setattr("config.get_env_files", lambda: [env_file])

    initialize_environment()

    assert os.environ["SONAR_TOKEN"] == "from-file"

def test_token_source_is_the_environment_when_set_there(monkeypatch, tmp_path):
    import setup_check

    env_file = tmp_path / ".env"
    env_file.write_text("SONAR_TOKEN=from-file\n", encoding="utf-8")

    monkeypatch.setattr("config.token_source", None)
    monkeypatch.setenv("SONAR_TOKEN", "from-plugin-settings")
    monkeypatch.setattr("config.get_env_files", lambda: [env_file])

    assert setup_check.check_token() == "SONAR_TOKEN is set (from the plugin settings or the environment)"

def test_token_source_is_the_env_file_that_provided_it(monkeypatch, tmp_path):
    import os
    import setup_check

    empty_file = tmp_path / "empty.env"
    empty_file.write_text("OTHER=1\n", encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text("SONAR_TOKEN=from-file\n", encoding="utf-8")

    monkeypatch.setattr("config.token_source", None)
    monkeypatch.setenv("SONAR_TOKEN", "${user_config.sonar_token}")
    monkeypatch.setattr("config.get_env_files", lambda: [empty_file, env_file])

    # The source stays the same on later calls, when the token is
    # already in the environment.
    assert setup_check.check_token() == f"SONAR_TOKEN is set (from {env_file})"
    assert setup_check.check_token() == f"SONAR_TOKEN is set (from {env_file})"

    monkeypatch.delenv("SONAR_TOKEN")
    os.environ.pop("OTHER", None)
