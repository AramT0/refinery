"""
Looks at a project's folders once and says what every file is. The
select functions then pick the files that one run works on.
"""

import logging
import os
import sys
from collections import Counter
from pathlib import Path
from core.paths import is_excluded_directory
from core.scan import (
    EXCLUDED,
    SKIPPED,
    SOURCE,
    TEST,
    ProjectFiles,
    ProjectScan,
    ProjectTooLargeError,
    ScannedFile,
    ScriptFiles
)
from languages import DISPLAY_NAMES, PYTHON, SCRIPT_LANGUAGES, classify_file, get_language
from script_graph import find_nested_packages

logger = logging.getLogger(__name__)

def scan_files(project_root, exclude_patterns=()):
    root_path = Path(project_root).resolve()
    files = []

    for current_dir, dir_names, file_names in os.walk(root_path):
        current_path = Path(current_dir)

        # Removing names from dir_names stops os.walk from entering them.
        dir_names[:] = [name for name in dir_names if not is_excluded_directory(current_path / name)]

        for file_name in file_names:
            file_path = current_path / file_name
            language = get_language(file_name)

            if language is None or file_path.is_symlink():
                continue

            relative_path = file_path.relative_to(root_path).as_posix()
            files.append(ScannedFile(
                relative_path, language, *classify_file(root_path, relative_path, exclude_patterns)
            ))

    counts = Counter((file.language, file.role) for file in files)
    logger.info(
        "Project scanned. %s",
        " | ".join(f"{language} {role}: {count}" for (language, role), count in sorted(counts.items())) or "No files"
    )

    return ProjectScan(tuple(sorted(files, key=lambda file: file.path)))

def why_file_is_out_of_scope(project_root, file_path, exclude_patterns=()):
    """
    The same decision scan_files makes, for one file. Returns a short
    reason when the file would be left out, else None.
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

    _, reason = classify_file(root_path, relative.as_posix(), exclude_patterns)

    return reason

# ---------------------------------------------------------------------
# The files of one run
# ---------------------------------------------------------------------

def select_python_files(scan, max_files):
    found = ProjectFiles(
        source_files=scan.paths(SOURCE, {PYTHON}),
        test_files=scan.paths(TEST, {PYTHON}),
        excluded_files=scan.paths(EXCLUDED, {PYTHON})
    )

    # Excluded files do not count towards the limit; excluding folders is
    # the way to analyze a large repository.
    count = len(found.source_files) + len(found.test_files)

    if count > max_files:
        raise ProjectTooLargeError(f"Project contains {count} Python files. The limit is {max_files}.")

    return found

def select_scripts(scan, max_files):
    """
    The JavaScript and TypeScript files of an analysis. A language with
    more than max_files files is not analyzed; its source files are then
    in not_analyzed, so the rest of the project still gets its report.
    """

    found = ScriptFiles(
        source_files=scan.paths(SOURCE, SCRIPT_LANGUAGES),
        test_files=scan.paths(TEST, SCRIPT_LANGUAGES),
        excluded_files=scan.paths(EXCLUDED, SCRIPT_LANGUAGES),
        skipped_files=scan.paths(SKIPPED, SCRIPT_LANGUAGES)
    )

    for language in SCRIPT_LANGUAGES:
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
    found.source_files = [path for path in found.source_files if path not in found.not_analyzed]
    found.test_files = [path for path in found.test_files if "," not in path]

    return found

def select_package_scripts(project_root, scan, max_files):
    """
    The JavaScript and TypeScript files that belong to the project's own
    package.json, for an improvement run. A folder with a package.json of
    its own is another package with its own tests; its files are left out
    like excluded ones.
    """

    # Counted here: a run that changes files has one limit for all of them.
    found = select_scripts(scan, sys.maxsize)
    nested = find_nested_packages(project_root, found.source_files + found.test_files)

    def is_own(path):
        return not any(path.startswith(f"{folder}/") for folder in nested)

    project_files = ProjectFiles(
        source_files=[path for path in found.source_files if is_own(path)],
        test_files=[path for path in found.test_files if is_own(path)],
        excluded_files=sorted(
            found.excluded_files
            # Files SonarQube cannot scan still take part in the tests.
            + list(found.not_analyzed)
            + [path for path in found.source_files + found.test_files if not is_own(path)]
        )
    )
    count = len(project_files.source_files) + len(project_files.test_files)

    if count > max_files:
        raise ProjectTooLargeError(
            f"Project contains {count} JavaScript and TypeScript files. The limit is {max_files}."
        )

    return project_files
