import functools
import inspect
import logging
from typing import Literal
import anyio.from_thread
import anyio.lowlevel
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from languages import LANGUAGES, join_names
from core.progress import progress_reporter
from core.logger_config import setup_logging
from workflows.analyze import run_analysis, run_project_analysis
from workflows.report_details import leave_out_clean_files
from workflows.improve import improve_project as run_project_improvement
from workflows.approve import apply_approved_changes as apply_changes
from core.config import (
    get_config,
    get_default_config,
    get_sonar_properties,
    initialize_environment,
    SetupError
)
from workflows.setup_check import check_setup as run_setup_check
from core.services import Services
from services.claude import Claude
from services.docker import Docker
from services.sonarqube import SonarQube
from services.run_lock import project_lock, ProjectBusyError
from services.file_manager import recover_interrupted_change
from workflows.docker_cleanup import clean_up_images
from workflows.backups import (
    BackupError,
    list_backups as find_backups,
    restore_backup as restore_from_backup
)
from workflows.validation import (
    validate_chosen_files,
    validate_project_key,
    validate_project_root,
    validate_file_path
)

logger = logging.getLogger(__name__)

mcp = MCPServer("Refinery")

# The keys improve_project accepts, straight from the languages.
IMPROVABLE = tuple(language.key for language in LANGUAGES if language.can_improve)

def list_languages(condition=lambda language: True):
    names = sorted(name for language in LANGUAGES if condition(language) for name in language.names.values())

    return join_names(names, "and") if names else "none"

# Placeholders in the tools' descriptions, so that these always tell what
# the installed languages can do.
LANGUAGE_FACTS = {
    "{languages}": list_languages(),
    "{improvable}": list_languages(lambda language: language.can_improve),
    "{generated}": list_languages(lambda language: language.can_improve and language.test_writer is not None)
}

def create_services(project_root):
    """The real SonarQube, Claude and Docker, with the project's settings. Nothing is contacted yet."""

    config = get_config(str(project_root))

    return Services(
        analyzer=SonarQube(
            get_sonar_properties()["sonar.host.url"],
            config["max_wait_time"],
            config["api_timeout"],
            config["polling_interval"]
        ),
        assistant=Claude(config["llm_timeout"], config.get("llm_model")),
        containers=Docker()
    )

def describe_languages(function):
    for placeholder, text in LANGUAGE_FACTS.items():
        function.__doc__ = function.__doc__.replace(placeholder, text)

    return function

# Errors whose message tells the user what to do. The MCP library hides
# the message of any other exception, so these are passed on as ToolError.
# RuntimeError and TimeoutError cover Docker stopping during a run, a failed
# or slow SonarQube analysis and a restore that could not be verified.
USER_ERRORS = (SetupError, ProjectBusyError, BackupError, ValueError, FileNotFoundError, RuntimeError, TimeoutError)

