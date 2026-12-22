"""
Code improvement for a project: test preparation, LLM correction
attempts, candidate validation and safe application with rollback.
improve_code runs the same workflow for a single file of the project.
"""

import hashlib
import io
import re
import logging
import tokenize
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from progress import report_progress
import os
import subprocess
from sandbox_image import prepare_sandbox
from config import get_sonar_properties, get_config
from edits import apply_edits
from llm import (
    FIX_SYSTEM_PROMPT,
    SCRIPT_FIX_SYSTEM_PROMPT,
    create_project_fix_prompt,
    call_llm,
    generate_tests,
    find_claude
)
from core.scan import SOURCE
from languages import LANGUAGES, find_language, get_language_by_key, join_names
from project.scanner import scan_files
from languages.javascript.code import (
    find_added_suppressions,
    find_script_api_breaks,
    get_script_comment_block,
    get_script_comments,
    get_script_header_end,
    is_valid_script
)
from languages.javascript.files import KEY as SCRIPTS, is_script
from languages.javascript.imports import build_script_context
from languages.python.api import extract_public_api, find_api_breaks, get_protected_members
from languages.python.modules import KEY as PYTHON, get_importable_name, get_used_members
from languages.python.syntax import validate_code, validate_test_code
from pending_reviews import save_review
from sandbox import (
    run_project_tests_with_output,
    run_project_baseline,
    with_known_failures,
    has_passing_test,
    GENERATED_TESTS_DIR
)
from analysis import NOT_ANALYZED, run_project_analysis, scan_project, without_file_limit
from file_manager import (
    read_source_code,
    resolve_project_path,
    create_manifest,
    find_changed_files,
    create_backup_set,
    restore_backup_set,
    read_backup_manifest,
    prepare_project_files,
    write_prepared_files,
    start_pending_change,
    finish_pending_change,
    SourceChangedError
)

logger = logging.getLogger(__name__)

# A failed or timed-out LLM request counts as a failed attempt
# instead of stopping the whole workflow.
LLM_ERRORS = (
    subprocess.CalledProcessError,
    subprocess.TimeoutExpired
)

def read_project_file(project_root, relative_path):
    return read_source_code(resolve_project_path(project_root, relative_path))

def build_file_context(project_root, relative_path, graph, max_chars):
    """
    Describes a file's place in the project for the LLM prompt:
    - the public API of the project modules it imports
    - the names other files (including tests) use from it
    Full source code of other files is not included, to save tokens.
    """

    if is_script(relative_path):
        return shorten_context(build_script_context(project_root, relative_path, graph), max_chars)

    if relative_path not in graph.files:
        return "No project context is available for this file."

    lines = ["Project modules used by this file:"]

    for imported_path in sorted(graph.imports[relative_path]):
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

    used_names = sorted(graph.used_names[relative_path])
    dependents = sorted(graph.dependents[relative_path])
    tests = sorted(graph.tests_for[relative_path])

    lines.append(
        "Files that use this file: "
        + (", ".join(dependents + tests) or "none")
    )
    lines.append(
        "Names used by other files (keep them and their signatures): "
        + (", ".join(used_names) or "none")
    )

    try:
        members = get_protected_members(
            read_project_file(project_root, relative_path),
            get_used_members(graph, relative_path)
        )
    except SyntaxError:
        members = []

    if members:
        lines.append(
            "Class members other files may use (keep them and their signatures): "
            + "; ".join(members)
        )

    return shorten_context("\n".join(lines), max_chars)

def shorten_context(context, max_chars):
    if len(context) > max_chars:
        context = context[:max_chars] + "\n[context truncated]"

    return context

DEFAULT_MAX_FILE_SIZE_KB = 512

def is_too_large(file_path, config):
    # Very large files do not fit an LLM answer and are slow to review.
    return os.path.getsize(file_path) > config.get("max_file_size_kb", DEFAULT_MAX_FILE_SIZE_KB) * 1024

def issue_keys(issues):
    # Line numbers shift when a file changes, so an issue is known by
    # its rule and message.
    return {(issue["rule"], issue.get("message")) for issue in issues}

# The parts of an issue Claude needs to fix it. The rest of the report's
# details (links, estimated times) is for people.
PROMPT_ISSUE_FIELDS = ("rule", "message", "line", "status", "impacts")

