"""
Looks at a project's folders once and says what every file is. The
select functions then pick the files that one run works on.
"""

import logging
import os
from collections import Counter
from pathlib import Path
from core.paths import is_excluded_directory, is_excluded_file
from core.scan import (
    EXCLUDED,
    SKIPPED,
    SOURCE,
    TEST,
    AnalysisFiles,
    ProjectFiles,
    ProjectScan,
    ProjectTooLargeError,
    ScannedFile
)
from languages import LANGUAGES, find_language, join_names

logger = logging.getLogger(__name__)

def classify_file(language, project_root, relative_path, exclude_patterns):
    """Returns (role, reason) of a file (see core.scan)."""

    skipped = language.why_skipped(project_root, relative_path)

    if skipped:
        return SKIPPED, skipped

    is_test = language.is_test_file(relative_path)

    if (language.exclude_tests or not is_test) and is_excluded_file(relative_path, exclude_patterns):
        return EXCLUDED, "it matches the exclude setting"

    return (TEST if is_test else SOURCE), None

def scan_files(project_root, exclude_patterns=()):
    root_path = Path(project_root).resolve()
    files = []

    for current_dir, dir_names, file_names in os.walk(root_path):
        current_path = Path(current_dir)

        # Removing names from dir_names stops os.walk from entering them.
        dir_names[:] = [name for name in dir_names if not is_excluded_directory(current_path / name)]

        for file_name in file_names:
            file_path = current_path / file_name
            language = find_language(file_name)

            if language is None or file_path.is_symlink():
                continue

            relative_path = file_path.relative_to(root_path).as_posix()
            files.append(ScannedFile(
                relative_path, language.get_name(file_name),
                *classify_file(language, root_path, relative_path, exclude_patterns)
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

    language = find_language(relative.as_posix())

    return classify_file(language, root_path, relative.as_posix(), exclude_patterns)[1] if language else None

# ---------------------------------------------------------------------
# The files of one run
# ---------------------------------------------------------------------

def has_comma(path):
    # SonarQube separates paths with commas (see sonar.create_scan_settings).
    return "," in path

def select_for_analysis(scan, max_files):
    """
    The files of an analysis, of every language. A language with more
    than max_files files is not analyzed; its source files are then in
    not_analyzed, so the rest of the project still gets its report.
    """

    selected = AnalysisFiles()

    for language in LANGUAGES:
        # Counted by name: TypeScript above the limit does not stop JavaScript.
        too_large = set()

        for name, display_name in language.names.items():
            # Excluded files do not count towards the limit; excluding
            # folders is the way to analyze a large repository.
            count = len(scan.paths(SOURCE, {name})) + len(scan.paths(TEST, {name}))

            if count > max_files:
                too_large.add(name)
                reason = (
                    f"The project has {count} {display_name} files and the limit is {max_files}. "
                    "Raise max_project_files or leave folders out with the exclude setting."
                )
                selected.not_analyzed.update({path: reason for path in scan.paths(SOURCE, {name})})

        names = language.names.keys() - too_large
        sources = scan.paths(SOURCE, names)
        selected.not_analyzed.update({
            path: "SonarQube cannot scan a file whose path contains a comma."
            for path in sources if has_comma(path)
        })
        selected.skipped_files += scan.paths(SKIPPED, language.names)
        selected.by_language[language.key] = ProjectFiles(
            source_files=[path for path in sources if not has_comma(path)],
            test_files=[path for path in scan.paths(TEST, names) if not has_comma(path)],
            excluded_files=scan.paths(EXCLUDED, language.names)
        )

    return selected

def select_for_improvement(project_root, scan, language, max_files):
    """
    The files of an improvement run, which changes one language. A folder
    with a project of its own inside this one has its own tests; its
    files are left out like excluded ones.
    """

    sources, tests = (
        [path for path in scan.paths(role, language.names) if not has_comma(path)] for role in (SOURCE, TEST)
    )
    nested = language.find_nested_projects(project_root, sources + tests)

    def is_own(path):
        return not any(path.startswith(f"{folder}/") for folder in nested)

    files = ProjectFiles(
        source_files=[path for path in sources if is_own(path)],
        test_files=[path for path in tests if is_own(path)],
        excluded_files=sorted(
            scan.paths(EXCLUDED, language.names)
            # Files SonarQube cannot scan still take part in the tests.
            + [path for path in scan.paths(SOURCE, language.names) if has_comma(path)]
            + [path for path in sources + tests if not is_own(path)]
        )
    )
    # A run that changes files has one limit for all of them.
    count = len(files.source_files) + len(files.test_files)

    if count > max_files:
        raise ProjectTooLargeError(
            f"Project contains {count} {join_names(language.names.values(), 'and')} files. The limit is {max_files}."
        )

    if not files.source_files:
        raise ValueError(
            f"No {join_names(language.names.values(), 'or')} source files found in project: {project_root}"
        )

    return files
