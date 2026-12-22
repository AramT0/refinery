"""Python."""

from languages.base import Language
from languages.python import modules
from languages.python.files import is_test_file
from languages.python.fixes import PythonFixChecker
from languages.python.pytest_runner import PytestRunner
from languages.python.syntax import find_syntax_error
from languages.python.test_writer import PytestWriter

class Python(Language):
    key = modules.KEY
    names = {"python": "Python"}
    extensions = {".py": "python"}
    fix_checker = PythonFixChecker()
    test_runner = PytestRunner()
    test_writer = PytestWriter()
    always_review = False
    improve_first = True
    knows_syntax_errors = True
    coverage_setting = "sonar.python.coverage.reportPaths"

    def is_test_file(self, path):
        return is_test_file(path)

    def read_graph(self, project_root, files):
        return modules.read_graph(project_root, files)

    def find_syntax_error(self, file_path):
        return find_syntax_error(file_path)

LANGUAGE = Python()
