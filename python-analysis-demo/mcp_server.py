import functools
import inspect
import logging
import anyio.from_thread
import anyio.lowlevel
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from progress import progress_reporter
from logger_config import setup_logging
from analysis import run_analysis, run_project_analysis
from improvement import improve_file, improve_project as run_project_improvement
from approval import (
    apply_approved_code as apply_code,
    apply_approved_changes as apply_changes
)
from config import (
    get_config,
    get_sonar_properties,
    initialize_environment,
    SetupError
)
from setup_check import check_setup as run_setup_check
from run_lock import project_lock, ProjectBusyError
from backups import (
    BackupError,
    list_backups as find_backups,
    restore_backup as restore_from_backup
)
from validation import (
    validate_project_key,
    validate_project_root,
    validate_file_path,
    validate_test_file
)

logger = logging.getLogger(__name__)

mcp = MCPServer("Python Code Analyzer")

# Errors whose message tells the user what to do. The MCP library hides
# the message of any other exception, so these are passed on as ToolError.
USER_ERRORS = (SetupError, ProjectBusyError, BackupError, ValueError, FileNotFoundError)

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
    progress messages to the client while it runs.
    """

    def decorator(function):
        signature = inspect.signature(function)

        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            arguments = signature.bind(*args, **kwargs).arguments
            ctx = arguments.get("ctx")

            with project_lock(arguments["project_root"], operation):
                if ctx is None:
                    return function(*args, **kwargs)

                # Tools run in a worker thread; progress notifications are
                # sent on the server's event loop.
                token = anyio.from_thread.run_sync(anyio.lowlevel.current_token)

                def send(step, message):
                    anyio.from_thread.run(ctx.report_progress, step, None, message, token=token)

                with progress_reporter(send):
                    return function(*args, **kwargs)

        return wrapper

    return decorator


@mcp.tool()
@user_errors
@locked("analysis")
def analyze_code(
    source_file_path: str,
    project_key: str,
    project_root: str,
    ctx: Context | None = None
) -> dict:
    """
    Analyze a Python source file using SonarQube.

    Args:
        source_file_path: Absolute path to the Python source file.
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

    properties = get_sonar_properties()
    config = get_config(str(root_path))

    report = run_analysis(
        str(source_path),
        project_key,
        str(root_path),
        properties,
        config
    )

    return report

