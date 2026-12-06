"""
Validation of MCP tool arguments (paths, project key) and of
LLM-generated code and tests.
"""

import ast
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

TEST_FUNCTION_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)

def validate_code(source_code):
    try:
        ast.parse(source_code)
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
        if isinstance(node, TEST_FUNCTION_TYPES):
            if node.name.startswith("test_"):
                return True

        if isinstance(node, ast.ClassDef):
            if node.name.startswith("Test"):
                for method in node.body:
                    if isinstance(method, TEST_FUNCTION_TYPES):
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

    return False

def validate_test_code(test_code, module_name=None):
    try:
        tree = ast.parse(test_code)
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

# ---------------------------------------------------------------------
# MCP tool argument validation
# ---------------------------------------------------------------------

def validate_file_path(file_path: str, project_root: Path) -> Path:
    path = Path(file_path)

    if not path.is_absolute():
        raise ValueError("An absolute file path is required.")

    resolved_path = path.resolve()

    if not resolved_path.is_relative_to(project_root):
        raise ValueError(f"File is outside the project directory: {file_path}"
    )

    if not resolved_path.exists():
        raise FileNotFoundError(
            f"File not found: {file_path}"
        )

    if not resolved_path.is_file():
        raise ValueError(
            f"Path is not a file: {file_path}"
        )

    if resolved_path.suffix.lower() != ".py":
        raise ValueError(
            f"Only Python files are supported: {file_path}"
        )

    return resolved_path

def validate_project_key(project_key: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]+", project_key):
        raise ValueError("Invalid project key format.")

    if project_key.isdigit():
        raise ValueError("Project key cannot contain only digits.")

    return project_key

def validate_project_root(project_root: str) -> Path:
    path = Path(project_root)

    if not path.is_absolute():
        raise ValueError("An absolute project path is required.")

    resolved_path = path.resolve()

    if not resolved_path.exists():
        raise FileNotFoundError(
            f"Project directory not found: {project_root}"
        )

    if not resolved_path.is_dir():
        raise ValueError(
            f"Path is not a directory: {project_root}"
        )

    return resolved_path

def validate_test_file(
    test_file_path: str | None,
    source_file_path: Path,
    project_root: Path
) -> Path | None:

    if test_file_path is None:
        return None

    test_path = validate_file_path(
        test_file_path,
        project_root
    )

    if test_path == source_file_path:
        raise ValueError(
            "Source and test files cannot be the same."
        )

    return test_path
