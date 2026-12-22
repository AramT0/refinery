"""
Runs a JavaScript or TypeScript project's Jest or Vitest suite in the
sandbox, and TypeScript's type check after it.
"""

import logging
import uuid
from pathlib import Path
from core.config import SetupError
from languages.base import TestRunner
from languages.javascript.node_project import (
    REPORT_DIR,
    create_node_dockerfile,
    create_run_script,
    find_new_type_errors,
    parse_node_output,
    read_node_project
)
from core.progress import report_progress
from services.sandbox import (
    COLLECTION_ERROR,
    PASSED,
    SOME_FAILED,
    TestRun,
    copy_project,
    get_container_options,
    get_dependency_image_tag,
    judge_run,
    make_readable,
    new_report_tag,
    reject_lost_tests,
    sandbox_directory
)

logger = logging.getLogger(__name__)

NODE_IMAGE = "refinery-node-sandbox"

# Hidden files that decide how Jest and Vitest read the code. Others, such
# as .env, are never copied.
HIDDEN_CONFIG_FILES = {".babelrc", ".babelrc.js", ".babelrc.json", ".babelrc.cjs", ".swcrc", ".browserslistrc"}

NODE_SCRIPT_DIR = "/refinery"
NODE_SCRIPT_NAME = "run-tests.sh"

def prepare_node_sandbox(project_root, config, containers):
    if not config.get("install_project_dependencies", True):
        raise SetupError(
            "Improving JavaScript and TypeScript needs the project's packages in the test sandbox, but the "
            "install_project_dependencies setting is off."
        )

    project = read_node_project(project_root)
    node_config = {**config["sandbox"], **config["sandbox"]["node"]}
    dockerfile = create_node_dockerfile(node_config["image"], project.install_options)

    containers.check_available()

    tag = get_dependency_image_tag(NODE_IMAGE, [dockerfile, *project.package_files.values()])

    if not containers.image_exists(tag):
        logger.info("Installing the project's npm packages into the sandbox.")
        report_progress("Installing the project's npm packages into the test sandbox (first run only).")

        containers.build_image(tag, dockerfile, project.package_files, node_config.get("build_timeout", 900))

    return {
        **config,
        "sandbox": {
            **node_config,
            "image": tag,
            "test_command": project.test_command,
            "type_configs": project.type_configs
        }
    }

def build_node_command(container_name, mount_dir, script_dir, sandbox_config):
    # /app is a copy in the container's memory: Vitest and Jest write next
    # to the files they read. The project's own copy stays read-only.
    return [
        *get_container_options(container_name, sandbox_config),
        "--tmpfs", f"/app:rw,noexec,nosuid,size={sandbox_config['tmpfs_size']},uid=10001,gid=10001",
        "--tmpfs", f"{REPORT_DIR}:rw,noexec,nosuid,size={sandbox_config['tmpfs_size']},uid=10001,gid=10001,mode=0700",
        "--mount", f"type=bind,source={mount_dir},target=/src,readonly",
        "--mount", f"type=bind,source={script_dir},target={NODE_SCRIPT_DIR},readonly",
        "--env", "HOME=/tmp",
        "--env", "CI=1",
        "--env", "NO_COLOR=1",
        sandbox_config["image"],
        "sh", f"{NODE_SCRIPT_DIR}/{NODE_SCRIPT_NAME}"
    ]

def run_from_node_output(_, output, tag):
    result = parse_node_output(output, tag)
    outcomes = result.outcomes or {}
    failed = {test for test, outcome in outcomes.items() if outcome == "failed"}
    passed = frozenset(test for test, outcome in outcomes.items() if outcome == "passed")

    if result.collect_errors or result.outcomes is None or (result.exit_code != 0 and not failed):
        # A file that does not load, no report, or an error outside of any
        # test: like pytest's collection errors, never a known failure.
        exit_code = COLLECTION_ERROR
    else:
        exit_code = SOME_FAILED if failed else PASSED

    return TestRun(
        exit_code,
        result.output,
        frozenset(failed | result.collect_errors),
        len(passed),
        report_complete=result.outcomes is not None,
        collect_errors=result.collect_errors,
        passed_tests=passed,
        type_errors=result.type_errors
    )

def run_node_tests(
    project_root, project_files, overrides, test_timeout, sandbox_config, known_failures, containers
):
    """
    Runs the project's Jest or Vitest suite and, for TypeScript, the
    compiler's type check. A change may add no failing test, lose no
    passing one and add no type error.
    """

    if not project_files.test_files:
        logger.info("The project has no tests to run.")
        return True, None

    container_name = f"node-project-test-{uuid.uuid4().hex}"
    tag = new_report_tag()

    with sandbox_directory() as temp_dir:
        copy_project(project_root, project_files, overrides, temp_dir, HIDDEN_CONFIG_FILES)

        script_dir = Path(temp_dir).parent / "refinery-script"
        script_dir.mkdir()
        (script_dir / NODE_SCRIPT_NAME).write_text(
            create_run_script(sandbox_config["test_command"], sandbox_config["type_configs"], tag),
            encoding="utf-8",
            newline="\n"
        )
        make_readable(script_dir)

        run = containers.run(
            build_node_command(container_name, temp_dir, script_dir, sandbox_config),
            container_name,
            test_timeout,
            sandbox_config,
            tag,
            run_from_node_output
        )

    run.ok = judge_run(run, no_tests_ok=True, known_failures=known_failures)
    reject_lost_tests(run, sandbox_config)

    if run.ok:
        new_errors = find_new_type_errors(sandbox_config.get("known_type_errors"), run.type_errors)

        if new_errors:
            logger.warning("%s new type error(s): %s", len(new_errors), new_errors[:20])
            run.ok = False
            run.output = "New TypeScript errors:\n" + "\n".join(new_errors[:20])

    return run.ok, run

class NodeRunner(TestRunner):
    def prepare(self, project_root, config, containers):
        return prepare_node_sandbox(project_root, config, containers)

    def run(
        self, project_root, project_files, overrides, test_timeout, sandbox_config, known_failures, containers
    ):
        ok, run = run_node_tests(
            project_root, project_files, overrides, test_timeout, sandbox_config, known_failures, containers
        )

        return ok, run, None
