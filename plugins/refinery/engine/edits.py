"""
Applies the edits of a fix answer to a source file.

A fix answer lists only what changes, so its length follows the size of
the fix, not the size of the file:

    <edit>
    <search>
    lines copied exactly from the source
    </search>
    <replace>
    the new lines
    </replace>
    </edit>

or NO_CHANGES when nothing can be fixed safely. The engine builds the
complete candidate file from the edits, so every later check (syntax,
API, comments, tests, re-analysis) still sees the whole file.
"""

from file_manager import match_line_endings

NO_CHANGES = "NO_CHANGES"

class EditFormatError(ValueError):
    pass

def parse_edits(answer):
    """
    Returns a list of (search_lines, replace_lines). Text outside the
    blocks is ignored; <edit> and </edit> are optional wrappers.
    Raises EditFormatError for an answer that is neither edits nor
    NO_CHANGES.
    """

    edits = []
    search = replace = None
    section = None

    for line in answer.replace("\r\n", "\n").split("\n"):
        tag = line.strip()

        if section is None:
            opened = next((name for name in ("search", "replace") if tag.startswith(f"<{name}>")), None)

            if opened is None:
                if tag in ("</search>", "</replace>"):
                    raise EditFormatError(f"{tag} without its opening tag")
                if tag == "</edit>" and search is not None:
                    raise EditFormatError("an edit without a replace")
                continue

            if opened == "search":
                if search is not None:
                    raise EditFormatError("a search without a replace")
                search = []
            else:
                if search is None:
                    raise EditFormatError("a replace without a search")
                replace = []

            section = opened

            # Code may follow the opening tag on the same line.
            line = line.lstrip()[len(opened) + 2:]

            if not line.strip():
                continue

        # Claude often closes a block at the end of its last line,
        # e.g. "    )</replace>", instead of on a line of its own.
        closing = f"</{section}>"
        stripped = line.rstrip()

        if stripped.endswith(closing):
            content = stripped[:-len(closing)]

            if content.strip():
                (search if section == "search" else replace).append(content)

            if section == "replace":
                edits.append((search, replace))
                search = replace = None

            section = None
        else:
            (search if section == "search" else replace).append(line)

    if section is not None or search is not None:
        raise EditFormatError("an unclosed edit")

    if not edits and answer.strip() != NO_CHANGES:
        raise EditFormatError("no edits")

    if any(not "".join(search).strip() for search, _ in edits):
        raise EditFormatError("an empty search")

    return edits

def describe(lines):
    # The first non-blank line of a search, for the retry feedback.
    first = next(line.strip() for line in lines if line.strip())
    return first[:80]

def apply_edits(source_code, answer):
    """
    Returns (candidate_code, rejection_reason); exactly one is None.
    Each search must match whole lines of the code exactly once, after
    the edits before it. The candidate keeps the source's line endings.
    """

    try:
        edits = parse_edits(answer)
    except EditFormatError:
        return None, "invalid_edits"

    # A leading and a trailing newline let every search match whole lines.
    text = "\n" + source_code.replace("\r\n", "\n")
    added_newline = not text.endswith("\n")

    if added_newline:
        text += "\n"

    for search, replace in edits:
        needle = "\n" + "".join(line + "\n" for line in search)
        start = text.find(needle)

        if start == -1:
            return None, "edit_not_found: " + describe(search)

        # Searching again from the next character also finds an
        # overlapping second match.
        if text.find(needle, start + 1) != -1:
            return None, "edit_ambiguous: " + describe(search)

        text = text[:start] + "\n" + "".join(line + "\n" for line in replace) + text[start + len(needle):]

    code = text[1:]

    if added_newline and code.endswith("\n"):
        code = code[:-1]

    return match_line_endings(code, source_code), None
