"""
What Claude is told about a fix that was rejected or left issues.
"""



# Why a candidate was rejected, in words for the next attempt's prompt.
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
    candidate whose tests failed alone also gets the end of the test output.
    """

    for item in reversed(rejected):
        if item["path"] == path:
            feedback = describe_rejection(item["reason"])
            output = (test_outputs or {}).get(path)

            if item["reason"] == "tests_failed" and output:
                feedback += "\nThe end of the test output:\n" + output

            return feedback

    return None
