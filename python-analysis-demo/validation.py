import ast
import logging

logger = logging.getLogger(__name__)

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

def validate_test_code(test_code):
    try:
        tree = ast.parse(test_code)
    except SyntaxError as error:
        logger.warning(
            "Test code syntax validation failed at line %s: %s",
            error.lineno,
            error.msg
        )
        return False

    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            if node.name.startswith("test_"):
                logger.info("Test code validation passed.")
                return True

        if isinstance(node, ast.ClassDef):
            if node.name.startswith("Test"):
                for method in node.body:
                    if isinstance(method, ast.FunctionDef):
                        if method.name.startswith("test_"):
                            logger.info("Test code validation passed.")
                            return True

    logger.warning("No test functions found in generated code.")
    return False