def get_prompt_issues(issues):
    return [{name: issue[name] for name in PROMPT_ISSUE_FIELDS if name in issue} for issue in issues]

def compare_issues(initial_report, final_report):
    """How many of the first report's issues are fixed or remain, and how many are new."""

    def keys(report):
        return {
            issue["key"]
            for file_report in report["files"].values()
            for issue in file_report.get("issues", [])
            if issue.get("key")
        }

    # SonarQube keeps an issue's key from one analysis to the next, also
    # when its line moves.
    before, after = keys(initial_report), keys(final_report)

    return {"fixed": len(before - after), "remaining": len(before & after), "new": len(after - before)}

def was_left_unfixed(path, report, attempted_issues):
    """
    True when an accepted change to the file kept issues that Claude had
    already been asked to fix. Asking again would only push it toward a
    change in behavior, which the prompt tells it to avoid.
    """

    if path not in attempted_issues:
        return False

    remaining = issue_keys(report["files"][path]["issues"])

    return remaining <= issue_keys(attempted_issues[path])

def select_target_files(
    report, graph, config, project_root=None, only=None, attempted_issues=None, followed_up=None,
    unavailable=()
):
    """
    Chooses the failing files to improve in this attempt, lowest score
    first; with only, just those of them. Returns (targets, skipped);
    skipped explains why a failing file is not improved.
    attempted_issues: path -> the issues sent with a change that was
    applied (or answered unchanged) in an earlier attempt of this run.
    followed_up: files that already had their one follow-up try.
    unavailable: files whose tests could not be generated in this run;
    they do not count against max_files_per_run (TX-08).
    """

    attempted_issues = attempted_issues or {}
    followed_up = followed_up or set()

    targets = []
    skipped = {}

    failing_files = sorted(
        (path for path in report["failed_files"] if only is None or path in only),
        key=lambda path: (report["files"][path]["score"], path)
    )

    for path in failing_files:
        if path in graph.parse_errors:
            skipped[path] = "parse_error"
        elif path not in graph.files:
            skipped[path] = "no_module_name"
        elif needs_import_name(path, graph):
            # Known before any Claude call: a generated test could not import it.
            skipped[path] = "no_import_name"
        elif project_root is not None and is_too_large(resolve_project_path(project_root, path), config):
            skipped[path] = "file_too_large"
        elif was_left_unfixed(path, report, attempted_issues) and path in followed_up:
            skipped[path] = "left_unfixed"
        elif is_script(path) and get_test_origin(
            path, graph, config["sandbox"].get("baseline_passed")
        ) == "generated":
            # Tests are generated for Python only so far.
            skipped[path] = "no_tests"
        elif path in unavailable:
            skipped[path] = "test_generation_failed"
        elif len(targets) >= config["max_files_per_run"]:
            skipped[path] = "max_files_per_run"
        else:
            targets.append(path)

    return targets, skipped

def needs_import_name(path, graph):
    """True for a file without tests that no generated test could import."""

    return not is_script(path) and not graph.tests_for[path] and get_importable_name(graph, path) is None

def get_test_origin(path, graph, passed_tests=None):
    """
    "existing": a project test imports the module, and one of those test
    files had a test that ran and passed on the original code.
    "generated": the engine has to generate tests for it. An import
    alone is no evidence: a test file may import the module and test
    nothing, or all its tests may be skipped (TX-05).
    passed_tests: the baseline's passed test ids; None means unknown,
    which never counts as evidence.
    """

    test_files = graph.tests_for[path]

    if test_files and passed_tests and has_passing_test(test_files, passed_tests):
        return "existing"

    return "generated"

def get_generated_test_path(module_name, project_files, taken=()):
    # e.g. "shop.checkout" → "tests_generated/test_shop_checkout.py"
    # taken: paths already chosen in this run; "shop.checkout" and
    # "shop_checkout" would otherwise get the same file.
    # Only letters, digits and "_", so pytest can import the test itself.
    base_name = "test_" + re.sub(r"\W", "_", module_name)
    test_path = f"{GENERATED_TESTS_DIR}/{base_name}.py"

    counter = 1

    while test_path in project_files.all_files or test_path in taken:
        test_path = f"{GENERATED_TESTS_DIR}/{base_name}_{counter}.py"
        counter += 1

    return test_path

