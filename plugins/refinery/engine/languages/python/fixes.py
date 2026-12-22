"""Checks of a fix in a Python file, and what Claude is told about the file."""

import io
import re
import tokenize
from services.file_manager import read_source_code, resolve_project_path, split_lines
from languages.base import FixChecker
from languages.python.api import (
    extract_module_names,
    extract_public_api,
    find_api_breaks,
    get_protected_members,
    get_public_names
)
from languages.python.modules import get_used_members
from languages.python.syntax import validate_code

def is_package_file(path):
    return path.rpartition("/")[2] == "__init__.py"

def read_file(project_root, relative_path):
    return read_source_code(resolve_project_path(project_root, relative_path))

class PythonFixChecker(FixChecker):
    empty_values = "None"
    prompt_rules = (
        "Never hide an issue with a comment such as NOSONAR, noqa or type: ignore.\n"
    )
    suppression = re.compile(r"NOSONAR|\bnoqa\b|(type|pyright|mypy):\s*ignore|pylint:\s*disable", re.IGNORECASE)

    def is_valid_code(self, source_code, path):
        return validate_code(source_code)

    def find_problem(self, source_code, candidate_code, path, graph):
        hidden = self.find_hidden_issues(source_code, candidate_code, path)

        if hidden:
            return hidden

        # Code outside of the project may use the public names: nobody can
        # see from here who installed it, or started it as a command.
        names = graph.used_names[path] | get_public_names(source_code, is_package_file(path))
        breaks = find_api_breaks(source_code, candidate_code, names, get_used_members(graph, path))

        return f"api_break: {'; '.join(breaks)}" if breaks else None

    def describe_context(self, project_root, path, graph):
        """
        The public API of the project modules the file imports, and the
        names other files (including tests) use from it. The full source
        code of other files is not included, to save tokens.
        """

        lines = ["Project modules used by this file:"]

        for imported_path in sorted(graph.imports[path]):
            try:
                public_api = extract_public_api(read_file(project_root, imported_path))
            except SyntaxError:
                public_api = {}

            signatures = "; ".join(
                name if signature in ("variable", "import") else signature
                for name, signature in sorted(public_api.items())
            )

            lines.append(f"- {imported_path}: {signatures or 'no public names'}")

        if len(lines) == 1:
            lines.append("- none")

        used_names = sorted(graph.used_names[path])
        dependents = sorted(graph.dependents[path])
        tests = sorted(graph.tests_for[path])

        lines.append(
            "Files that use this file: "
            + (", ".join(dependents + tests) or "none")
        )
        lines.append(
            "Names used by other files (keep them and their signatures): "
            + (", ".join(used_names) or "none")
        )

        try:
            source_code = read_file(project_root, path)
            names = extract_module_names(source_code)
            public = [
                name if names[name] in ("variable", "import") else names[name]
                for name in sorted(get_public_names(source_code, is_package_file(path)))
            ]
            members = get_protected_members(source_code, get_used_members(graph, path))
        except SyntaxError:
            public = members = []

        if public:
            lines.append(
                "Public names of this file (keep every one, with exactly the same signature, "
                "whether it is listed as used or not): " + "; ".join(public)
            )

        if members:
            lines.append(
                "Class members other files may use (keep them and their signatures): "
                + "; ".join(members)
            )

        return "\n".join(lines)

    def get_comments(self, source_code, path):
        try:
            return [
                (token.start[0], token.string.strip())
                for token in tokenize.generate_tokens(io.StringIO(source_code).readline)
                if token.type == tokenize.COMMENT
            ]
        except (tokenize.TokenError, SyntaxError):
            return []

    def get_header_end(self, source_code, path):
        try:
            for token in tokenize.generate_tokens(io.StringIO(source_code).readline):
                if token.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.ENCODING):
                    return token.start[0]
        except (tokenize.TokenError, SyntaxError):
            return 1

        return len(split_lines(source_code)) + 1

    def get_comment_block(self, source_code, line, path):
        lines = split_lines(source_code)

        def is_comment_line(number):
            return 1 <= number <= len(lines) and lines[number - 1].lstrip().startswith("#")

        if not is_comment_line(line):
            return set()

        start = end = line

        while is_comment_line(start - 1):
            start -= 1

        while is_comment_line(end + 1):
            end += 1

        return set(range(start, end + 1))