@mcp.tool()
@user_errors
@locked("improvement")
def improve_code(
    source_file_path: str,
    project_key: str,
    project_root: str,
    test_file_path: str | None = None,
    ctx: Context | None = None
) -> dict:
    """
    Improve a Python source file using SonarQube and LLM.

    May modify the source file when existing tests are used.
    Returns proposed code for review when generated tests are used.

    Args:
        source_file_path: Absolute path to the Python source file.
        project_key: SonarQube project identifier.
        project_root: Absolute path to the project directory.
        test_file_path: Optional absolute path to an existing test file.
            If omitted, tests will be generated automatically.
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

    test_path = validate_test_file(
        test_file_path,
        source_path,
        root_path
    )

    result = improve_file(
        source_file_path=str(source_path),
        project_key=project_key,
        project_root=str(root_path),
        test_file_path=(
            str(test_path)
            if test_path is not None
            else None
        )
    )

    return result


@mcp.tool()
@user_errors
@locked("approval")
def apply_approved_code(
    proposed_code: str,
    generated_tests: str,
    original_code_hash: str,
    source_file_path: str,
    project_key: str,
    project_root: str,
    review_id: str,
    ctx: Context | None = None
) -> dict:
    """
    Apply reviewed source code using approved tests.

    Call this tool only after explicit user approval of
    the proposed code and generated tests.

    This tool may modify the specified source file.

    Use the exact source file path, project key, project root,
    proposed code, generated tests, original code hash and review id
    associated with the reviewed improvement result. Anything that
    differs from the reviewed result is refused (status review_mismatch).

    Args:
        proposed_code: Approved source code.
        generated_tests: Approved generated test code.
        original_code_hash: Hash of the original source code.
        source_file_path: Absolute path to the Python source file.
        project_key: SonarQube project identifier.
        project_root: Absolute path to the project directory.
        review_id: review_id from the improve_code result.
    """

    logger.info("Approved code application tool requested.")

    # Reports a missing SONAR_TOKEN with instructions instead of failing later.
    initialize_environment()

    project_key = validate_project_key(project_key)

    root_path = validate_project_root(project_root)

    source_path = validate_file_path(
        source_file_path,
        root_path
    )

    return apply_code(
        proposed_code=proposed_code,
        generated_tests=generated_tests,
        original_code_hash=original_code_hash,
        source_file_path=str(source_path),
        project_key=project_key,
        project_root=str(root_path),
        review_id=review_id
    )


@mcp.tool()
@user_errors
@locked("analysis")
def analyze_project(
    project_root: str,
    project_key: str,
    ctx: Context | None = None
) -> dict:
    """
    Analyze all Python files of a project as one connected codebase.

    Discovers source and test files, builds the import dependency graph
    and analyzes every source file with SonarQube in a single run.
    Returns the project score, a score per file, the files each file
    imports and is imported by, and dependency graph findings.
    Does not modify any file.

    Args:
        project_root: Absolute path to the project directory.
        project_key: SonarQube project identifier.
    """

    logger.info("Project analysis tool requested.")

    # Reports a missing SONAR_TOKEN with instructions instead of failing later.
    initialize_environment()

    project_key = validate_project_key(project_key)

    root_path = validate_project_root(project_root)

    properties = get_sonar_properties()
    config = get_config(str(root_path))

    return run_project_analysis(
        str(root_path),
        project_key,
        properties,
        config
    )


@mcp.tool()
@user_errors
@locked("improvement")
def improve_project(
    project_root: str,
    project_key: str,
    ctx: Context | None = None
) -> dict:
    """
    Improve all failing Python files of a project as one connected codebase.

    Files are fixed by the LLM with context about the files they import
    and the names other files use from them. Candidates that remove or
    change names used by other files are rejected. The project's full
    test suite must pass with all changes together. The changes of one
    attempt are applied together or not at all, and are rolled back
    when the project's total penalty increases.

    Only files covered by existing tests are changed automatically.
    May modify source files of the project.

    Args:
        project_root: Absolute path to the project directory.
        project_key: SonarQube project identifier.
    """

    logger.info("Project improvement tool requested.")

    # Reports a missing SONAR_TOKEN with instructions instead of failing later.
    initialize_environment()

    project_key = validate_project_key(project_key)

    root_path = validate_project_root(project_root)

    return run_project_improvement(
        str(root_path),
        project_key
    )


@mcp.tool()
@user_errors
@locked("approval")
def apply_approved_changes(
    changes: list[dict],
    generated_tests: list[dict],
    project_key: str,
    project_root: str,
    review_id: str,
    ctx: Context | None = None
) -> dict:
    """
    Apply a reviewed project change set using the approved generated tests.

    Call this tool only after explicit user approval of all proposed
    files and generated tests from an improve_project review_required
    result. Pass changes, generated_tests, project_key, project_root and
    review_id exactly as improve_project returned them. A change set that
    differs from the reviewed one is refused (status review_mismatch).

    All checks are repeated before writing. All files are applied
    together or not at all. Generated tests are not saved to the project.
    This tool may modify source files of the project.

    Args:
        changes: List of {"path", "proposed_code", "original_hash"}.
        generated_tests: List of {"path", "code"}.
        project_key: SonarQube project identifier.
        project_root: Absolute path to the project directory.
        review_id: review_id from the improve_project result.
    """

    logger.info("Approved project changes tool requested.")

    # Reports a missing SONAR_TOKEN with instructions instead of failing later.
    initialize_environment()

    project_key = validate_project_key(project_key)

    root_path = validate_project_root(project_root)

    return apply_changes(
        changes=changes,
        generated_tests=generated_tests,
        project_key=project_key,
        project_root=str(root_path),
        review_id=review_id
    )


@mcp.tool()
@user_errors
def list_backups(project_key: str) -> dict:
    """
    List the backups the engine made for a project before changing files,
    newest first. Each backup has a backup_id, its kind ("project" for a
    whole change set, "file" for a single file), the time it was made,
    the score at that time and the files it contains.
    Does not modify any file.

    Args:
        project_key: SonarQube project identifier used when the files were changed.
    """

    logger.info("List backups tool requested.")

    project_key = validate_project_key(project_key)

    return {"project_key": project_key, "backups": find_backups(project_key)}


@mcp.tool()
@user_errors
@locked("restore")
def restore_backup(
    project_root: str,
    project_key: str,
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
        project_key: SonarQube project identifier.
        backup_id: A backup_id returned by list_backups.
    """

    logger.info("Restore backup tool requested.")

    project_key = validate_project_key(project_key)

    root_path = validate_project_root(project_root)

    return restore_from_backup(str(root_path), project_key, backup_id)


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


if __name__ == "__main__":
    setup_logging(get_config())

    # The server starts even when setup is incomplete, so the tools can
    # report what is missing instead of the server failing silently.
    try:
        initialize_environment()
    except SetupError as error:
        logger.error("Setup incomplete: %s", error)

    logger.info("Starting MCP server.")
    mcp.run(transport="stdio")