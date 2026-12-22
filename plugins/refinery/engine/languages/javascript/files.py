"""
Which files are JavaScript or TypeScript, and which of those are tests
or no source code at all.
"""

import re
from pathlib import Path, PurePosixPath

KEY = "javascript_typescript"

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
# build are never entered at all (see core.paths).
SCRIPT_OUTPUT_DIRECTORIES = {"out", "coverage", "bower_components"}
# Written by tools: minified code and type declarations.
GENERATED_NAME = re.compile(r"([.-]min\.[cm]?js|\.d\.[cm]?ts)$")

def is_script(path):
    return PurePosixPath(path).suffix in SCRIPT_EXTENSIONS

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

def find_nested_packages(project_root, paths):
    folders = {
        parent.as_posix() for path in paths for parent in PurePosixPath(path).parents
        if parent != PurePosixPath(".")
    }

    return sorted(folder for folder in folders if (Path(project_root) / folder / "package.json").is_file())
