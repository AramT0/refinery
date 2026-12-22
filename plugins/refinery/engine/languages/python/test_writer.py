"""Lets Claude write pytest tests for a Python file that has none."""

import re
from languages.base import TestWriter
from languages.python.modules import get_importable_name, get_test_import_roots
from languages.python.pytest_runner import collect_test_files
from languages.python.syntax import validate_test_code
from services.prompts import describe_previous_attempt

class PytestWriter(TestWriter):
    def get_import_name(self, graph, path):
        return get_importable_name(graph, path)

    def get_file_name(self, graph, path):
        # "shop.checkout" → "test_shop_checkout.py". Only letters, digits
        # and "_", so pytest can import the test itself.
        return "test_" + re.sub(r"\W", "_", graph.names[path]) + ".py"

    def create_prompt(self, source_code, import_name, feedback):
        return create_test_prompt(source_code, import_name, feedback)

    def describe_valid_test(self, import_name):
        return f"it must be valid Python, contain pytest test functions and import the {import_name} module."

    def is_valid_test(self, test_code, import_name=None):
        return validate_test_code(test_code, import_name)

    def find_collected_tests(self, project_root, project_files, test_timeout, sandbox_config, containers):
        return collect_test_files(project_root, project_files, test_timeout, sandbox_config, containers)

    def get_import_roots(self, graph):
        return get_test_import_roots(graph)

def create_test_prompt(source_code, import_name, feedback=None):
    # import_name is the package path, e.g. "shop.checkout".
    return (
        "Original Python source code:\n"
        "<source_code>\n"
        f"{source_code}\n"
        "</source_code>\n\n"
        f"{describe_previous_attempt(feedback)}"
        "Generate functional tests using pytest.\n\n"
        f"Import the functions under test from the {import_name} module.\n"
        "Preserve the observable behavior of the original source code.\n"
        "Include normal cases and relevant edge cases.\n"
        "Use meaningful assertions.\n"
        "Do not modify the original source code.\n"
        "Do not use external services or network access.\n"
        "Return only the Python test code.\n"
        "Do not include explanations or Markdown code fences."
    )
