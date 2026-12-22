"""
Saves approved generated tests into the project.
"""

import logging
import posixpath
from collections import Counter
from core.progress import report_progress
from services.file_manager import resolve_project_path
from languages import get_language_by_key
from project.test_runs import run_project_tests
from workflows.analyze import scan_project
from workflows.generated_tests import number_file_name

logger = logging.getLogger(__name__)

def choose_test_folder(test_paths):
    # Next to the project's own tests, so its test settings collect them.
    folders = Counter(posixpath.dirname(path) for path in sorted(test_paths))

    return folders.most_common(1)[0][0] if folders else "tests"

def save_generated_tests(project_root, generated_tests, config, containers):
    """
    Saves approved generated tests into the project as new files, in the
    folder that holds most of the tests the project's test tool collects.
    They are kept only if it then collects them (a folder outside
    testpaths would leave them unused) and the project's suite passes
    with them; otherwise they are removed again, so they can never break
    a later run. Returns (saved_paths, note); note says why nothing was
    saved.
    """

    writer = get_language_by_key(config["target"]).test_writer

    def collect(project_files):
        return writer.find_collected_tests(
            project_root, project_files, config["project_test_timeout"], config["sandbox"], containers
        )

    project_files, _ = scan_project(project_root, config)
    folder = choose_test_folder(collect(project_files) or project_files.test_files)
    folder_path = resolve_project_path(project_root, folder or ".")
    folder_existed = folder_path.is_dir()
    saved = []

    def remove_saved():
        for relative_path in saved:
            resolve_project_path(project_root, relative_path).unlink(missing_ok=True)

        if not folder_existed and folder_path.is_dir() and not any(folder_path.iterdir()):
            folder_path.rmdir()

    try:
        folder_path.mkdir(parents=True, exist_ok=True)

        for test in generated_tests:
            file_name = posixpath.basename(test["path"])
            relative_path = posixpath.join(folder, file_name)
            counter = 1

            while resolve_project_path(project_root, relative_path).exists():
                relative_path = posixpath.join(folder, number_file_name(file_name, counter))
                counter += 1

            # "x" never overwrites a file of the user's.
            with open(resolve_project_path(project_root, relative_path), "x", encoding="utf-8", newline="") as file:
                file.write(test["code"])

            saved.append(relative_path)

        report_progress("Running the project's tests with the saved generated tests.")
        project_files, _ = scan_project(project_root, config)

        if not set(saved) <= collect(project_files):
            note = (
                "The project's test settings (for example pytest's testpaths) do not collect tests in "
                f"{folder or 'the project root'}, so the generated tests were not saved."
            )
        elif run_project_tests(
            project_root, project_files, {}, config["project_test_timeout"], config["sandbox"], containers
        ):
            logger.info("Generated tests saved: %s", saved)
            return saved, None
        else:
            note = "The generated tests failed with the project's own test settings, so they were not saved."
    except (OSError, ValueError, RuntimeError, TimeoutError) as error:
        # Also Docker or the sandbox failing (RuntimeError): saving tests
        # is optional and never fails the applied change (TX-04).
        note = f"The generated tests could not be saved: {error}"
    except BaseException:
        # The user stopped the run: unchecked tests never stay behind.
        remove_saved()
        raise

    remove_saved()
    logger.warning(note)

    return [], note
