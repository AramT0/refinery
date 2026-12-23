"""Validation of the MCP tools' arguments: paths and the project key."""

import re
from pathlib import Path
from languages import find_language, get_display_names, join_names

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

    # Like the project scan: Python itself does not import "OTHER.PY".
    if find_language(resolved_path.name) is None:
        raise ValueError(
            f"Only {join_names(get_display_names().values(), 'and')} files with a lowercase extension "
            f"are supported: {resolved_path.name}"
        )

    return resolved_path

def validate_chosen_files(files, project_root: Path):
    """Paths the user or a report named, relative to the project or absolute → relative ones, each once."""

    if not files:
        raise ValueError("No files were named. Leave files out to improve the whole project.")

    paths = [validate_file_path(str(project_root / file), project_root) for file in files]

    return list(dict.fromkeys(path.relative_to(project_root).as_posix() for path in paths))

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
