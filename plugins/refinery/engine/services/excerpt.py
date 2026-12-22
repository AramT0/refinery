"""
The parts of a large file that Claude needs for its issues.

Most of a request is the file itself. For a large file, Claude gets the
lines that are not indented (imports, names, the first line of each function
or class) and the whole blocks its issues are in. The rest is replaced by
gaps such as "[... lines 40-160 are left out ...]". Its edits are applied to
exactly this text, so a line is only ambiguous when Claude saw it twice, and
then every gap gets its lines back.

Only the indentation decides, so this works for every language.
"""

import re
from dataclasses import dataclass

# Below these, the whole file costs little more.
MIN_SAVED_CHARS = 2000
MIN_SAVED_SHARE = 0.3
# A longer block, such as a large class, is shown only around the issue.
MAX_BLOCK_LINES = 120
LINES_AROUND = 50
MIN_GAP_LINES = 4

GAP = re.compile(r"^\[\.\.\. lines \d+-\d+ are left out \.\.\.\]$", re.MULTILINE)

@dataclass(frozen=True)
class Excerpt:
    text: str
    # Gap line → the lines it stands for
    hidden: dict[str, str]
    # Line of an issue → the first line of its block. Between gaps, Claude
    # cannot count lines, and the same line can be in several functions.
    blocks: dict[int, str]

def find_shown_lines(lines, issue_lines):
    """Returns (shown, blocks): the indexes of the lines to show, and see Excerpt.blocks."""

    outline = [index for index, line in enumerate(lines) if line and not line[0].isspace()]
    # A closing bracket or a comment does not start a block.
    starts = [index for index in outline if lines[index][0] not in ")]}#/*"]
    shown = set(outline)
    blocks = {}

    for number in issue_lines:
        index = number - 1
        first = max((start for start in starts if start <= index), default=0)
        blocks[number] = lines[first]
        last = min((line for line in outline if line > index), default=len(lines) - 1)

        if last - first > MAX_BLOCK_LINES:
            first, last = max(first, index - LINES_AROUND), min(last, index + LINES_AROUND)

        shown.update(range(first, last + 1))

    return shown, blocks

def make_excerpt(source_code, issue_lines):
    """An Excerpt, or None when Claude should see the whole file. issue_lines: None stands for the whole file."""

    if not issue_lines or None in issue_lines or GAP.search(source_code.replace("\r\n", "\n")):
        return None

    lines = source_code.replace("\r\n", "\n").split("\n")
    shown, blocks = find_shown_lines(lines, issue_lines)
    text = []
    hidden = {}
    start = 0

    while start < len(lines):
        end = start

        while end < len(lines) and end not in shown:
            end += 1

        if end - start >= MIN_GAP_LINES:
            gap = f"[... lines {start + 1}-{end} are left out ...]"
            hidden[gap] = "\n".join(lines[start:end])
            text.append(gap)
        else:
            text.extend(lines[start:end])

        text.extend(lines[end:end + 1])
        start = end + 1

    excerpt = Excerpt("\n".join(text), hidden, blocks)
    saved = len("\n".join(lines)) - len(excerpt.text)

    return excerpt if saved >= max(MIN_SAVED_CHARS, MIN_SAVED_SHARE * len(source_code)) else None

def restore_excerpt(excerpt, changed_text):
    """The whole file after edits to the excerpt, or None when an edit touched a gap."""

    if GAP.findall(changed_text) != list(excerpt.hidden):
        return None

    return GAP.sub(lambda gap: excerpt.hidden[gap.group()], changed_text)