def generate_project_tests(project_root, project_files, path, graph, config, test_path):
    """
    Generates tests for one untested project file into test_path. The
    tests must import the module and pass with the original code in the
    sandbox. Returns (test_path, test_code) or None.
    """

    # Also the name the approval step looks for in the tests.
    module_name = get_importable_name(graph, path)

    if module_name is None:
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
            test_code = generate_tests(
                source_code,
                module_name,
                config["llm_timeout"],
                config.get("llm_model"),
                feedback
            )
        except LLM_ERRORS:
            logger.warning("Test generation request failed.")
            continue

        if not validate_test_code(test_code, module_name):
            feedback = (
                "The answer was not usable pytest code: it must be valid Python, "
                f"contain test functions and import the {module_name} module."
            )
            continue

        # Generated tests describe the current behavior, so they must
        # pass with the original code before they can judge a candidate.
        passed, output = run_project_tests_with_output(
            project_root,
            project_files,
            {test_path: test_code},
            config["project_test_timeout"],
            config["sandbox"]
        )

        if passed:
            return test_path, test_code

        logger.warning("Generated tests fail on the original code: %s", path)
        feedback = (
            "The tests failed when run against the original code, so they expect "
            "behavior the code does not have. The end of the pytest output:\n" + output
        )

    return None

# Why a candidate was rejected, in words for the next attempt's prompt.
# How much of an answer whose edits cannot be applied goes into the log.
REJECTED_ANSWER_LOG_CHARS = 500

REJECTION_FEEDBACK = {
    "llm_failed": None,
    "invalid_syntax": "The answer was not valid code: the changed file has a syntax error.",
    "invalid_edits": (
        "The answer was not in the edit format. Answer only with <edit> blocks, "
        "or only NO_CHANGES."
    ),
    # An unchanged file is not retried (see improve_project).
    "unchanged": None,
    "tests_failed": "The project's tests failed with the changed file. Keep the behavior exactly the same.",
    "tests_failed_in_combination": (
        "The project's tests failed when this change was combined with the changes "
        "to other files. Keep the behavior exactly the same."
    ),
    "score_worse": (
        "The change was applied, but it made the quality report worse, so it was "
        "undone. Fix the issues without adding new ones."
    )
}

# The one follow-up try for a file whose applied change left issues:
# a missed issue gets a second chance, and "unchanged" stays allowed.
FOLLOW_UP_FEEDBACK = (
    "Your change was applied, but the issues in the quality report remain. "
    "Fix those that can be fixed without changing the behavior, and leave "
    "the others exactly as they are. "
    "If none of them can, answer only NO_CHANGES."
)

def describe_rejection(reason):
    if reason.startswith("comments_removed: "):
        return (
            "The answer removed comments that no reported issue is about: "
            + reason[len("comments_removed: "):]
            + ". Keep every comment, including license and copyright headers."
        )

    if reason.startswith("suppression_added: "):
        return (
            "The answer hides an issue with a comment instead of fixing it: "
            + reason[len("suppression_added: "):]
            + ". Fix the issue in the code, or leave it."
        )

    if reason.startswith("edit_not_found: "):
        return (
            "A <search> block did not match the source code exactly: "
            + reason[len("edit_not_found: "):]
            + ". Copy whole lines exactly as they are, with their indentation."
        )

    if reason.startswith("edit_ambiguous: "):
        return (
            "A <search> block matched more than one place: "
            + reason[len("edit_ambiguous: "):]
            + ". Add surrounding lines so it matches exactly one place."
        )

    if reason.startswith("api_break: "):
        return (
            "The answer changed names that other project files use: "
            + reason[len("api_break: "):]
            + ". Keep them with exactly the same signature."
        )

    return REJECTION_FEEDBACK.get(reason)

def get_retry_feedback(path, rejected, test_outputs=None):
    """
    The reason this file's last candidate was rejected, or None. A
    candidate whose tests failed alone also gets the end of pytest's output.
    """

    for item in reversed(rejected):
        if item["path"] == path:
            feedback = describe_rejection(item["reason"])
            output = (test_outputs or {}).get(path)

            if item["reason"] == "tests_failed" and output:
                feedback += "\nThe end of the test output:\n" + output

            return feedback

    return None

