"""
Whether a proposed fix may be used at all, before any test runs.
"""

import logging
import re
from collections import Counter
from languages import find_language

logger = logging.getLogger(__name__)

# Comments that are never removed without the user's review: a file's
# header (shebang, encoding, license) and any license or copyright note.
LICENSE_WORDS = re.compile(r"copyright|licen[cs]e|spdx-license|\(c\)", re.IGNORECASE)

def is_protected_comment(line, text, header_end):
    return line < header_end or bool(LICENSE_WORDS.search(text))

# "Sections of code should not be commented out". The number is the same
# in every language, e.g. "java:S125".
COMMENTED_CODE_RULE = "S125"

def find_removed_comments(source_code, candidate_code, issues, path):
    """
    Comments of the original that the candidate drops. Tests and SonarQube
    never see comments, so a dropped license header would otherwise be
    applied unnoticed. A comment next to a reported issue may go (e.g. a
    TODO the issue is about), and so may the comment block that holds
    commented-out code (S125), but never the file's header or a license
    or copyright note (BUG-06).
    """

    checker = find_language(path).fix_checker
    header_end = checker.get_header_end(source_code, path)
    issue_lines = [issue["line"] for issue in issues if issue.get("line")]
    commented_code = set()

    for issue in issues:
        if issue.get("rule", "").rpartition(":")[2] == COMMENTED_CODE_RULE and issue.get("line"):
            commented_code |= checker.get_comment_block(source_code, issue["line"], path)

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

def find_removed_protected_comments(source_code, candidate_code, path):
    """
    The header and license comments the candidate drops. Checked again
    when an approved change set is applied, where the issues that
    allowed other comments to go are no longer known.
    """

    header_end = find_language(path).fix_checker.get_header_end(source_code, path)

    return removed_comments(
        source_code,
        candidate_code,
        lambda line, text: not is_protected_comment(line, text, header_end),
        path
    )

def removed_comments(source_code, candidate_code, may_go, path):
    checker = find_language(path).fix_checker
    remaining = Counter(text for _, text in checker.get_comments(candidate_code, path))
    removed = []

    for line, text in checker.get_comments(source_code, path):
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

    checker = find_language(path).fix_checker

    if not checker.is_valid_code(candidate_code, path):
        return None, "invalid_syntax"

    if candidate_code.replace("\r\n", "\n") == source_code.replace("\r\n", "\n"):
        return None, "unchanged"

    problem = checker.find_problem(source_code, candidate_code, path, graph)

    if problem is not None:
        logger.warning("Candidate for %s rejected: %s", path, problem)
        return None, problem

    return candidate_code, None
