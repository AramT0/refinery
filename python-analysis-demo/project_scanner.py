import os
import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

EXCLUDED_DIRECTORIES = {
    "venv",
    "env",
    "__pycache__",
    "backups",
    "reports",
    "build",
    "dist",
    "node_modules",
    "site-packages"
}

TEST_DIRECTORIES = {"tests", "test"}

class ProjectTooLargeError(ValueError):
    pass

@dataclass
class ProjectFiles:
    # Paths are relative to the project root and use "/" as separator,
    # e.g. "shop/cart.py". This keeps them stable across operating
    # systems and usable as SonarQube paths and JSON keys.
    source_files: list[str] = field(default_factory=list)
    test_files: list[str] = field(default_factory=list)

    @property
    def all_files(self):
        return sorted(self.source_files + self.test_files)

def is_excluded_directory(directory_path):
    name = directory_path.name

    if name.startswith("."):
        return True

    if name in EXCLUDED_DIRECTORIES:
        return True

    # Symbolic links and Windows junctions could point outside
    # the project root, so they are never followed.
    if directory_path.is_symlink() or directory_path.is_junction():
        return True

    return False

def is_test_file(relative_path):
    path = Path(relative_path)
    file_name = path.name

    if file_name == "conftest.py":
        return True

    if file_name.startswith("test_") or file_name.endswith("_test.py"):
        return True

    for directory_name in path.parent.parts:
        if directory_name in TEST_DIRECTORIES:
            return True

    return False

def discover_project_files(project_root, max_project_files=200):
    root_path = Path(project_root).resolve()

    project_files = ProjectFiles()

    for current_dir, dir_names, file_names in os.walk(root_path):
        current_path = Path(current_dir)

        # Removing names from dir_names stops os.walk from entering them.
        dir_names[:] = sorted(
            name for name in dir_names
            if not is_excluded_directory(current_path / name)
        )

        for file_name in sorted(file_names):
            file_path = current_path / file_name

            if file_path.suffix != ".py" or file_path.is_symlink():
                continue

            relative_path = file_path.relative_to(root_path).as_posix()

            if is_test_file(relative_path):
                project_files.test_files.append(relative_path)
            else:
                project_files.source_files.append(relative_path)

    project_files.source_files.sort()
    project_files.test_files.sort()

    total_files = len(project_files.all_files)

    if total_files > max_project_files:
        raise ProjectTooLargeError(
            f"Project contains {total_files} Python files. "
            f"The limit is {max_project_files}."
        )

    logger.info(
        "Project files discovered. Source files: %s | Test files: %s",
        len(project_files.source_files),
        len(project_files.test_files)
    )

    return project_files