def create_candidate(project_root, path, report, graph, config, feedback=None):
    """
    Asks the LLM for an improved version of one file. feedback says why
    the previous candidate for this file was rejected.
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
        get_prompt_issues(report["files"][path]["issues"]),
        context,
        feedback
    )

    try:
        answer = call_llm(
            prompt,
            config["llm_timeout"],
            config.get("llm_model"),
            SCRIPT_FIX_SYSTEM_PROMPT if is_script(path) else FIX_SYSTEM_PROMPT
        )
    except LLM_ERRORS:
        return None, "llm_failed"

    # The answer holds only the edits; the whole candidate file is built
    # here, so the checks below see it as before.
    candidate_code, reason = apply_edits(source_code, answer)

    if reason is not None:
        # The start of the answer shows how the format went wrong.
        logger.warning(
            "Edits for %s rejected: %s. Start of the answer:\n%s",
            path,
            reason,
            answer[:REJECTED_ANSWER_LOG_CHARS]
        )
        return None, reason

    candidate_code, reason = check_candidate(source_code, candidate_code, path, graph)

    if reason is None:
        removed = find_removed_comments(source_code, candidate_code, report["files"][path]["issues"], path)

        if removed:
            logger.warning("Candidate for %s removes comments: %s", path, removed)
            return None, "comments_removed: " + "; ".join(removed[:3])

    return candidate_code, reason

# The comment functions below read Python unless path names a JavaScript
# or TypeScript file.
def get_comments(source_code, path=""):
    """(line, text) of every comment in the code."""

    if is_script(path):
        return get_script_comments(source_code, path)

    try:
        return [
            (token.start[0], token.string.strip())
            for token in tokenize.generate_tokens(io.StringIO(source_code).readline)
            if token.type == tokenize.COMMENT
        ]
    except (tokenize.TokenError, SyntaxError):
        return []

# Comments that are never removed without the user's review: a file's
# header (shebang, encoding, license) and any license or copyright note.
LICENSE_WORDS = re.compile(r"copyright|licen[cs]e|spdx-license|\(c\)", re.IGNORECASE)

def get_header_end(source_code, path=""):
    """The line of the first code token: comments above it are the file's header."""

    if is_script(path):
        return get_script_header_end(source_code, path)

    try:
        for token in tokenize.generate_tokens(io.StringIO(source_code).readline):
            if token.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.ENCODING):
                return token.start[0]
    except (tokenize.TokenError, SyntaxError):
        return 1

    return len(source_code.splitlines()) + 1

def get_comment_block(source_code, line, path=""):
    """
    The lines of the run of comment-only lines around line, e.g. one
    block of commented-out code (S125), whose issue names its first line.
    """

    if is_script(path):
        return get_script_comment_block(source_code, line, path)

    lines = source_code.splitlines()

    def is_comment_line(number):
        return 1 <= number <= len(lines) and lines[number - 1].lstrip().startswith("#")

    if not is_comment_line(line):
        return set()

    start = end = line

    while is_comment_line(start - 1):
        start -= 1

    while is_comment_line(end + 1):
        end += 1

    return set(range(start, end + 1))

def is_protected_comment(line, text, header_end):
    return line < header_end or bool(LICENSE_WORDS.search(text))

COMMENTED_CODE_RULES = {"python:S125", "javascript:S125", "typescript:S125"}

def find_removed_comments(source_code, candidate_code, issues, path=""):
    """
    Comments of the original that the candidate drops. Tests and SonarQube
    never see comments, so a dropped license header would otherwise be
    applied unnoticed. A comment next to a reported issue may go (e.g. a
    TODO the issue is about), and so may the comment block that holds
    commented-out code (S125), but never the file's header or a license
    or copyright note (BUG-06).
    """

    header_end = get_header_end(source_code, path)
    issue_lines = [issue["line"] for issue in issues if issue.get("line")]
    commented_code = set()

    for issue in issues:
        if issue.get("rule") in COMMENTED_CODE_RULES and issue.get("line"):
            commented_code |= get_comment_block(source_code, issue["line"], path)

    def may_go(line, text):
        if LICENSE_WORDS.search(text):
            return False

        if line < header_end:
            # A header comment goes only when an issue names it: it is
            # the commented-out code, or the issue is on its own line
            # (e.g. a TODO), never because an issue is next to it.
            return line in commented_code or line in issue_lines

        return line in commented_code or any(abs(line - issue_line) <= 1 for issue_line in issue_lines)

    return removed_comments(source_code, candidate_code, may_go, path)

