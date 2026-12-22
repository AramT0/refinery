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

import re
from services.file_manager import match_line_endings

NO_CHANGES = "NO_CHANGES"

# A line outside the blocks that starts like a tag, e.g. "<serch>" or
# "</replce>": a misspelled block, never prose to skip (BUG-07).
TAG_LINE = re.compile(r"^</?[A-Za-z_][\w-]*>")

class EditFormatError(ValueError):
    pass

def parse_edits(answer):
    """
    Returns a list of (search_lines, replace_lines). Text outside the
    blocks is ignored; <edit> and </edit> are optional wrappers.
    Raises EditFormatError for an answer that is neither edits nor
    NO_CHANGES, and for an answer of which only a part could be used:
    a misspelled or unknown tag, an <edit> without exactly one
    search/replace pair, or NO_CHANGES next to edits (BUG-07). A part of
    a fix is never applied as if it were the whole fix.
    """

    edits = []
    search = replace = None
    section = None
    # len(edits) when the current <edit> wrapper opened, else None.
    open_edit = None
    no_changes_line = False

    for line in answer.replace("\r\n", "\n").split("\n"):
        tag = line.strip()

        if section is None:
            opened = next((name for name in ("search", "replace") if tag.startswith(f"<{name}>")), None)

            if opened is None:
                if tag in ("</search>", "</replace>"):
                    raise EditFormatError(f"{tag} without its opening tag")

                if tag == "<edit>":
                    if open_edit is not None or search is not None:
                        raise EditFormatError("an <edit> inside another edit")
                    open_edit = len(edits)
                elif tag == "</edit>":
                    if search is not None:
                        raise EditFormatError("an edit without a replace")
                    if open_edit is not None and len(edits) != open_edit + 1:
                        raise EditFormatError("an <edit> without exactly one search and replace")
                    open_edit = None
                elif tag == NO_CHANGES:
                    no_changes_line = True
                elif TAG_LINE.match(tag):
                    raise EditFormatError(f"an unknown tag: {tag[:40]}")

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

    if section is not None or search is not None or open_edit is not None:
        raise EditFormatError("an unclosed edit")

    if not edits and answer.strip() != NO_CHANGES:
        raise EditFormatError("no edits")

    if edits and no_changes_line:
        raise EditFormatError("NO_CHANGES next to edits")

    if any(not "".join(search).strip() for search, _ in edits):
        raise EditFormatError("an empty search")

    return edits

def describe(lines):
    # The first non-blank line of a search, for the retry feedback.
    first = next(line.strip() for line in lines if line.strip())
    return first[:80]

def find_once(text, lines):
    """(start, number of places) of the whole lines in text; the second is at most 2."""

    needle = "\n" + "".join(line + "\n" for line in lines)
    start = text.find(needle)

    if start == -1:
        return start, 0

    # Searching again from the next character also finds an
    # overlapping second match.
    return start, 1 if text.find(needle, start + 1) == -1 else 2

def complete_shortened_line(text, search, replace):
    """
    Claude sometimes copies only the start of the last or first line around
    a change. Such a line is the same in search and replace, so the edit does
    not change it. When the lines then match exactly one place, the full line
    from there is put into both. Returns (search, replace), or None.
    """

    for edge in (-1, 0):
        if len(search) < 2 or not replace or search[edge] != replace[edge] or not search[edge].strip():
            continue

        lines = [re.escape(line) for line in search]
        lines[edge] = f"(?P<full>{lines[edge]}[^\n]*)"
        pattern = re.compile("\n" + "\n".join(lines) + "\n")
        match = pattern.search(text)

        if match is None or pattern.search(text, match.start() + 1):
            continue

        search, replace = list(search), list(replace)
        search[edge] = replace[edge] = match["full"]

        return search, replace

    return None

def apply_edits(source_code, answer):
    """
    Returns (candidate_code, rejection_reason); exactly one is None.
    Each search must match whole lines of the code exactly once, after
    the edits before it; complete_shortened_line has the one exception.
    The candidate keeps the source's line endings.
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
        start, places = find_once(text, search)

        if places == 0:
            completed = complete_shortened_line(text, search, replace)

            if completed is None:
                return None, "edit_not_found: " + describe(search)

            search, replace = completed
            start, places = find_once(text, search)

        if places > 1:
            return None, "edit_ambiguous: " + describe(search)

        end = start + 1 + sum(len(line) + 1 for line in search)
        text = text[:start] + "\n" + "".join(line + "\n" for line in replace) + text[end:]

    code = text[1:]

    if added_newline and code.endswith("\n"):
        code = code[:-1]

    return match_line_endings(code, source_code), None
