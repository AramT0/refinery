"""
Reads the coverage file that the project's own test tool wrote (Cobertura
XML, as "coverage xml" makes it) and prepares it for SonarQube.

SonarQube gets a new file with only the line numbers of the scanned
files: the original holds paths that do not exist in the copy that is
scanned, and a project's files are not trusted. A coverage file that
cannot be used never fails an analysis; the report says why.
"""

import logging
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from languages import LANGUAGES, find_language, join_names
from services.file_manager import resolve_project_path

logger = logging.getLogger(__name__)

MAX_REPORT_BYTES = 50 * 1024 * 1024
MAX_NAMED_FILES = 3
CONDITIONS = re.compile(r"\d+(?:\.\d+)?% \(\d+/\d+\)")

NOT_SET = (
    "Refinery sent no test coverage to SonarQube, which then counts all code as untested. "
    "To send it, set coverage_report to the coverage file of your tests."
)

class UnusableCoverage(Exception):
    """Why the coverage file is left out, as a sentence."""

def read_coverage(project_root, report_path, source_files, test_files):
    """
    Returns (coverage, summary). coverage: SonarQube setting → content of
    the file it names, empty when there is nothing to send. summary, for
    the report: {"report", "file_count", "problem"}.
    """

    def leave_out(problem):
        return {}, {"report": report_path, "file_count": 0, "problem": problem}

    if not report_path:
        return leave_out(NOT_SET)

    covered = [path for path in source_files if find_language(path).coverage_setting]

    if not covered:
        names = [name for language in LANGUAGES if language.coverage_setting for name in language.names.values()]
        return leave_out(f"Refinery can send test coverage to SonarQube only for {join_names(names, 'and')}.")

    tests = [path for path in test_files if find_language(path).coverage_setting]

    try:
        lines_by_file = read_report(project_root, report_path, covered, tests)
    except UnusableCoverage as error:
        logger.warning("Test coverage left out: %s", error)
        return leave_out(f"{error} SonarQube therefore counts all code as untested.")

    by_setting = {}

    for path, lines in lines_by_file.items():
        by_setting.setdefault(find_language(path).coverage_setting, {})[path] = lines

    logger.info("Test coverage read. Files: %s of %s", len(lines_by_file), len(covered))

    return (
        {setting: write_report(files) for setting, files in by_setting.items()},
        {"report": report_path, "file_count": len(lines_by_file), "problem": None}
    )

def read_report(project_root, report_path, source_files, test_files):
    """Returns {source file: {line: (hits, conditions or None)}}."""

    try:
        file_path = resolve_project_path(project_root, report_path)

        if not file_path.is_file():
            raise UnusableCoverage(
                f"The coverage file {report_path} does not exist. Run your tests with coverage first."
            )

        if file_path.stat().st_size > MAX_REPORT_BYTES:
            raise UnusableCoverage(f"The coverage file {report_path} is larger than {MAX_REPORT_BYTES // 1024 ** 2} MB.")

        content = file_path.read_bytes()

        if b"<!ENTITY" in content:
            raise ValueError("it defines entities")

        root = ET.fromstring(content)

        if root.tag != "coverage":
            raise ValueError(f"its first element is {root.tag}, not coverage")

        lines_by_file = read_lines(root, project_root, source_files)
        written_at = get_written_time(root, file_path)
        check_age(project_root, report_path, written_at, [*source_files, *test_files])
        check_line_numbers(project_root, report_path, lines_by_file)
    # LookupError: the file names an encoding that does not exist.
    except (OSError, ValueError, LookupError, ET.ParseError) as error:
        raise UnusableCoverage(f"The coverage file {report_path} cannot be read as Cobertura XML ({error}).") from error

    if not lines_by_file:
        raise UnusableCoverage(f"The coverage file {report_path} names none of the analyzed files.")

    return lines_by_file

def get_written_time(root, file_path):
    """In seconds. The time in the file survives a copy or a checkout, unlike the file's own."""

    try:
        timestamp = float(root.get("timestamp"))
    except (TypeError, ValueError):
        timestamp = 0

    if not timestamp > 0:
        return file_path.stat().st_mtime

    # coverage.py writes milliseconds, some other tools seconds.
    return timestamp / 1000 if timestamp > 1e11 else timestamp

def check_age(project_root, report_path, written_at, paths):
    changed = [path for path in paths if (Path(project_root) / path).stat().st_mtime > written_at]

    if changed:
        more = len(changed) - MAX_NAMED_FILES
        names = ", ".join(changed[:MAX_NAMED_FILES]) + (f" and {more} more" if more > 0 else "")
        raise UnusableCoverage(
            f"The coverage file {report_path} is older than the code (changed since: {names}). "
            "Run your tests with coverage again."
        )

def check_line_numbers(project_root, report_path, lines_by_file):
    # SonarQube's scanner may stop at a line that does not exist.
    for path, lines in lines_by_file.items():
        line_count = len((Path(project_root) / path).read_bytes().splitlines())

        if lines and not (min(lines) >= 1 and max(lines) <= line_count):
            raise UnusableCoverage(
                f"The coverage file {report_path} does not match the code: {path} has {line_count} lines. "
                "Run your tests with coverage again."
            )

def read_lines(root, project_root, source_files):
    find_file = create_file_finder(root, project_root, source_files)
    lines_by_file = {}

    for item in root.iter("class"):
        path = find_file(item.get("filename") or "")

        if path is None:
            continue

        lines = lines_by_file.setdefault(path, {})

        # Only the class's own list: some tools repeat the lines per method.
        for line in item.iterfind("lines/line"):
            number, hits = int(line.get("number", "")), int(line.get("hits", ""))
            conditions = line.get("condition-coverage") or ""

            if number not in lines or hits > lines[number][0]:
                lines[number] = (hits, conditions if CONDITIONS.fullmatch(conditions) else None)

    return lines_by_file

def create_file_finder(root, project_root, source_files):
    """
    A function from a name in the coverage file to the source file, or
    None. Names are relative to one of the file's <source> folders. Only
    texts are compared: a folder the file names is never opened.
    """

    def normalize(*parts):
        return os.path.normcase(os.path.normpath(os.path.join(*parts)))

    # The test tool may have seen the project through a link.
    roots = {str(project_root), str(Path(project_root).resolve())}
    known = {normalize(folder, path): path for folder in roots for path in source_files}
    folders = [source.text.strip() for source in root.iterfind("sources/source") if source.text and source.text.strip()]

    def find(name):
        if not name:
            return None

        # Tests that ran in a container name folders that do not exist
        # here; their files are then looked up from the project's root, and
        # from src/, where the project's packages may be.
        for candidates in (folders, roots, ["src"]):
            found = {known.get(normalize(base, folder, name)) for base in roots for folder in candidates} - {None}

            if found:
                # The same name in two folders: nobody can tell which it is.
                return found.pop() if len(found) == 1 else None

        return None

    return find

def write_report(lines_by_file):
    root = ET.Element("coverage")
    classes = ET.SubElement(ET.SubElement(ET.SubElement(root, "packages"), "package"), "classes")

    for path, lines in sorted(lines_by_file.items()):
        item = ET.SubElement(ET.SubElement(classes, "class", filename=path), "lines")

        for number, (hits, conditions) in sorted(lines.items()):
            line = ET.SubElement(item, "line", number=str(number), hits=str(hits))

            if conditions:
                line.set("branch", "true")
                line.set("condition-coverage", conditions)

    return ET.tostring(root, encoding="unicode", xml_declaration=False)
