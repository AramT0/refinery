"""Python."""

from languages.base import Language
from languages.python import modules
from languages.python.files import is_test_file
from languages.python.syntax import find_syntax_error

class Python(Language):
    key = modules.KEY
    names = {"python": "Python"}
    extensions = {".py": "python"}
    can_improve = True
    knows_syntax_errors = True

    def is_test_file(self, path):
        return is_test_file(path)

    def read_graph(self, project_root, files):
        return modules.read_graph(project_root, files)

    def find_syntax_error(self, file_path):
        return find_syntax_error(file_path)

    def get_test_import_roots(self, graph):
        return modules.get_test_import_roots(graph)

LANGUAGE = Python()
