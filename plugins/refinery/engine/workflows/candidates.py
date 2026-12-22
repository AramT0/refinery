"""
Asks Claude for a fix of one file, and tests the proposed fixes.
"""

import logging
from core.services import AssistantError
from services.edits import apply_edits
from services.excerpt import make_excerpt, restore_excerpt
from services.file_manager import match_line_endings, read_project_file
from services.prompts import create_project_fix_prompt, get_editor_prompt
from languages import find_language, join_names
from project.test_runs import run_project_tests_with_output
from workflows.fix_checks import check_candidate, find_removed_comments

logger = logging.getLogger(__name__)

def build_file_context(project_root, relative_path, graph, max_chars):
    """Describes a file's place in the project for the LLM prompt (see FixChecker.describe_context)."""

    if relative_path not in graph.files:
        return "No project context is available for this file."

    context = find_language(relative_path).fix_checker.describe_context(project_root, relative_path, graph)

    return shorten_context(context, max_chars)

def shorten_context(context, max_chars):
    if len(context) > max_chars:
        context = context[:max_chars] + "\n[context truncated]"

    return context

# How much of an answer whose edits cannot be applied goes into the log.
REJECTED_ANSWER_LOG_CHARS = 500

def create_candidate(project_root, path, report, graph, config, assistant, feedback=None):
    """
    Asks the LLM for an improved version of one file. feedback says why
    the previous candidate for this file was rejected.
    Returns (candidate_code, rejection_reason); exactly one is None.
    """

    source_code = read_project_file(project_root, path)

    language = find_language(path)
    context = build_file_context(
        project_root,
        path,
        graph,
        config["max_context_chars"]
    )

    issues = report["files"][path]["issues"]
    # A retry gets the whole file: the hidden code may be what was missing.
    excerpt = None if feedback else make_excerpt(source_code, [issue.get("line") for issue in issues])

    prompt = create_project_fix_prompt(
        path,
        source_code,
        issues,
        context,
        feedback,
        language.fix_checker.empty_values,
        language.fix_checker.prompt_rules,
        excerpt
    )

    try:
        answer = assistant.ask(
            prompt,
            get_editor_prompt(join_names(language.names.values(), "and"))
        )
    # A failed or timed-out request counts as a failed attempt instead
    # of stopping the whole workflow.
    except AssistantError:
        return None, "llm_failed"

    # The answer holds only the edits; the whole candidate file is built
    # here, so the checks below see it as before.
    candidate_code, reason = apply_edits(excerpt.text if excerpt else source_code, answer)

    if excerpt and reason is None:
        candidate_code = restore_excerpt(excerpt, candidate_code)

        if candidate_code is None:
            reason = "hidden_code_changed"
        else:
            candidate_code = match_line_endings(candidate_code, source_code)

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

def select_passing_candidates(
    project_root,
    project_files,
    candidates,
    config,
    containers,
    rejected,
    generated_tests=None,
    test_outputs=None
):
    """
    Runs the full test suite (plus generated tests) with all candidates
    together. If it fails, each candidate is tested alone, failing ones
    are dropped and the remaining ones are tested together again.
    Returns the candidates that pass together (may be empty).
    test_outputs: filled with path -> the end of the test output for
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
            config["sandbox"],
            containers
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
