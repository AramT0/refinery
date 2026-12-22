"""What the engine asks a language. See languages/__init__.py for how to add one."""

from abc import ABC, abstractmethod
from pathlib import PurePosixPath
from core.graph import DependencyGraph

class Language(ABC):
    """
    A language, or several whose files import each other and share their
    tests, such as JavaScript and TypeScript.
    """

    # Names the language in settings and arguments, e.g. "python".
    key: str

    # Name in reports → name for people, e.g. {"python": "Python"}
    names: dict[str, str]

    # File extension → name in reports, e.g. {".py": "python"}
    extensions: dict[str, str]

    # An analyze-only language is a full member of scans and reports.
    can_improve = False

    # Whether find_syntax_error is always right. Otherwise SonarQube is
    # asked which files it could analyze.
    knows_syntax_errors = False

    # Whether the "exclude" setting also leaves out test files. By
    # default they stay, because they keep checking changes.
    exclude_tests = False

    def get_name(self, path):
        return self.extensions.get(PurePosixPath(path).suffix)

    @abstractmethod
    def is_test_file(self, path):
        """Whether a file of this language is a test. path is relative to the project root."""

    def why_skipped(self, project_root, path):
        """A short reason when the file is no source code, e.g. "it is generated", else None."""

        return None

    def find_nested_projects(self, project_root, paths):
        """Folders with a project of their own, which an improvement of this one leaves alone."""

        return []

    def read_graph(self, project_root, files):
        """
        The DependencyGraph of this language's files (a ProjectFiles).
        Cycles are worked out by the caller. A language that cannot read
        imports yet says so here, and reports then show them as unknown.
        """

        return DependencyGraph.for_files(
            files.source_files, unknown_links=set(files.source_files), excluded_files=list(files.excluded_files)
        )

    def find_syntax_error(self, file_path):
        """Why the file cannot be parsed, or None. Only asked when knows_syntax_errors is set."""

        return None

    def get_test_import_roots(self, graph):
        """Folders that generated tests need on the import path besides the project's own."""

        return []
