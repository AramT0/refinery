"""
What the engine asks a language. See languages/__init__.py for how to
add one.

Every language is a Language, which is enough to analyze it. To be
improved, it also needs a FixChecker and a TestRunner. With a TestWriter,
files without tests can be improved too.
"""

from abc import ABC, abstractmethod
from pathlib import PurePosixPath
from core.graph import DependencyGraph

class FixChecker(ABC):
    """Judges a fix that Claude wrote, before any test runs."""

    # Values of "nothing" in this language, for Claude's instructions.
    empty_values = "null"

    # More instructions for Claude, as full lines.
    prompt_rules = ""

    # Matches comments that switch a check off (a compiled pattern).
    suppression = None

    def find_added_suppressions(self, source_code, candidate_code, path):
        """Comments in the candidate that switch a check off and are not in the original."""

        def find(code):
            return [text for _, text in self.get_comments(code, path) if self.suppression.search(text)]

        remaining = find(source_code)
        added = []

        for text in find(candidate_code):
            if text in remaining:
                remaining.remove(text)
            else:
                added.append(text)

        return added

    def find_hidden_issues(self, source_code, candidate_code, path):
        """Why the candidate hides an issue instead of fixing it, or None (see find_problem)."""

        added = self.find_added_suppressions(source_code, candidate_code, path)

        return f"suppression_added: {'; '.join(added[:3])}" if added else None

    @abstractmethod
    def is_valid_code(self, source_code, path):
        """Whether the code has no syntax error."""

    @abstractmethod
    def find_problem(self, source_code, candidate_code, path, graph):
        """
        Why the changed file may break others or hides an issue, or None:
        "api_break: ..." or "suppression_added: ..." with the details
        (see workflows.feedback.describe_rejection).
        """

    @abstractmethod
    def describe_context(self, project_root, path, graph):
        """What Claude is told about the files around the one it fixes."""

    @abstractmethod
    def get_comments(self, source_code, path):
        """(line, text) of every comment in the code."""

    @abstractmethod
    def get_header_end(self, source_code, path):
        """The line of the first code: comments above it are the file's header."""

    @abstractmethod
    def get_comment_block(self, source_code, line, path):
        """The lines of the run of comment-only lines around line, as a set."""

class TestRunner(ABC):
    """Runs a project's own tests in the sandbox (see services/sandbox.py)."""

    @abstractmethod
    def prepare(self, project_root, config, containers):
        """
        Makes sure the sandbox image with the project's packages exists.
        Returns config, whose "sandbox" part now says how to run it.
        Raises SetupError with what is missing. containers: see
        core.services.Containers.
        """

    @abstractmethod
    def run(
        self, project_root, project_files, overrides, test_timeout, sandbox_config, known_failures, containers
    ):
        """
        Runs the project's suite, then the generated tests among the
        overrides ({path: code} that replaces or adds files).
        Returns (ok, suite_run, generated_run): two sandbox.TestRun, None
        for a run that did not happen.
        """

    def explain_failure(self, project_root, output):
        """What the user can do about a failed run on the original code, or None. output: the end of its output."""

        return None

class TestWriter(ABC):
    """Lets Claude write tests for a file that has none."""

    @abstractmethod
    def get_import_name(self, graph, path):
        """How a test imports the file, or None when no test can."""

    @abstractmethod
    def get_file_name(self, graph, path):
        """The name of the generated test file, e.g. "test_shop_cart.py"."""

    @abstractmethod
    def create_prompt(self, source_code, import_name, feedback):
        """feedback: what was wrong with the previous answer (see prompts.describe_previous_attempt)."""

    @abstractmethod
    def describe_valid_test(self, import_name):
        """What a usable answer looks like, for a retry."""

    @abstractmethod
    def is_valid_test(self, test_code, import_name=None):
        """Whether the code holds tests and, with import_name, imports that file."""

    @abstractmethod
    def find_collected_tests(self, project_root, project_files, test_timeout, sandbox_config, containers):
        """The test files that the project's own settings make the test tool run."""

    def get_import_roots(self, graph):
        """Folders that generated tests need on the import path besides the project's own."""

        return []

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

    # The parts an improvement needs. A language without them can be
    # analyzed like any other.
    fix_checker = None
    test_runner = None

    # Without it, files that no test covers are not improved.
    test_writer = None

    # Whether every change needs the user's approval. Otherwise a change
    # to a file that the project's own tests cover is applied by itself.
    always_review = True

    # The language to improve when a project has several and none is named.
    improve_first = False

    # Whether find_syntax_error is always right. Otherwise SonarQube is
    # asked which files it could analyze.
    knows_syntax_errors = False

    # Whether the "exclude" setting also leaves out test files. By
    # default they stay, because they keep checking changes.
    exclude_tests = False

    # The SonarQube setting that takes a coverage file (Cobertura XML) for
    # this language. Without it, its test coverage is not sent.
    coverage_setting = None

    @property
    def can_improve(self):
        return self.fix_checker is not None and self.test_runner is not None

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
