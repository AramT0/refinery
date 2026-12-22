"""Claude sees only the parts of a large file that its issues are about."""

import pytest
from services.edits import apply_edits
from services.excerpt import make_excerpt, restore_excerpt
from workflows.candidates import create_candidate
from stand_ins import fake_claude
from test_language_bugs import scan

def function(number):
    body = "".join(f"    value = compute({number}, {line})\n" for line in range(20))
    return f"def part_{number}(a):\n{body}    unused = 1\n    return a\n\n"

LARGE = "import os\n\n" + "".join(function(number) for number in range(12))
# "unused = 1" of part_5
LINE = LARGE[:LARGE.index("def part_5")].count("\n") + 22
ISSUE = {"rule": "python:S1481", "message": "Remove the unused variable.", "line": LINE}

def edit(search, replace):
    return f"<edit>\n<search>\n{search}\n</search>\n<replace>\n{replace}\n</replace>\n</edit>"

def test_block_of_the_issue_and_the_outline_are_shown():
    excerpt = make_excerpt(LARGE, [LINE])

    assert "    value = compute(5, 0)\n" in excerpt.text and "    value = compute(5, 19)\n" in excerpt.text
    assert "compute(4," not in excerpt.text and "compute(6," not in excerpt.text
    assert all(f"def part_{number}(a):" in excerpt.text for number in range(12))
    assert excerpt.text.startswith("import os\n")
    assert len(excerpt.text) < len(LARGE) / 2
    assert restore_excerpt(excerpt, excerpt.text) == LARGE

def test_edit_applies_to_what_claude_saw():
    # "unused = 1" is in every function, but Claude saw it only once.
    excerpt = make_excerpt(LARGE, [LINE])
    changed, reason = apply_edits(excerpt.text, edit("    unused = 1\n    return a", "    return a"))

    assert reason is None
    start = LARGE.index("def part_5")
    assert restore_excerpt(excerpt, changed) == LARGE[:start] + LARGE[start:].replace("    unused = 1\n", "", 1)

def test_changed_gap_is_refused():
    excerpt = make_excerpt(LARGE, [LINE])
    gap = next(line for line in excerpt.text.split("\n") if "left out" in line)

    assert restore_excerpt(excerpt, excerpt.text.replace(gap + "\n", "")) is None
    assert restore_excerpt(excerpt, excerpt.text + gap + "\n") is None

@pytest.mark.parametrize("code, lines", [
    (function(1), [22]),
    # An issue about the whole file, or none with a line.
    (LARGE, [LINE, None]),
    (LARGE, []),
    # The issues are everywhere.
    (LARGE, [2 + 24 * number + 22 for number in range(12)]),
    # Nothing is indented, so nothing can be left out.
    ("x = 1\n" * 900, [5]),
    # The file itself holds a line that looks like a gap.
    (LARGE + "[... lines 5-9 are left out ...]\n", [LINE]),
])
def test_whole_file_when_parts_do_not_help(code, lines):
    assert make_excerpt(code, lines) is None

def test_long_block_is_shown_around_the_issue():
    code = "class Cart {\n" + "".join(f"  line{number}();\n" for number in range(600)) + "}\n"
    excerpt = make_excerpt(code, [300])

    assert "line298();" in excerpt.text and "line260();" in excerpt.text
    assert "line100();" not in excerpt.text and "line500();" not in excerpt.text
    assert "class Cart {" in excerpt.text
    assert restore_excerpt(excerpt, excerpt.text) == code

def ask(tmp_path, answer, feedback=None, code=LARGE):
    _, graph = scan(tmp_path, {"shop.py": code})
    (tmp_path / "shop.py").write_bytes(code.encode("utf-8"))
    claude = fake_claude(answer)
    report = {"files": {"shop.py": {"issues": [ISSUE]}}}
    result = create_candidate(tmp_path, "shop.py", report, graph, {"max_context_chars": 8000}, claude, feedback)

    return result, claude.ask.call_args.args[0]

@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_candidate_is_the_whole_file(tmp_path, newline):
    code = LARGE.replace("\n", newline)
    (candidate, reason), prompt = ask(tmp_path, edit("    unused = 1\n    return a", "    return a"), code=code)

    assert reason is None
    assert candidate.count(f"    unused = 1{newline}") == 11
    assert len(candidate) == len(code) - len(f"    unused = 1{newline}")
    assert "compute(2, 3)" not in prompt
    assert "Only parts of the file are shown" in prompt
    # "unused = 1" is in every function: the line number alone would not say which.
    assert f'- line {LINE}, in "def part_5(a):", python:S1481: Remove the unused variable.' in prompt

def test_retry_gets_the_whole_file(tmp_path):
    _, prompt = ask(tmp_path, "NO_CHANGES", feedback="The tests failed.")

    assert "compute(2, 3)" in prompt
    assert "Only parts of the file are shown" not in prompt
    assert f"- line {LINE}, python:S1481" in prompt

def test_no_changes_to_an_excerpt_is_an_unchanged_file(tmp_path):
    assert ask(tmp_path, "NO_CHANGES")[0] == (None, "unchanged")
