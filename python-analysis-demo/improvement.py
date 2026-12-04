"""
Code improvement for a single file (v1.0) and for a whole project (v2.0):
test preparation, LLM correction attempts, candidate validation and safe
application with rollback.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from progress import report_progress
import os
import subprocess
import tempfile
from pathlib import Path
from sandbox_image import prepare_sandbox
from config import get_sonar_properties, get_config
from llm import (
    create_fix_prompt,
    create_project_fix_prompt,
    call_llm,
    generate_tests,
    find_claude
)
from validation import validate_code, validate_test_code
from review_token import create_file_review_id, create_project_review_id
from sandbox import (
    run_sandbox_tests,
    run_project_tests,
    run_project_baseline,
    with_known_failures,
    GENERATED_TESTS_DIR
)
from analysis import run_analysis, run_project_analysis, scan_project
from dependency_graph import extract_public_api, find_api_breaks
from file_manager import (
    read_source_code,
    write_source_code,
    calculate_code_hash,
    create_backup_file,
    restore_backup,
    match_line_endings,
    resolve_project_path,
    create_manifest,
    find_changed_files,
    create_backup_set,
    restore_backup_set,
    write_project_files
)

logger = logging.getLogger(__name__)

# A failed or timed-out LLM request counts as a failed attempt
# instead of stopping the whole workflow.
LLM_ERRORS = (
    subprocess.CalledProcessError,
    subprocess.TimeoutExpired
)

# ---------------------------------------------------------------------
# Validation and application steps
# ---------------------------------------------------------------------

def run_baseline_tests(source_code, source_file_path, test_file_path, config, project_root=None):
    return run_sandbox_tests(
        source_code,
        source_file_path,
        test_file_path,
        config["test_timeout"],
        config["sandbox"],
        project_root
    )

def validate_candidate(proposed_code, source_file_path, test_file_path, config, project_root=None):
    if not validate_code(proposed_code):
        return "invalid_code"

    candidate_passed = run_sandbox_tests(
        proposed_code,
        source_file_path,
        test_file_path,
        config["test_timeout"],
        config["sandbox"],
        project_root
    )

    if not candidate_passed:
        return "candidate_failed"

    return "validated"

def apply_and_analyze(
    proposed_code,
    original_code_hash,
    report,
    source_file_path,
    project_key,
    project_root,
    properties,
    config
):

    current_code = read_source_code(source_file_path)

    if calculate_code_hash(current_code) != original_code_hash:
        logger.warning("Source code has changed.")

        return "source_changed", report

    backup_path = create_backup_file(
        source_file_path,
        project_root,
        report["score"],
        project_key
    )

    try:
        write_source_code(
            source_file_path,
            match_line_endings(proposed_code, current_code)
        )

        new_report = run_analysis(
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

    except Exception:
        logger.error(
            "Failed to apply or analyze changes. Rolling back."
        )

        restore_backup(backup_path, source_file_path)
        raise

    # The penalty is compared because the score stops at 0, where a
    # worse file would still look equal.
    if new_report["total_penalty"] > report["total_penalty"]:
        logger.warning(
            "Quality penalty increased from %s to %s. Rolling back.",
            report["total_penalty"],
            new_report["total_penalty"]
        )

        restore_backup(backup_path, source_file_path)

        restored_report = run_analysis(
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

        return "rolled_back", restored_report

    logger.info("Changes applied successfully.")

    return "completed", new_report

# ---------------------------------------------------------------------
# Improvement workflow
# ---------------------------------------------------------------------

def prepare_test_file(
    source_code,
    source_file_path,
    test_file_path,
    config,
    temp_dir
):
    if test_file_path is not None:
        if not os.path.isfile(test_file_path):
            raise FileNotFoundError(
                f"Test file not found: {test_file_path}"
            )

        logger.info("Using existing test file.")
        return test_file_path

    max_attempts = config["test_generation_max_attempts"]

    for attempt in range(1, max_attempts + 1):
        logger.info(
            "Test generation attempt %s/%s.",
            attempt,
            max_attempts
        )

        try:
            test_code = generate_tests(
                source_code,
                source_file_path,
                config["llm_timeout"]
            )
        except LLM_ERRORS:
            logger.warning("Test generation request failed.")
            continue

        logger.debug("Generated test code: %r", test_code)

        module_name = Path(source_file_path).stem

        if not validate_test_code(test_code, module_name):
            continue

        test_file_path = os.path.join(
            temp_dir,
            "test_generated.py"
        )

        write_source_code(test_file_path, test_code)

        logger.info("Generated test file prepared successfully.")
        return test_file_path

    logger.warning("Test generation attempts exhausted.")
    return None

def create_workflow_result(
    status,
    initial_score,
    report,
    attempt,
    max_attempts,
    test_origin,
    rollbacks=0
):
    return {
        "status": status,
        "initial_score": initial_score,
        "final_score": report["score"] if report is not None else None,
        "passed": report["passed"] if report is not None else False,
        "attempts": attempt,
        "max_attempts": max_attempts,
        "test_origin": test_origin,
        "rollbacks": rollbacks,
        "report": report
    }

def run_improvement(
    source_file_path,
    project_key,
    project_root,
    properties,
    config,
    test_file_path,
    test_origin
):
    max_attempts = config["max_attempts"]
    attempt = 0
    rollbacks = 0

    source_code = read_source_code(source_file_path)

    baseline_passed = run_baseline_tests(
        source_code,
        source_file_path,
        test_file_path,
        config,
        project_root
    )

    if not baseline_passed:
        logger.warning(
            "Workflow stopped because baseline tests failed."
        )

        return create_workflow_result(
            "baseline_failed",
            None,
            None,
            attempt,
            max_attempts,
            test_origin
        )

    report = run_analysis(
        source_file_path,
        project_key,
        project_root,
        properties,
        config
    )

    initial_score = report["score"]

    while not report["passed"] and attempt < max_attempts:
        attempt += 1

        logger.info(
            "Starting correction attempt %s/%s.",
            attempt,
            max_attempts
        )

        source_code = read_source_code(source_file_path)
        original_code_hash = calculate_code_hash(source_code)

        prompt = create_fix_prompt(source_code, report)

        try:
            corrected_code = call_llm(
                prompt,
                config["llm_timeout"]
            )
        except LLM_ERRORS:
            logger.warning("Correction request failed.")
            continue

        validation_status = validate_candidate(
            corrected_code,
            source_file_path,
            test_file_path,
            config,
            project_root
        )

        if validation_status != "validated":
            continue

        if test_origin == "generated":
            logger.info(
                "Generated tests passed. User review required."
            )

            result = create_workflow_result(
                "review_required",
                initial_score,
                report,
                attempt,
                max_attempts,
                test_origin
            )

            result["proposed_code"] = corrected_code
            result["generated_tests"] = read_source_code(
                test_file_path
            )
            result["original_code_hash"] = original_code_hash

            result["source_file_path"] = source_file_path
            result["project_key"] = project_key
            result["project_root"] = project_root

            # Binds the approval to exactly this proposal.
            result["review_id"] = create_file_review_id(
                result["proposed_code"],
                result["generated_tests"],
                original_code_hash,
                source_file_path,
                project_key,
                project_root
            )

            return result

        application_status, report = apply_and_analyze(
            corrected_code,
            original_code_hash,
            report,
            source_file_path,
            project_key,
            project_root,
            properties,
            config
        )

        if application_status == "source_changed":
            return create_workflow_result(
                "source_changed",
                initial_score,
                None,
                attempt,
                max_attempts,
                test_origin,
                rollbacks
            )

        if application_status == "rolled_back":
            rollbacks += 1

    if report["passed"]:
        if attempt == 0:
            status = "already_passed"
        else:
            status = "completed"
    else:
        status = "max_attempts_reached"

    logger.info(
        "Workflow finished. Final score: %s/100 | Passed: %s | Attempts: %s/%s",
        report["score"],
        report["passed"],
        attempt,
        max_attempts
    )

    return create_workflow_result(
        status,
        initial_score,
        report,
        attempt,
        max_attempts,
        test_origin,
        rollbacks
    )

def improve_file(
    source_file_path: str,
    project_key: str,
    project_root: str,
    test_file_path: str | None = None
):
    logger.info("Starting code improvement workflow.")

    properties = get_sonar_properties()
    # Setup problems are reported before any test or scan runs.
    find_claude()
    config = prepare_sandbox(project_root, get_config(project_root))

    if is_too_large(source_file_path, config):
        raise ValueError(
            f"File is larger than max_file_size_kb ({config.get('max_file_size_kb', DEFAULT_MAX_FILE_SIZE_KB)} KB): "
            f"{source_file_path}. Raise the limit in the user settings to improve it."
        )

    source_code = read_source_code(source_file_path)

    test_origin = (
        "generated"
        if test_file_path is None
        else "existing"
    )

    with tempfile.TemporaryDirectory() as temp_dir:

        test_file_path = prepare_test_file(
            source_code,
            source_file_path,
            test_file_path,
            config,
            temp_dir
        )

        if test_file_path is None:
            return create_workflow_result(
                "test_generation_failed",
                None,
                None,
                0,
                config["max_attempts"],
                "generated"
            )

        return run_improvement(
            source_file_path,
            project_key,
            project_root,
            properties,
            config,
            test_file_path,
            test_origin
        )



# ---------------------------------------------------------------------
# Project improvement (v2.0)
# ---------------------------------------------------------------------


def read_project_file(project_root, relative_path):
    return read_source_code(resolve_project_path(project_root, relative_path))

def build_file_context(project_root, relative_path, graph, max_chars):
    """
    Describes a file's place in the project for the LLM prompt:
    - the public API of the project modules it imports
    - the names other files (including tests) use from it
    Full source code of other files is not included, to save tokens.
    """

    module_name = graph.module_for_path(relative_path)

    if module_name is None:
        return "No project context is available for this file."

    lines = ["Project modules used by this file:"]

    for imported_module in sorted(graph.imports[module_name]):
        imported_path = graph.modules[imported_module]

        try:
            public_api = extract_public_api(
                read_project_file(project_root, imported_path)
            )
        except SyntaxError:
            public_api = {}

        signatures = "; ".join(
            name if signature in ("variable", "import") else signature
            for name, signature in sorted(public_api.items())
        )

        lines.append(f"- {imported_path}: {signatures or 'no public names'}")

    if len(lines) == 1:
        lines.append("- none")

    used_names = sorted(graph.used_names[module_name])
    dependents = sorted(
        graph.modules[dependent] for dependent in graph.dependents[module_name]
    )
    tests = sorted(graph.tests_for[module_name])

    lines.append(
        "Files that use this file: "
        + (", ".join(dependents + tests) or "none")
    )
    lines.append(
        "Names used by other files (keep them and their signatures): "
        + (", ".join(used_names) or "none")
    )

    context = "\n".join(lines)

    if len(context) > max_chars:
        context = context[:max_chars] + "\n[context truncated]"

    return context

DEFAULT_MAX_FILE_SIZE_KB = 512

def is_too_large(file_path, config):
    # Very large files do not fit an LLM answer and are slow to review.
    return os.path.getsize(file_path) > config.get("max_file_size_kb", DEFAULT_MAX_FILE_SIZE_KB) * 1024

def select_target_files(report, graph, config, project_root=None):
    """
    Chooses the failing files to improve in this attempt, lowest score
    first. Returns (targets, skipped); skipped explains why a failing
    file is not improved.
    """

    targets = []
    skipped = {}

    failing_files = sorted(
        report["failed_files"],
        key=lambda path: (report["files"][path]["score"], path)
    )

    for path in failing_files:
        if path in graph.parse_errors:
            skipped[path] = "parse_error"
        elif graph.module_for_path(path) is None:
            skipped[path] = "no_module_name"
        elif project_root is not None and is_too_large(resolve_project_path(project_root, path), config):
            skipped[path] = "file_too_large"
        elif len(targets) >= config["max_files_per_run"]:
            skipped[path] = "max_files_per_run"
        else:
            targets.append(path)

    return targets, skipped

def get_test_origin(path, graph):
    # "existing": a project test imports the module directly.
    # "generated": the engine has to generate tests for it.
    module_name = graph.module_for_path(path)

    if graph.tests_for[module_name]:
        return "existing"

    return "generated"

def get_generated_test_path(module_name, project_files):
    # e.g. "shop.checkout" → "tests_generated/test_shop_checkout.py"
    base_name = "test_" + module_name.replace(".", "_")
    test_path = f"{GENERATED_TESTS_DIR}/{base_name}.py"

    counter = 1

    while test_path in project_files.all_files:
        test_path = f"{GENERATED_TESTS_DIR}/{base_name}_{counter}.py"
        counter += 1

    return test_path

def generate_project_tests(project_root, project_files, path, graph, config):
    """
    Generates tests for one untested project file. The tests must import
    the module and pass with the original code in the sandbox.
    Returns (test_path, test_code) or None.
    """

    module_name = graph.module_for_path(path)
    source_code = read_project_file(project_root, path)
    test_path = get_generated_test_path(module_name, project_files)

    for attempt in range(1, config["test_generation_max_attempts"] + 1):
        logger.info(
            "Test generation for %s, attempt %s/%s.",
            path,
            attempt,
            config["test_generation_max_attempts"]
        )

        try:
            test_code = generate_tests(
                source_code,
                path,
                config["llm_timeout"],
                module_name
            )
        except LLM_ERRORS:
            logger.warning("Test generation request failed.")
            continue

        if not validate_test_code(test_code, module_name):
            continue

        # Generated tests describe the current behavior, so they must
        # pass with the original code before they can judge a candidate.
        if run_project_tests(
            project_root,
            project_files,
            {test_path: test_code},
            config["project_test_timeout"],
            config["sandbox"]
        ):
            return test_path, test_code

        logger.warning("Generated tests fail on the original code: %s", path)

    return None

def create_candidate(project_root, path, report, graph, config):
    """
    Asks the LLM for an improved version of one file.
    Returns (candidate_code, rejection_reason); exactly one is None.
    """

    source_code = read_project_file(project_root, path)

    context = build_file_context(
        project_root,
        path,
        graph,
        config["max_context_chars"]
    )

    prompt = create_project_fix_prompt(
        path,
        source_code,
        report["files"][path]["issues"],
        context
    )

    try:
        candidate_code = call_llm(prompt, config["llm_timeout"])
    except LLM_ERRORS:
        return None, "llm_failed"

    return check_candidate(source_code, candidate_code, path, graph)

def check_candidate(source_code, candidate_code, path, graph):
    """
    Static checks shared by improve_project and apply_approved_changes.
    Returns (candidate_code, rejection_reason); exactly one is None.
    """

    if not validate_code(candidate_code):
        return None, "invalid_syntax"

    if candidate_code.replace("\r\n", "\n") == source_code.replace("\r\n", "\n"):
        return None, "unchanged"

    module_name = graph.module_for_path(path)

    api_breaks = find_api_breaks(
        source_code,
        candidate_code,
        graph.used_names[module_name]
    )

    if api_breaks:
        logger.warning("Candidate for %s breaks the API: %s", path, api_breaks)
        return None, "api_break: " + "; ".join(api_breaks)

    return candidate_code, None

def select_passing_candidates(
    project_root,
    project_files,
    candidates,
    config,
    rejected,
    generated_tests=None
):
    """
    Runs the full test suite (plus generated tests) with all candidates
    together. If it fails, each candidate is tested alone, failing ones
    are dropped and the remaining ones are tested together again.
    Returns the candidates that pass together (may be empty).
    """

    generated_tests = generated_tests or {}

    def tests_pass(overrides):
        return run_project_tests(
            project_root,
            project_files,
            {**generated_tests, **overrides},
            config["project_test_timeout"],
            config["sandbox"]
        )

    if tests_pass(candidates):
        return candidates

    logger.warning("Candidates failed together. Testing each candidate alone.")

    passing = {}

    for path, candidate_code in sorted(candidates.items()):
        if tests_pass({path: candidate_code}):
            passing[path] = candidate_code
        else:
            rejected.append({"path": path, "reason": "tests_failed"})

    # A single passing candidate has just been tested alone.
    if len(passing) < 2:
        return passing

    if tests_pass(passing):
        return passing

    for path in passing:
        rejected.append({"path": path, "reason": "tests_failed_in_combination"})

    return {}

def apply_project_changes(
    project_root,
    project_key,
    candidates,
    manifest,
    report,
    properties,
    config
):
    """
    Applies all candidates together or none of them.
    Returns (status, report, backup_path).
    status: completed, rolled_back or source_changed.
    """

    report_progress(f"Applying {len(candidates)} change(s) and analyzing the project again.")

    changed_files = find_changed_files(
        project_root,
        {path: manifest[path] for path in candidates}
    )

    if changed_files:
        logger.warning("Source files changed during improvement: %s", changed_files)
        return "source_changed", report, None

    backup_path = create_backup_set(
        project_root,
        project_key,
        sorted(candidates),
        report["project_score"]
    )

    try:
        write_project_files(project_root, candidates)

        # Imports may have changed (e.g. an unused import was removed),
        # so the project is scanned again before the analysis.
        project_files, graph = scan_project(project_root, config)

        new_report = run_project_analysis(
            project_root,
            project_key,
            properties,
            config,
            project_files,
            graph
        )

    except Exception:
        logger.error("Failed to apply or analyze project changes. Rolling back.")
        restore_backup_set(backup_path, project_root)
        raise

    if new_report["total_penalty"] > report["total_penalty"]:
        logger.warning(
            "Project penalty increased from %s to %s. Rolling back.",
            report["total_penalty"],
            new_report["total_penalty"]
        )

        restore_backup_set(backup_path, project_root)

        restored_report = run_project_analysis(
            project_root,
            project_key,
            properties,
            config
        )

        return "rolled_back", restored_report, backup_path

    logger.info("Project changes applied: %s", sorted(candidates))

    return "completed", new_report, backup_path

def create_project_result(status, config, initial_report=None, report=None, details=None):
    """
    details: attempt, rollbacks, rejected, skipped, test_origins,
    backup_paths and changed_files collected by improve_project.
    """

    details = details or {}
    skipped = details.get("skipped", {})
    changed_files = details.get("changed_files", [])
    test_origins = details.get("test_origins", {})

    files = []

    if initial_report is not None and report is not None:
        for path, initial_file in sorted(initial_report["files"].items()):
            final_file = report["files"].get(path, {})

            files.append({
                "path": path,
                "initial_score": initial_file["score"],
                "final_score": final_file.get("score"),
                "passed": final_file.get("passed"),
                "changed": path in changed_files,
                "test_origin": test_origins.get(path),
                "skipped_reason": skipped.get(path)
            })

    return {
        "status": status,
        # Tests that already failed before any change; changes were
        # only accepted if they did not add new failures.
        "known_test_failures": config["sandbox"].get("known_failures", []),
        "initial_project_score": initial_report["project_score"] if initial_report else None,
        "final_project_score": report["project_score"] if report else None,
        "passed": report["passed"] if report else False,
        "threshold": config["threshold"],
        "attempts": details.get("attempt", 0),
        "max_attempts": config["max_attempts"],
        "rollbacks": details.get("rollbacks", 0),
        "files": files,
        "rejected_candidates": details.get("rejected", []),
        "report_path": report["report_path"] if report else None,
        "backup_paths": details.get("backup_paths", [])
    }

def create_review_payload(project_root, project_key, candidates, manifest, generated_tests):
    """
    Everything apply_approved_changes needs, passed back unchanged
    by Claude after the user approves.
    """

    payload = {
        "changes": [
            {
                "path": path,
                "proposed_code": candidates[path],
                "original_hash": manifest[path]
            }
            for path in sorted(candidates)
        ],
        "generated_tests": [
            {"path": test_path, "code": test_code}
            for test_path, test_code in sorted(generated_tests.items())
        ],
        "project_key": project_key,
        "project_root": str(project_root)
    }

    # Binds the approval to exactly this change set.
    payload["review_id"] = create_project_review_id(
        payload["changes"],
        payload["generated_tests"],
        project_key,
        project_root
    )

    return payload

def run_parallel(function, items, max_workers):
    """
    Calls function for every item, up to max_workers at a time, and
    returns the results in the order of items. LLM calls spend most of
    their time waiting, so a few at once make a project run much faster.
    The first exception raised by a call is raised again here.
    """

    items = list(items)

    if max_workers <= 1 or len(items) <= 1:
        return [function(item) for item in items]

    with ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as executor:
        return list(executor.map(function, items))

def prepare_attempt_targets(project_root, project_files, graph, targets, config, details, generated_tests):
    """
    Generates tests for untested targets once per run. Targets whose
    tests cannot be generated are skipped.
    Returns the targets that can be improved.
    """

    ready_targets = []

    for path in targets:
        details["test_origins"][path] = get_test_origin(path, graph)

    # Test generation is tried once per file and run; a failure
    # is remembered as None so it is not repeated in every attempt.
    new_paths = [
        path for path in targets
        if details["test_origins"][path] == "generated" and path not in generated_tests
    ]

    if new_paths:
        report_progress(f"Generating tests for {len(new_paths)} file(s) without tests: {', '.join(new_paths)}")

        results = run_parallel(
            lambda path: generate_project_tests(project_root, project_files, path, graph, config),
            new_paths,
            config.get("max_parallel_llm_calls", 1)
        )

        generated_tests.update(zip(new_paths, results))

    for path in targets:
        origin = details["test_origins"][path]

        if origin == "generated" and generated_tests[path] is None:
            details["skipped"][path] = "test_generation_failed"
            continue

        ready_targets.append(path)

    return ready_targets

def improve_project(project_root, project_key):
    """
    Improves every failing source file of a project.
    The changes of one attempt are applied together or not at all.
    Files covered by existing tests are applied automatically; when an
    accepted change relies on generated tests, nothing is applied and
    the whole change set is returned for user review.
    """

    logger.info("Starting project improvement workflow.")

    properties = get_sonar_properties()
    # Setup problems are reported before any test or scan runs.
    find_claude()
    report_progress("Preparing the test sandbox.")
    config = prepare_sandbox(project_root, get_config(project_root))

    project_files, graph = scan_project(project_root, config)

    report_progress("Running the project's tests on the current code.")
    baseline = run_project_baseline(
        project_root,
        project_files,
        {},
        config["project_test_timeout"],
        config["sandbox"],
        config.get("allow_known_test_failures", True)
    )

    if not baseline["ok"]:
        logger.warning("Workflow stopped because baseline tests failed.")
        result = create_project_result("baseline_failed", config)
        result["failed_tests"] = baseline["failed_tests"]
        result["test_output"] = baseline["output"]
        return result

    config = with_known_failures(config, baseline["known_failures"])

    start_manifest = create_manifest(project_root, project_files.source_files)

    report_progress("Analyzing the project with SonarQube.")
    initial_report = run_project_analysis(
        project_root,
        project_key,
        properties,
        config,
        project_files,
        graph
    )

    report = initial_report

    # source path → (test path, test code), or None when generation failed
    generated_tests = {}

    details = {
        "attempt": 0,
        "rollbacks": 0,
        "rejected": [],
        "skipped": {},
        "test_origins": {},
        "backup_paths": []
    }

    def finish(status):
        details["changed_files"] = find_changed_files(project_root, start_manifest)

        logger.info(
            "Project workflow finished. Status: %s | Score: %s -> %s | Attempts: %s/%s",
            status,
            initial_report["project_score"],
            report["project_score"],
            details["attempt"],
            config["max_attempts"]
        )

        return create_project_result(status, config, initial_report, report, details)

    while not report["passed"] and details["attempt"] < config["max_attempts"]:
        targets, details["skipped"] = select_target_files(report, graph, config, project_root)

        targets = prepare_attempt_targets(
            project_root,
            project_files,
            graph,
            targets,
            config,
            details,
            generated_tests
        )

        if not targets:
            logger.warning("No failing file can be improved.")
            return finish("no_eligible_files")

        details["attempt"] += 1

        logger.info(
            "Starting project correction attempt %s/%s. Files: %s",
            details["attempt"],
            config["max_attempts"],
            targets
        )

        manifest = create_manifest(project_root, targets)
        candidates = {}

        report_progress(
            f"Attempt {details['attempt']}/{config['max_attempts']}: "
            f"asking Claude to fix {len(targets)} file(s)."
        )

        proposals = run_parallel(
            lambda path: create_candidate(project_root, path, report, graph, config),
            targets,
            config.get("max_parallel_llm_calls", 1)
        )

        for path, (candidate_code, reason) in zip(targets, proposals):
            if reason is not None:
                details["rejected"].append({"path": path, "reason": reason})
            else:
                candidates[path] = candidate_code

        generated_test_overrides = dict(
            test for test in generated_tests.values() if test is not None
        )

        if candidates:
            report_progress(f"Testing {len(candidates)} proposed change(s) in the sandbox.")
            candidates = select_passing_candidates(
                project_root,
                project_files,
                candidates,
                config,
                details["rejected"],
                generated_test_overrides
            )

        if not candidates:
            logger.warning("No candidate passed validation in this attempt.")
            continue

        if any(details["test_origins"][path] == "generated" for path in candidates):
            logger.info("Generated tests passed. User review required.")

            result = finish("review_required")
            result.update(
                create_review_payload(
                    project_root,
                    project_key,
                    candidates,
                    manifest,
                    generated_test_overrides
                )
            )
            return result

        status, report, backup_path = apply_project_changes(
            project_root,
            project_key,
            candidates,
            manifest,
            report,
            properties,
            config
        )

        if backup_path is not None:
            details["backup_paths"].append(backup_path)

        if status == "source_changed":
            return finish("source_changed")

        if status == "rolled_back":
            details["rollbacks"] += 1

        project_files, graph = scan_project(project_root, config)

    if report["passed"]:
        status = "already_passed" if details["attempt"] == 0 else "completed"
    else:
        status = "max_attempts_reached"

    return finish(status)
