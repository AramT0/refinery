"""How a project's files are connected."""

from dataclasses import dataclass, field

@dataclass
class DependencyGraph:
    """
    One graph for every language. A file is known by its path, relative
    to the project root, e.g. "shop/cart.py".
    """

    # The source files that can be imported. A file that no import can
    # name (see unnamed_files, duplicate_names) is not one of them.
    files: set[str] = field(default_factory=set)

    # Path → the name the language itself gives the file, e.g.
    # "shop/cart.py" → "shop.cart". Not every language has such names.
    names: dict[str, str] = field(default_factory=dict)

    # Path → source files it imports, and the other way round
    imports: dict[str, set[str]] = field(default_factory=dict)
    dependents: dict[str, set[str]] = field(default_factory=dict)

    # Path → test files that test it
    tests_for: dict[str, set[str]] = field(default_factory=dict)

    # Path → names other project files use from it. "*" means all.
    used_names: dict[str, set[str]] = field(default_factory=dict)

    # Files nobody writes tests for, e.g. an empty one.
    need_no_tests: set[str] = field(default_factory=set)

    # Files whose own imports nobody could read.
    unknown_links: set[str] = field(default_factory=set)

    # Files the language's reader could not parse. syntax_errors are those
    # of a language that is sure about it (Language.knows_syntax_errors).
    parse_errors: list[str] = field(default_factory=list)
    syntax_errors: list[str] = field(default_factory=list)

    # Informational findings for the project report
    cycles: list[list[str]] = field(default_factory=list)
    unreadable_files: list[str] = field(default_factory=list)
    dynamic_imports: list[str] = field(default_factory=list)
    duplicate_names: list[str] = field(default_factory=list)
    unnamed_files: list[str] = field(default_factory=list)
    excluded_files: list[str] = field(default_factory=list)

    # Language key → what only that language's own code reads
    private: dict[str, object] = field(default_factory=dict)

    @classmethod
    def for_files(cls, paths, **values):
        """A graph of files without any connection yet."""

        links = {name: {path: set() for path in paths} for name in ("imports", "dependents", "tests_for", "used_names")}

        return cls(files=set(paths), **links, **values)

    def add(self, other):
        """Adds the graph of another language, whose files are all different ones."""

        for name, value in vars(other).items():
            own = getattr(self, name)

            if isinstance(value, list):
                own.extend(value)
            else:
                own.update(value)

    def untested_files(self):
        return sorted(
            path for path in self.files
            if not self.tests_for[path] and path not in self.need_no_tests | self.unknown_links
        )