def find_removed_protected_comments(source_code, candidate_code, path=""):
    """
    The header and license comments the candidate drops. Checked again
    when an approved change set is applied, where the issues that
    allowed other comments to go are no longer known.
    """

    header_end = get_header_end(source_code, path)

    return removed_comments(
        source_code,
        candidate_code,
        lambda line, text: not is_protected_comment(line, text, header_end),
        path
    )

def removed_comments(source_code, candidate_code, may_go, path=""):
    remaining = Counter(text for _, text in get_comments(candidate_code, path))
    removed = []

    for line, text in get_comments(source_code, path):
        if remaining[text] > 0:
            remaining[text] -= 1
        elif not may_go(line, text):
            removed.append(text)

    return removed

def check_candidate(source_code, candidate_code, path, graph):
    """
    Static checks shared by improve_project and apply_approved_changes.
    Returns (candidate_code, rejection_reason); exactly one is None.
    """

    script = is_script(path)

    if not (is_valid_script(candidate_code, path) if script else validate_code(candidate_code)):
        return None, "invalid_syntax"

    if candidate_code.replace("\r\n", "\n") == source_code.replace("\r\n", "\n"):
        return None, "unchanged"

    if script:
        suppressions = find_added_suppressions(source_code, candidate_code, path)

        if suppressions:
            logger.warning("Candidate for %s switches checks off: %s", path, suppressions)
            return None, "suppression_added: " + "; ".join(suppressions[:3])

        api_breaks = find_script_api_breaks(source_code, candidate_code, path)
    else:
        api_breaks = find_api_breaks(
            source_code,
            candidate_code,
            graph.used_names[path],
            get_used_members(graph, path)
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
    generated_tests=None,
    test_outputs=None
):
    """
    Runs the full test suite (plus generated tests) with all candidates
    together. If it fails, each candidate is tested alone, failing ones
    are dropped and the remaining ones are tested together again.
    Returns the candidates that pass together (may be empty).
    test_outputs: filled with path -> the end of pytest's output for
    each candidate that failed alone, for the retry prompt.
    """

    generated_tests = generated_tests or {}
    test_outputs = {} if test_outputs is None else test_outputs

    def run_tests(overrides):
        return run_project_tests_with_output(
            project_root,
            project_files,
            {**generated_tests, **overrides},
            config["project_test_timeout"],
            config["sandbox"]
        )

    together = run_tests(candidates)

    if together[0]:
        return candidates

    # A single candidate has just been tested alone.
    if len(candidates) == 1:
        results = {path: together for path in candidates}
    else:
        logger.warning("Candidates failed together. Testing each candidate alone.")
        results = {path: run_tests({path: code}) for path, code in sorted(candidates.items())}

    passing = {}

    for path, (ok, output) in sorted(results.items()):
        if ok:
            passing[path] = candidates[path]
        else:
            rejected.append({"path": path, "reason": "tests_failed"})
            test_outputs[path] = output

    # A single passing candidate has just been tested alone.
    if len(passing) < 2:
        return passing

    if run_tests(passing)[0]:
        return passing

    for path in passing:
        rejected.append({"path": path, "reason": "tests_failed_in_combination"})

    return {}

def count_severity(report, severity):
    return sum(
        file_report.get("severity_counts", {}).get(severity, 0)
        for file_report in report["files"].values()
    )

