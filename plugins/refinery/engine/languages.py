"""
JavaScript and TypeScript files: finds them and tells source files from
tests. Python files are found by project_scanner.py.
"""

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from project_scanner import is_excluded_directory, is_excluded_file

logger = logging.getLogger(__name__)

PYTHON = "python"
# JavaScript and TypeScript together: they import each other and share
# their tests, so an improvement run works on both at once.
SCRIPTS = "javascript_typescript"
DISPLAY_NAMES = {PYTHON: "Python", "javascript": "JavaScript", "typescript": "TypeScript"}

SCRIPT_EXTENSIONS = {
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript"
}

SCRIPT_TEST_DIRECTORIES = {"tests", "test", "__tests__", "__mocks__"}
SCRIPT_TEST_NAME = re.compile(r"\.(test|spec|cy)\.[cm]?[jt]sx?$")

# Build output that Python projects do not have. node_modules, dist and
# build are never entered at all (see is_excluded_directory).
SCRIPT_OUTPUT_DIRECTORIES = {"out", "coverage", "bower_components"}
# Written by tools: minified code and type declarations.
GENERATED_NAME = re.compile(r"([.-]min\.[cm]?js|\.d\.[cm]?ts)$")

@dataclass
class ScriptFiles:
    # Paths as in project_scanner.ProjectFiles.
    source_files: list[str] = field(default_factory=list)
    test_files: list[str] = field(default_factory=list)
    excluded_files: list[str] = field(default_factory=list)
    # Generated or not code at all: left out without a warning.
    skipped_files: list[str] = field(default_factory=list)
    # Source files that should be in the report but cannot be: path → why.
    not_analyzed: dict[str, str] = field(default_factory=dict)

def get_language(relative_path):
    """The language of a file by its extension, or None for other files."""

    suffix = PurePosixPath(relative_path).suffix

    return PYTHON if suffix == ".py" else SCRIPT_EXTENSIONS.get(suffix)

def is_script(relative_path):
    return get_language(relative_path) not in (None, PYTHON)

def is_script_test_file(relative_path):
    path = PurePosixPath(relative_path)

    return (
        SCRIPT_TEST_NAME.search(path.name) is not None
        or any(part in SCRIPT_TEST_DIRECTORIES for part in path.parent.parts)
    )

def is_script_code(file_path):
    """
    ".ts" is also the extension of MPEG videos and of Qt translations
    (XML), which must not count as TypeScript that failed to analyze.
    """

    try:
        with open(file_path, "rb") as file:
            start = file.read(1024)
    except OSError:
        # Kept, so an unreadable source file is not left out silently.
        return True

    if start.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True

    return b"\0" not in start and not start.removeprefix(b"\xef\xbb\xbf").lstrip().startswith((b"<?xml", b"<!DOCTYPE TS"))

def why_script_is_skipped(project_root, relative_path):
    """A short reason when a JavaScript or TypeScript file is not source code, else None."""

    path = PurePosixPath(relative_path)

    for part in path.parent.parts:
        if part in SCRIPT_OUTPUT_DIRECTORIES:
            return f"its folder {part} holds build output"

    if GENERATED_NAME.search(path.name):
        return "it is generated (minified code or type declarations)"

    if not is_script_code(Path(project_root) / relative_path):
        return "it does not contain source code"

    return None

def find_script_files(project_root, max_files=200, exclude_patterns=()):
    """
    Finds the project's JavaScript and TypeScript files. A language with
    more than max_files files is not analyzed; its source files are then
    in not_analyzed, so the rest of the project still gets its report.
    """

    root_path = Path(project_root).resolve()
    found = ScriptFiles()

    for current_dir, dir_names, file_names in os.walk(root_path):
        current_path = Path(current_dir)
        dir_names[:] = sorted(name for name in dir_names if not is_excluded_directory(current_path / name))

        for file_name in sorted(file_names):
            file_path = current_path / file_name

            if not is_script(file_name) or file_path.is_symlink():
                continue

            relative_path = file_path.relative_to(root_path).as_posix()

            if why_script_is_skipped(root_path, relative_path):
                found.skipped_files.append(relative_path)
            elif is_excluded_file(relative_path, exclude_patterns):
                found.excluded_files.append(relative_path)
            elif is_script_test_file(relative_path):
                found.test_files.append(relative_path)
            else:
                found.source_files.append(relative_path)

    leave_out_unscannable(found, max_files)

    logger.info(
        "JavaScript and TypeScript files discovered. Source files: %s | Test files: %s | Excluded: %s | "
        "Skipped: %s | Cannot be analyzed: %s",
        *(len(files) for files in (
            found.source_files, found.test_files, found.excluded_files, found.skipped_files, found.not_analyzed
        ))
    )

    return found

def leave_out_unscannable(found, max_files):
    for language in dict.fromkeys(SCRIPT_EXTENSIONS.values()):
        count = sum(get_language(path) == language for path in found.source_files + found.test_files)

        if count > max_files:
            reason = (
                f"The project has {count} {DISPLAY_NAMES[language]} files and the limit is {max_files}. "
                "Raise max_project_files or leave folders out with the exclude setting."
            )
            found.not_analyzed.update({path: reason for path in found.source_files if get_language(path) == language})
            found.test_files = [path for path in found.test_files if get_language(path) != language]

    # SonarQube separates paths with commas (see sonar.create_scan_settings).
    found.not_analyzed.update({
        path: "SonarQube cannot scan a file whose path contains a comma."
        for path in found.source_files if "," in path and path not in found.not_analyzed
    })
    found.source_files = sorted(path for path in found.source_files if path not in found.not_analyzed)
    found.test_files = sorted(path for path in found.test_files if "," not in path)