def user_errors(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except USER_ERRORS as error:
            logger.warning("Tool %s failed: %s", function.__name__, error)
            raise ToolError(str(error)) from error

    return wrapper

def locked(operation):
    """
    Runs a tool while holding the project's run lock, so two runs never
    work on the same project at the same time, and sends the workflow's
    progress messages to the client while it runs. A call the user
    cancelled stops at the workflow's next step.
    """

    def decorator(function):
        signature = inspect.signature(function)

        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            arguments = signature.bind(*args, **kwargs).arguments
            ctx = arguments.get("ctx")

            # Checked before the lock, which creates <project>/.refinery.
            project_root = validate_project_root(arguments["project_root"])

            with project_lock(project_root, operation):
                # A change interrupted in an earlier run (the process was
                # killed) is undone before anything else sees the project
                # (TX-10).
                recovered = recover_interrupted_change(project_root)

                if recovered is not None:
                    logger.warning("Undid an interrupted change: %s", recovered)

                if ctx is None:
                    return function(*args, **kwargs)

                # Tools run in a worker thread; progress notifications are
                # sent on the server's event loop.
                token = anyio.from_thread.run_sync(anyio.lowlevel.current_token)

                def send(step, message):
                    anyio.from_thread.run(ctx.report_progress, step, None, message, token=token)

                # A thread cannot be stopped from outside, so the workflow
                # looks at every step whether the user cancelled the call.
                with progress_reporter(send, check_cancelled=anyio.from_thread.check_cancelled):
                    return function(*args, **kwargs)

        return wrapper

    return decorator


@mcp.tool()
@user_errors
@locked("analysis")
@describe_languages
def analyze_code(
    source_file_path: str,
    project_key: str,
    project_root: str,
    ctx: Context | None = None
) -> dict:
    """
    Analyze one source file using SonarQube. Languages: {languages}.

    Args:
        source_file_path: Absolute path to the source file.
        project_key: SonarQube project identifier.
        project_root: Absolute path to the project directory.
    """

    logger.info("Code analysis tool requested.")

    # Reports a missing SONAR_TOKEN with instructions instead of failing later.
    initialize_environment()

    project_key = validate_project_key(project_key)

    root_path = validate_project_root(project_root)

    source_path = validate_file_path(
        source_file_path,
        root_path
    )

    config = get_config(str(root_path))

    report = run_analysis(
        str(source_path),
        project_key,
        str(root_path),
        create_services(root_path).analyzer,
        config
    )

    return report

@mcp.tool()
@user_errors
@locked("improvement")
@describe_languages
def improve_code(
    source_file_path: str,
    project_key: str,
    project_root: str,
    ctx: Context | None = None
) -> dict:
    """
    Improve one source file of a project using SonarQube and LLM.
    Languages: {improvable}.

    Runs the improve_project workflow on this file only: the project's
    full test suite must pass. When no project test imports the file,
    tests are generated for these languages: {generated}; in others the
    file needs a passing test of its own. Returns the same result as
    improve_project.

    Writes nothing: the tested change comes back as review_required, and
    apply_approved_changes writes it after the user said yes. Only a user
    who turned review_all_changes off gets changes without being asked.

    Args:
        source_file_path: Absolute path to the source file.
        project_key: SonarQube project identifier.
        project_root: Absolute path to the project directory.
    """

    logger.info("Code improvement tool requested.")

    # Reports a missing SONAR_TOKEN with instructions instead of failing later.
    initialize_environment()

    project_key = validate_project_key(project_key)

    root_path = validate_project_root(project_root)

    source_path = validate_file_path(
        source_file_path,
        root_path
    )

    return run_project_improvement(
        str(root_path),
        project_key,
        create_services(root_path),
        only=[source_path.relative_to(root_path).as_posix()]
    )


@mcp.tool()
@user_errors
@locked("analysis")
@describe_languages
def analyze_project(
    project_root: str,
    project_key: str,
    ctx: Context | None = None
) -> dict:
    """
    Analyze all files of a project. Languages: {languages}.

    Discovers source and test files, builds the import dependency graph
    and analyzes every source file with SonarQube in a single run.
    languages holds a score per language and the files that could not be
    analyzed; project_score is then null.
    Returns SonarQube's A to E ratings next to the engine's 0 to 100
    score for the project and per file, each file's status, the details
    of every issue, the files each file imports and is imported by, and
    dependency graph findings. Clean files without issues are only counted
    (clean_files_left_out); report_path has them all. readable_report_path is the same report
    as a page to read.
    Does not modify any project file; the report is saved in the
    project's .refinery folder.

    Args:
        project_root: Absolute path to the project directory.
        project_key: SonarQube project identifier.
    """

    logger.info("Project analysis tool requested.")

    # Reports a missing SONAR_TOKEN with instructions instead of failing later.
    initialize_environment()

    project_key = validate_project_key(project_key)

    root_path = validate_project_root(project_root)

    config = get_config(str(root_path))

    return leave_out_clean_files(run_project_analysis(
        str(root_path),
        project_key,
        create_services(root_path).analyzer,
        config
    ))


@mcp.tool()
@user_errors
@locked("improvement")
@describe_languages
def improve_project(
    project_root: str,
    project_key: str,
    language: Literal[IMPROVABLE] | None = None,
    files: list[str] | None = None,
    ctx: Context | None = None
) -> dict:
    """
    Improve the failing files of a project as one connected codebase, or
    only the files the user chose, in one language per run. Languages:
    {improvable}.

    Files are fixed by the LLM with context about the files they import
    and the names other files use from them. Candidates that remove or
    change such names are rejected, and refused ones are tried again. The
    project's full test suite must pass with all changes together.

    Writes nothing: the tested changes come back as review_required, with
    the changed lines of each file. Show them, and call
    apply_approved_changes only after the user said yes. Only a user who
    turned review_all_changes off gets changes without being asked, for
    files that existing tests cover.

    Tests are generated for these languages: {generated}; in others, files
    without a passing test are skipped.

    Args:
        project_root: Absolute path to the project directory: the
            folder with the project's own settings and package files.
        project_key: SonarQube project identifier.
        language: Which files to improve. Name it when the project has
            several languages; otherwise the engine chooses one.
            other_language_files in the result counts the files that
            were left alone.
        files: The files to improve, when the user chose some: paths
            relative to project_root or absolute, all of one language.
            Leave it out for every failing file.
    """

    logger.info("Project improvement tool requested.")

    # Reports a missing SONAR_TOKEN with instructions instead of failing later.
    initialize_environment()

    project_key = validate_project_key(project_key)

    root_path = validate_project_root(project_root)

    return run_project_improvement(
        str(root_path),
        project_key,
        create_services(root_path),
        only=None if files is None else validate_chosen_files(files, root_path),
        language=language
    )


@mcp.tool()
@user_errors
@locked("approval")
def apply_approved_changes(
    project_root: str,
    review_id: str,
    files: list[str] | None = None,
    ctx: Context | None = None
) -> dict:
    """
    Apply a change set from an improve_project or improve_code
    review_required result, after the user explicitly approved it: all
    proposed files, or with files only those the user chose.

    The engine kept the change set under its review_id; only the id is
    passed back. An unknown id or one from another project is refused
    (status review_mismatch). All checks are repeated before writing,
    and all files are applied together or not at all. Generated tests
    are saved to the project only when the user's save_generated_tests
    setting is on (see saved_tests in the result). This tool may modify
    source files.

    Args:
        project_root: Absolute path to the project directory.
        review_id: review_id from the improve_project or improve_code result.
        files: The paths from changes that the user approved, when it was
            not all of them. The others are dropped with this call.
    """

    logger.info("Approved project changes tool requested.")

    # Reports a missing SONAR_TOKEN with instructions instead of failing later.
    initialize_environment()

    root_path = validate_project_root(project_root)

    return apply_changes(str(root_path), review_id, create_services(root_path), files)


@mcp.tool()
@user_errors
def list_backups(project_root: str) -> dict:
    """
    List the backups the engine made for a project before changing files,
    newest first. Each backup has a backup_id, the time it was made, the
    score at that time and the files it contains; damaged is true for one
    that cannot be read and so cannot be restored. Backups are kept in the
    project's .refinery folder.
    Does not modify any project file.

    Args:
        project_root: Absolute path to the project directory.
    """

    logger.info("List backups tool requested.")

    root_path = validate_project_root(project_root)

    return {"project_root": str(root_path), "backups": find_backups(str(root_path))}


@mcp.tool()
@user_errors
@locked("restore")
def restore_backup(
    project_root: str,
    backup_id: str,
    ctx: Context | None = None
) -> dict:
    """
    Restore files of a project from a backup made by the engine.

    Call this tool only after the user explicitly asked to restore and
    confirmed the backup and files shown from list_backups.
    This tool modifies project files. The current state of those files
    is backed up first; the returned safety_backup_id restores it.

    Args:
        project_root: Absolute path to the project directory.
        backup_id: A backup_id returned by list_backups.
    """

    logger.info("Restore backup tool requested.")

    root_path = validate_project_root(project_root)

    return restore_from_backup(str(root_path), backup_id)


@mcp.tool()
@user_errors
def clean_up_docker(images: list[str] | None = None) -> dict:
    """
    List the Docker images Refinery made for test sandboxes, or remove some.

    Call it without images first: that only lists them, with the project,
    size and age of each. outdated_reason says why no run will use an image
    again; null means it is still in use. Show the list, ask the user which
    ones to remove, and call it again with exactly those names after a clear
    yes. Images not made by Refinery are refused. Refinery builds an image
    again when a project needs it. No project file is touched.

    Args:
        images: Names from the list to remove. Leave it out to only list.
    """

    logger.info("Docker cleanup tool requested.")

    return clean_up_images(Docker(), images)


@mcp.tool()
@user_errors
def check_setup(include_claude_sign_in: bool = True) -> dict:
    """
    Check that everything the engine needs is installed and working:
    Python, the data folder, SONAR_TOKEN, the SonarQube server and token,
    the SonarScanner, Docker and the sandbox image, and the Claude Code
    CLI. Each failed check explains how to fix it.

    Call this first when another tool fails with a setup problem, or when
    the user asks whether the engine is set up. Does not modify any file.

    Args:
        include_claude_sign_in: Also send one short test prompt to Claude
            to confirm the CLI is signed in. Uses a small amount of usage.
    """

    logger.info("Setup check tool requested.")

    return run_setup_check(include_claude_sign_in)


def main():
    # Invalid settings must not stop the server: check_setup and every
    # tool then explain them (BUG-11).
    try:
        setup_logging(get_config())
    except SetupError as error:
        setup_logging(get_default_config())
        logger.error("Settings invalid: %s", error)

    # The server starts even when setup is incomplete, so the tools can
    # report what is missing instead of the server failing silently.
    try:
        initialize_environment()
    except SetupError as error:
        logger.error("Setup incomplete: %s", error)

    logger.info("Starting MCP server.")
    mcp.run(transport="stdio")

if __name__ == "__main__":
    main()