def find_regression(old_report, new_report):
    """
    Why the analysis after a change is worse than before, or None. A
    lower total penalty alone is not enough (BUG-04): file scores stop
    at 0, so the total can fall while the project score falls, a file
    that passed fails, or a BLOCKER replaces several smaller issues.
    """

    lost_files = sorted(set(old_report["files"]) - set(new_report["files"]))

    # Without a report of its own, a file that SonarQube cannot read any
    # more would look like one without issues.
    if lost_files:
        return f"SonarQube could no longer analyze: {lost_files}."

    if new_report["total_penalty"] > old_report["total_penalty"]:
        return (
            f"Project penalty increased from {old_report['total_penalty']} "
            f"to {new_report['total_penalty']}."
        )

    scores = (old_report["project_score"], new_report["project_score"])

    if None not in scores and scores[1] < scores[0]:
        return (
            f"Project score fell from {old_report['project_score']} "
            f"to {new_report['project_score']}."
        )

    newly_failed = sorted(set(new_report["failed_files"]) - set(old_report["failed_files"]))

    if newly_failed:
        return f"Files that passed now fail: {newly_failed}."

    if count_severity(new_report, "BLOCKER") > count_severity(old_report, "BLOCKER"):
        return "The change added a BLOCKER issue."

    return None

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

    expected = {path: manifest[path] for path in candidates}

    backup_path = create_backup_set(
        project_root,
        sorted(candidates),
        report["project_score"]
    )

    # The backup must hold the version the candidates were made from: a
    # file saved between the check above and the copy is not overwritten
    # (TX-02).
    backed_up = read_backup_manifest(backup_path)["files"]

    if any(backed_up.get(path) != expected[path] for path in candidates):
        logger.warning("Source files changed while they were backed up.")
        return "source_changed", report, None

    try:
        prepared = prepare_project_files(project_root, candidates, expected)
    except SourceChangedError as error:
        logger.warning("%s", error)
        return "source_changed", report, None

    targets = {path: hashlib.sha256(data).hexdigest() for path, data in prepared.items()}

    # Until the change is kept or undone, the next run can undo it, even
    # if this process is killed (TX-10).
    start_pending_change(project_root, backup_path, targets)

    def undo():
        # Only files that still hold what the engine wrote are restored;
        # an edit saved meanwhile is kept (TX-02).
        result = restore_backup_set(backup_path, project_root, expected_current=targets)

        if result["kept"]:
            logger.warning(
                "Files edited while the engine worked were kept as they are: %s",
                result["kept"]
            )

        finish_pending_change(project_root)

    try:
        write_prepared_files(project_root, prepared, expected)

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

    except SourceChangedError as error:
        logger.warning("%s Undoing the files already written.", error)
        undo()
        return "source_changed", report, backup_path

    except BaseException:
        # BaseException: an interrupted run (KeyboardInterrupt) is undone
        # too, not only an analysis error (TX-10).
        logger.error("Failed to apply or analyze project changes. Rolling back.")
        undo()
        raise

    regression = find_regression(report, new_report)

    if regression is not None:
        logger.warning("%s Rolling back.", regression)

        undo()

        restored_report = run_project_analysis(
            project_root,
            project_key,
            properties,
            config,
            *scan_project(project_root, config)
        )

        return "rolled_back", restored_report, backup_path

    finish_pending_change(project_root)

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
                "initial_ratings": initial_file.get("sonar_ratings"),
                "final_ratings": final_file.get("sonar_ratings"),
                "final_status": final_file.get("status"),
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
        "initial_ratings": initial_report.get("sonar_ratings") if initial_report else None,
        "final_ratings": report.get("sonar_ratings") if report else None,
        "issue_changes": compare_issues(initial_report, report) if initial_report and report else None,
        "passed": report["passed"] if report else False,
        "threshold": config["threshold"],
        "attempts": details.get("attempt", 0),
        "max_attempts": config["max_attempts"],
        "rollbacks": details.get("rollbacks", 0),
        "files": files,
        "rejected_candidates": details.get("rejected", []),
        "report_path": report["report_path"] if report else None,
        "readable_report_path": report.get("readable_report_path") if report else None,
        "backup_paths": details.get("backup_paths", [])
    }

