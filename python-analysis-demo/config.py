import json
import re
import os
from pathlib import Path
from dotenv import load_dotenv

ENGINE_ROOT = Path(__file__).resolve().parent

def initialize_environment():
    env_path = ENGINE_ROOT.parent / ".env"

    load_dotenv(env_path, override=True)

    if not os.getenv("SONAR_TOKEN"):
        raise RuntimeError("SONAR_TOKEN is not configured.")

def get_sonar_properties():
    properties = {}

    properties_path = ENGINE_ROOT / "sonar-project.properties"

    with open(properties_path, "r", encoding="utf-8") as file:
        for line in file:
            if "=" in line:
                result = line.split("=", 1)
                result_key = result[0].strip()
                result_value = result[1].strip()
                properties[result_key] = result_value

    return properties

def get_config():
    config_path = ENGINE_ROOT / "config.json"

    with open(config_path, "r", encoding="utf-8") as file:
        config = json.load(file)

    return config    

def validate_file_path(file_path: str, project_root: Path) -> Path:
    path = Path(file_path)

    if not path.is_absolute():
        raise ValueError("An absolute file path is required.")

    resolved_path = path.resolve()

    if not resolved_path.is_relative_to(project_root):
        raise ValueError(f"File is outside the project directory: {file_path}"
    )

    if not resolved_path.exists():
        raise FileNotFoundError(
            f"File not found: {file_path}"
        )

    if not resolved_path.is_file():
        raise ValueError(
            f"Path is not a file: {file_path}"
        )

    if resolved_path.suffix.lower() != ".py":
        raise ValueError(
            f"Only Python files are supported: {file_path}"
        )

    return resolved_path

def validate_project_key(project_key: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]+", project_key):
        raise ValueError("Invalid project key format.")

    if project_key.isdigit():
        raise ValueError("Project key cannot contain only digits.")

    return project_key

def validate_project_root(project_root: str) -> Path:
    path = Path(project_root)

    if not path.is_absolute():
        raise ValueError("An absolute project path is required.")

    resolved_path = path.resolve()

    if not resolved_path.exists():
        raise FileNotFoundError(
            f"Project directory not found: {project_root}"
        )

    if not resolved_path.is_dir():
        raise ValueError(
            f"Path is not a directory: {project_root}"
        )

    return resolved_path

def validate_test_file(
    test_file_path: str | None,
    source_file_path: Path,
    project_root: Path
) -> Path | None:

    if test_file_path is None:
        return None

    test_path = validate_file_path(
        test_file_path,
        project_root
    )

    if test_path == source_file_path:
        raise ValueError(
            "Source and test files cannot be the same."
        )

    return test_path