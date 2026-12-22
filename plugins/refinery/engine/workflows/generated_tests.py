"""
Lets Claude write tests for a file that no project test covers.
"""

import logging
import posixpath
from core.services import AssistantError
from services.file_manager import read_project_file
from services.prompts import get_generator_prompt
from services.sandbox import GENERATED_TESTS_DIR
from languages import find_language, join_names
from project.test_runs import run_project_tests_with_output

logger = logging.getLogger(__name__)

def get_generated_test_path(file_name, project_files, taken=()):
    # taken: paths already chosen in this run; "shop.checkout" and
    # "shop_checkout" would otherwise get the same file.
    test_path = posixpath.join(GENERATED_TESTS_DIR, file_name)
    counter = 1

    while test_path in project_files.all_files or test_path in taken:
        test_path = posixpath.join(GENERATED_TESTS_DIR, number_file_name(file_name, counter))
        counter += 1

    return test_path

def number_file_name(file_name, number):
    """("test_cart.py", 2) → "test_cart_2.py"; the whole ending stays, as in "cart_2.test.ts"."""

    stem, dot, ending = file_name.partition(".")

    return f"{stem}_{number}{dot}{ending}"

def generate_tests(source_code, import_name, language, assistant, feedback=None):
    logger.info("Generating functional tests.")

    return assistant.ask(
        language.test_writer.create_prompt(source_code, import_name, feedback),
        get_generator_prompt(join_names(language.names.values(), "and"))
    )

def generate_project_tests(project_root, project_files, path, graph, config, services, test_path):
    """
    Generates tests for one untested project file into test_path. The
    tests must import the file and pass with the original code in the
    sandbox. Returns (test_path, test_code) or None.
    """

    language = find_language(path)
    writer = language.test_writer
    # Also the name the approval step looks for in the tests.
    import_name = writer.get_import_name(graph, path)

    if import_name is None:
        logger.warning("No test can import %s: its path is no valid import name.", path)
        return None

    source_code = read_project_file(project_root, path)

    feedback = None

    for attempt in range(1, config["test_generation_max_attempts"] + 1):
        logger.info(
            "Test generation for %s, attempt %s/%s.",
            path,
            attempt,
            config["test_generation_max_attempts"]
        )

        try:
            test_code = generate_tests(source_code, import_name, language, services.assistant, feedback)
        except AssistantError:
            logger.warning("Test generation request failed.")
            continue

        if not writer.is_valid_test(test_code, import_name):
            feedback = f"The answer was not usable: {writer.describe_valid_test(import_name)}"
            continue

        # Generated tests describe the current behavior, so they must
        # pass with the original code before they can judge a candidate.
        passed, output = run_project_tests_with_output(
            project_root,
            project_files,
            {test_path: test_code},
            config["project_test_timeout"],
            config["sandbox"],
            services.containers
        )

        if passed:
            return test_path, test_code

        logger.warning("Generated tests fail on the original code: %s", path)
        feedback = (
            "The tests failed when run against the original code, so they expect "
            "behavior the code does not have. The end of the test output:\n" + output
        )

    return None