def create_review_payload(project_root, project_key, candidates, manifest, generated_tests):
    """
    The change set for the user to review. It is saved under its
    review_id, which is all apply_approved_changes needs.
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

    payload["review_id"] = save_review("project", project_root, payload)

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
        details["test_origins"][path] = get_test_origin(
            path, graph, config["sandbox"].get("baseline_passed")
        )

    # Test generation is tried once per file and run; a failure
    # is remembered as None so it is not repeated in every attempt.
    new_paths = [
        path for path in targets
        if details["test_origins"][path] == "generated" and path not in generated_tests
    ]

    if new_paths:
        report_progress(f"Generating tests for {len(new_paths)} file(s) without tests: {', '.join(new_paths)}")

        # Chosen one by one before the parallel calls, so no two files
        # of this run share a test file.
        taken = {test[0] for test in generated_tests.values() if test is not None}
        test_paths = {}

        for path in new_paths:
            test_paths[path] = get_generated_test_path(graph.names[path], project_files, taken)
            taken.add(test_paths[path])

        results = run_parallel(
            lambda path: generate_project_tests(project_root, project_files, path, graph, config, test_paths[path]),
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

def choose_attempt_targets(
    project_root, project_files, report, graph, config, details,
    generated_tests, only, attempted_issues, followed_up
):
    """
    The targets of the next attempt. When tests cannot be generated for
    a chosen file, the next failing files take its place (TX-08), until
    the attempt is full or more than max_files_per_run files failed test
    generation, which bounds the extra Claude calls.
    """

    generation_failures = 0

    while True:
        unavailable = {path for path, test in generated_tests.items() if test is None}

        targets, details["skipped"] = select_target_files(
            report, graph, config, project_root, only, attempted_issues, followed_up, unavailable
        )

        ready = prepare_attempt_targets(
            project_root, project_files, graph, targets, config, details, generated_tests
        )

        failed_now = len(targets) - len(ready)
        generation_failures += failed_now

        if failed_now == 0 or generation_failures > config["max_files_per_run"]:
            return ready

def choose_target(scan, only, language):
    """
    Returns (target, other_files): the key of the language the run
    changes, and how many source files of other languages it leaves alone.
    """

    if only is not None:
        targets = {find_language(path).key for path in only}

        if len(targets) > 1:
            raise ValueError("Improve files of different languages in separate runs.")

        [target] = targets
        other_files = 0
    else:
        counts = {item.key: len(scan.paths(SOURCE, item.names)) for item in LANGUAGES}
        # Python first, as before there were others; then what there is.
        candidates = [PYTHON, *(item.key for item in LANGUAGES if item.can_improve)]
        target = language or next((key for key in candidates if counts[key]), PYTHON)
        other_files = sum(count for key, count in counts.items() if key != target)

    if not get_language_by_key(target).can_improve:
        names = join_names(get_language_by_key(target).names.values(), "and")
        raise ValueError(f"{names} files can be analyzed, but not improved yet.")

    return target, other_files

def check_scripts_analyzed(report, only):
    """
    Stops the run when SonarQube did not analyze the files it is about:
    without their issues there is nothing to fix or to compare with.
    """

    if report["coverage_problem"]:
        raise ValueError(report["coverage_problem"])

    missing = [path for path in only or () if path not in report["files"]]

    if missing:
        raise ValueError(f"{', '.join(missing)} cannot be improved. {NOT_ANALYZED}")

def get_review_reason(config, details, candidates):
    """Why the candidates need the user's approval, or None when they do not."""

    if any(is_script(path) for path in candidates):
        return "javascript_typescript"

    if any(details["test_origins"][path] == "generated" for path in candidates):
        return "generated_tests"

    # The project's tests only check what they cover, so a user can
    # choose to review every change, not just those on generated tests.
    return "review_all_changes" if config.get("review_all_changes") else None

