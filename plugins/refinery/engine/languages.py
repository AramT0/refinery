"""
The supported languages: which files are theirs, and which of those are
source files, tests, or left out.
"""

import re
from pathlib import Path, PurePosixPath
from core.paths import is_excluded_file
from core.scan import EXCLUDED, SKIPPED, SOURCE, TEST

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
SCRIPT_LANGUAGES = tuple(dict.fromkeys(SCRIPT_EXTENSIONS.values()))

TEST_DIRECTORIES = {"tests", "test"}

SCRIPT_TEST_DIRECTORIES = {"tests", "test", "__tests__", "__mocks__"}
SCRIPT_TEST_NAME = re.compile(r"\.(test|spec|cy)\.[cm]?[jt]sx?$")

# Build output that Python projects do not have. node_modules, dist and
# build are never entered at all (see core.paths).
SCRIPT_OUTPUT_DIRECTORIES = {"out", "coverage", "bower_components"}
# Written by tools: minified code and type declarations.
GENERATED_NAME = re.compile(r"([.-]min\.[cm]?js|\.d\.[cm]?ts)$")

def get_language(relative_path):
    """The language of a file by its extension, or None for other files."""

    suffix = PurePosixPath(relative_path).suffix

    return PYTHON if suffix == ".py" else SCRIPT_EXTENSIONS.get(suffix)

def is_script(relative_path):
    return get_language(relative_path) not in (None, PYTHON)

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

def classify_file(project_root, relative_path, exclude_patterns=()):
    """Returns (role, reason) for a file of a supported language (see core.scan)."""

    excluded = is_excluded_file(relative_path, exclude_patterns)
    excluded_reason = "it matches the exclude setting"

    if is_script(relative_path):
        skipped = why_script_is_skipped(project_root, relative_path)

        if skipped:
            return SKIPPED, skipped

        if excluded:
            return EXCLUDED, excluded_reason

        return (TEST if is_script_test_file(relative_path) else SOURCE), None

    # Python's test files are never excluded: they keep checking changes.
    if is_test_file(relative_path):
        return TEST, None

    return (EXCLUDED, excluded_reason) if excluded else (SOURCE, None)
