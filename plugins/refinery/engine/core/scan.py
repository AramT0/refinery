"""The result of looking at a project once: its files and what each of them is."""

from dataclasses import dataclass, field

# What a file is to the engine.
SOURCE = "source"
TEST = "test"
# Matched by the "exclude" setting.
EXCLUDED = "excluded"
# Generated or not code at all: left out without a warning.
SKIPPED = "skipped"

class ProjectTooLargeError(ValueError):
    pass

@dataclass(frozen=True)
class ScannedFile:
    # Relative to the project root with "/" as separator, e.g.
    # "shop/cart.py". This keeps paths stable across operating systems
    # and usable as SonarQube paths and JSON keys.
    path: str
    language: str
    role: str
    # Why the file is left out; None for source and test files.
    reason: str | None = None

@dataclass(frozen=True)
class ProjectScan:
    """
    Every file of a supported language, sorted by path. It is never
    edited: after files were changed, the project is scanned again.
    """

    files: tuple[ScannedFile, ...] = ()

    def paths(self, role, languages):
        return [file.path for file in self.files if file.role == role and file.language in languages]

@dataclass
class ProjectFiles:
    """The files of one language that a run works on."""

    source_files: list[str] = field(default_factory=list)
    test_files: list[str] = field(default_factory=list)

    # Source files matched by the "exclude" setting: not scored and never
    # changed, but still copied into the sandbox and read for imports.
    excluded_files: list[str] = field(default_factory=list)

    # Folders that the run of the generated tests also needs on the
    # import path (see Language.get_test_import_roots).
    generated_test_roots: list[str] = field(default_factory=list)

    @property
    def all_files(self):
        return sorted(self.source_files + self.test_files + self.excluded_files)

@dataclass
class AnalysisFiles:
    """The files of one analysis, of every language it covers."""

    # Language key → its files
    by_language: dict[str, ProjectFiles] = field(default_factory=dict)
    skipped_files: list[str] = field(default_factory=list)
    # Source files that should be in the report but cannot be: path → why.
    not_analyzed: dict[str, str] = field(default_factory=dict)

    def collect(self, name):
        """The source_files, test_files or excluded_files of all languages."""

        return sorted(path for files in self.by_language.values() for path in getattr(files, name))
