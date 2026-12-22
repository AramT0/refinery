"""JavaScript and TypeScript: they import each other and share their tests."""

from languages.base import Language
from languages.javascript.files import (
    KEY,
    SCRIPT_EXTENSIONS,
    find_nested_packages,
    is_script_test_file,
    why_script_is_skipped
)
from languages.javascript.fixes import ScriptFixChecker
from languages.javascript.imports import read_script_graph
from languages.javascript.node_runner import NodeRunner

class JavaScript(Language):
    key = KEY
    names = {"javascript": "JavaScript", "typescript": "TypeScript"}
    extensions = SCRIPT_EXTENSIONS
    fix_checker = ScriptFixChecker()
    test_runner = NodeRunner()
    exclude_tests = True

    def is_test_file(self, path):
        return is_script_test_file(path)

    def why_skipped(self, project_root, path):
        return why_script_is_skipped(project_root, path)

    def find_nested_projects(self, project_root, paths):
        return find_nested_packages(project_root, paths)

    def read_graph(self, project_root, files):
        return read_script_graph(project_root, files)

LANGUAGE = JavaScript()
