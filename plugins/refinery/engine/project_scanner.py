import os
import fnmatch
import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

EXCLUDED_DIRECTORIES = {
    "venv",
    "env",
    "__pycache__",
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

    # Source files matched by the "exclude" setting: not scored and never
    # changed, but still copied into the sandbox and read for imports.
    excluded_files: list[str] = field(default_factory=list)

    # Folders that the run of the generated tests also needs on sys.path
    # (see DependencyGraph.generated_test_roots).
    generated_test_roots: list[str] = field(default_factory=list)

    @property
    def all_files(self):
        return sorted(self.source_files + self.test_files + self.excluded_files)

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

def is_excluded_file(relative_path, exclude_patterns):
    """
    exclude_patterns are glob patterns on paths relative to the project
    root, e.g. "typing_tests/*", "*/migrations/*" or "docs/conf.py".
    A plain folder name such as "docs" excludes everything in it.
    "*" also matches "/", so "docs/*" covers nested folders too.
    """

    for pattern in exclude_patterns:
        pattern = pattern.strip().rstrip("/")

        if not pattern:
            continue

        if fnmatch.fnmatchcase(relative_path, pattern):
            return True

        if relative_path.startswith(pattern + "/"):
            return True

    return False

def why_file_is_out_of_scope(project_root, file_path, exclude_patterns=()):
    """
    The same scope decision discover_project_files makes, for one file.
    Returns a short reason when the file would not be scanned, else None.
    """

    root_path = Path(project_root).resolve()
    path = Path(file_path).resolve()

    try:
        relative = path.relative_to(root_path)
    except ValueError:
        return "it is outside the project root"

    current = root_path

    for part in relative.parts[:-1]:
        current = current / part

        if is_excluded_directory(current):
            return f"its folder {current.relative_to(root_path).as_posix()} is never scanned"

    relative_path = relative.as_posix()

    # Test files are never excluded (see discover_project_files).
    if not is_test_file(relative_path) and is_excluded_file(relative_path, exclude_patterns):
        return "it matches the exclude setting"

    return None

def discover_project_files(project_root, max_project_files=200, exclude_patterns=()):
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

            # Test files are never excluded: they keep checking changes.
            if is_test_file(relative_path):
                project_files.test_files.append(relative_path)
            elif is_excluded_file(relative_path, exclude_patterns):
                project_files.excluded_files.append(relative_path)
            else:
                project_files.source_files.append(relative_path)

    project_files.source_files.sort()
    project_files.test_files.sort()
    project_files.excluded_files.sort()

    # Excluded files do not count towards the limit; excluding folders is
    # the way to analyze a large repository.
    total_files = len(project_files.source_files) + len(project_files.test_files)

    if total_files > max_project_files:
        raise ProjectTooLargeError(
            f"Project contains {total_files} Python files. "
            f"The limit is {max_project_files}."
        )

    logger.info(
        "Project files discovered. Source files: %s | Test files: %s | Excluded: %s",
        len(project_files.source_files),
        len(project_files.test_files),
        len(project_files.excluded_files)
    )

    return project_files