def improve_project(project_root, project_key, only=None, language=None):
    """
    Improves every failing source file of a project, or with only (a
    list of relative paths, as improve_code passes one) just those files.
    The changes of one attempt are applied together or not at all.
    Files covered by existing tests are applied automatically; when an
    accepted change relies on generated tests, nothing is applied and
    the whole change set is returned for user review.
    JavaScript and TypeScript changes are always returned for review.
    language: the key of a language; None chooses by the files.
    """

    logger.info("Starting project improvement workflow.")

    properties = get_sonar_properties()
    # Setup problems are reported before any test or scan runs.
    find_claude()
    report_progress("Preparing the test sandbox.")
    config = get_config(project_root)
    scan = scan_files(project_root, config.get("exclude", []))
    target, other_files = choose_target(scan, only, language)
    config = prepare_sandbox(project_root, {**config, "target": target})

    if only is not None:
        # The file limit keeps whole-project runs affordable; a run on
        # named files only changes those, so it works in any repository.
        config = without_file_limit(config)

    project_files, graph = scan_project(project_root, config, scan)

    if only is not None:
        not_source = [path for path in only if path not in project_files.source_files]

        if not_source:
            raise ValueError(
                "Not a source file of the project (a test file, excluded by the exclude setting, "
                f"or part of a folder with its own package.json): {', '.join(not_source)}"
            )

    def is_done(report):
        if only is None:
            return report["passed"]

        return all(report["files"][path]["passed"] for path in only)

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
        result["other_language_files"] = other_files
        return result

    config = with_known_failures(
        config, baseline["known_failures"], baseline["passed_tests"], baseline.get("type_errors")
    )

    # Files Python cannot read are never targets (see select_target_files)
    # and are left out, so one of them does not stop the run (BUG-09).
    start_manifest = create_manifest(
        project_root,
        [path for path in project_files.source_files if path not in graph.unreadable_files]
    )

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

    if target == SCRIPTS:
        check_scripts_analyzed(initial_report, only)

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

        result = create_project_result(status, config, initial_report, report, details)
        result["passed"] = is_done(report)
        result["other_language_files"] = other_files

        if target == SCRIPTS:
            # None: the project has no TypeScript, or its compiler failed.
            known_errors = config["sandbox"].get("known_type_errors")
            result["known_type_errors"] = None if known_errors is None else len(known_errors)

        return result

    rejected_before = 0
    # path -> issues sent with a change that was applied in this run
    attempted_issues = {}
    # Files that had their one follow-up try for issues left unfixed.
    followed_up = set()
    # path -> the end of pytest's output when its candidate failed alone
    test_outputs = {}

    while not is_done(report) and details["attempt"] < config["max_attempts"]:
        targets = choose_attempt_targets(
            project_root, project_files, report, graph, config, details,
            generated_tests, only, attempted_issues, followed_up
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
        last_rejected = {item["path"] for item in details["rejected"][rejected_before:]}
        rejected_before = len(details["rejected"])

        report_progress(
            f"Attempt {details['attempt']}/{config['max_attempts']}: "
            f"asking Claude to fix {len(targets)} file(s)."
        )

        # A file rejected in the previous attempt is told why; a file
        # whose applied change left issues gets its one follow-up try.
        feedback = {}

        for path in targets:
            if was_left_unfixed(path, report, attempted_issues):
                feedback[path] = FOLLOW_UP_FEEDBACK
            elif path in last_rejected:
                feedback[path] = get_retry_feedback(path, details["rejected"], test_outputs)
            else:
                feedback[path] = None

        proposals = run_parallel(
            lambda path: create_candidate(project_root, path, report, graph, config, feedback[path]),
            targets,
            config.get("max_parallel_llm_calls", 1)
        )

        for path, (candidate_code, reason) in zip(targets, proposals):
            if reason is not None:
                details["rejected"].append({"path": path, "reason": reason})
            else:
                candidates[path] = candidate_code

            # The follow-up counts as used only when Claude answered.
            if feedback[path] == FOLLOW_UP_FEEDBACK and reason != "llm_failed":
                followed_up.add(path)

            # Claude kept the file as it is: its issues cannot be fixed
            # without changing behavior, so the file is not asked again.
            if reason == "unchanged":
                attempted_issues[path] = report["files"][path]["issues"]
                followed_up.add(path)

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
                generated_test_overrides,
                test_outputs
            )

        if not candidates:
            logger.warning("No candidate passed validation in this attempt.")
            continue

        review_reason = get_review_reason(config, details, candidates)

        if review_reason is not None:
            logger.info("User review required: %s", review_reason)

            result = finish("review_required")
            result["review_reason"] = review_reason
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

        issues_sent = {path: report["files"][path]["issues"] for path in candidates}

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
            # The next attempt tells Claude why its change was undone.
            details["rejected"] += [{"path": path, "reason": "score_worse"} for path in sorted(candidates)]
        else:
            attempted_issues.update(issues_sent)

        project_files, graph = scan_project(project_root, config)

    if is_done(report):
        status = "already_passed" if details["attempt"] == 0 else "completed"
    else:
        status = "max_attempts_reached"

    return finish(status)
