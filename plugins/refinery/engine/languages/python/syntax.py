"""Parsing Python, and checking code and tests that Claude wrote."""

import ast
import logging
import warnings
from services.file_manager import read_source_code, SourceEncodingError

logger = logging.getLogger(__name__)

FUNCTION_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)

def is_special_name(name):
    return name.startswith("__") and name.endswith("__")

def parse_python(source_code):
    """
    Returns the syntax tree of code that Python can compile; the code is
    never run. ast.parse alone accepts more, such as "return" outside a
    function. Raises SyntaxError.
    """

    try:
        with warnings.catch_warnings():
            # Doubtful code, e.g. "x is 1", is not an error.
            warnings.simplefilter("ignore")
            tree = ast.parse(source_code)
            compile(tree, "<source>", "exec", dont_inherit=True)
    except (ValueError, RecursionError, MemoryError) as error:
        raise SyntaxError(f"Python cannot compile this code: {error}") from error

    return tree

def validate_code(source_code):
    try:
        parse_python(source_code)
        logger.info("Source code syntax validation passed.")
        return True
    except SyntaxError as error:
        logger.warning(
            "Syntax validation failed at line %s: %s",
            error.lineno,
            error.msg
        )
        return False

def has_test_function(tree):
    for node in tree.body:
        if isinstance(node, FUNCTION_TYPES):
            if node.name.startswith("test_"):
                return True

        if isinstance(node, ast.ClassDef):
            if node.name.startswith("Test"):
                for method in node.body:
                    if isinstance(method, FUNCTION_TYPES):
                        if method.name.startswith("test_"):
                            return True

    return False

def imports_module(tree, module_name):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == module_name:
                    return True

        if isinstance(node, ast.ImportFrom):
            if node.module == module_name:
                return True

            # "from shop import price" imports the module shop.price.
            if not node.level and any(f"{node.module}.{alias.name}" == module_name for alias in node.names):
                return True

    return False

def validate_test_code(test_code, module_name=None):
    try:
        tree = parse_python(test_code)
    except SyntaxError as error:
        logger.warning(
            "Test code syntax validation failed at line %s: %s",
            error.lineno,
            error.msg
        )
        return False

    if not has_test_function(tree):
        logger.warning("No test functions found in generated code.")
        return False

    # Tests that never import the module under test cannot verify it.
    if module_name is not None and not imports_module(tree, module_name):
        logger.warning(
            "Generated tests do not import the module under test: %s",
            module_name
        )
        return False

    logger.info("Test code validation passed.")
    return True

def find_syntax_error(file_path):
    """Why Python cannot read or parse the file, or None when it can."""

    try:
        parse_python(read_source_code(file_path))
    except SourceEncodingError as error:
        return str(error)
    except SyntaxError as error:
        # No line: e.g. null bytes, or code that is nested too deeply.
        place = f" at line {error.lineno}" if error.lineno else ""

        return f"Syntax error{place}: {error.msg}"

    return None
