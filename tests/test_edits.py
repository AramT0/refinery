import pytest
from services.edits import apply_edits

SOURCE = (
    "def total(prices):\n"
    "    count = len(prices)\n"
    "    return sum(prices)\n"
    "\n"
    "def average(prices):\n"
    "    return sum(prices) / len(prices)\n"
)

def edit(search, replace):
    return f"<edit>\n<search>\n{search}</search>\n<replace>\n{replace}</replace>\n</edit>\n"

def test_one_edit_applied():
    answer = edit("    count = len(prices)\n", "")

    code, reason = apply_edits(SOURCE, answer)

    assert reason is None
    assert code == SOURCE.replace("    count = len(prices)\n", "")

def test_edits_applied_in_order():
    answer = (
        edit("def total(prices):\n", "def total(values):\n")
        + edit("def total(values):\n    count = len(prices)\n", "def total(values):\n")
    )

    code, reason = apply_edits(SOURCE, answer)

    assert reason is None
    assert code.startswith("def total(values):\n    return sum(prices)\n")

def test_tags_on_code_lines():
    # Seen from Sonnet: the closing tag at the end of the last code line.
    answer = (
        "<edit>\n<search>\n    count = len(prices)\n    return sum(prices)</search>\n"
        "<replace>\n    return sum(prices)</replace>\n</edit>\n"
    )

    code, reason = apply_edits(SOURCE, answer)

    assert reason is None
    assert code == SOURCE.replace("    count = len(prices)\n", "")

def test_opening_tag_followed_by_code():
    answer = "<search>    count = len(prices)\n</search>\n<replace>\n</replace>\n"

    code, reason = apply_edits(SOURCE, answer)

    assert reason is None
    assert "count" not in code

def test_indented_closing_tag_adds_no_line():
    answer = "<search>\n    count = len(prices)\n    </search>\n<replace>\n    </replace>\n"

    assert apply_edits(SOURCE, answer) == (SOURCE.replace("    count = len(prices)\n", ""), None)

def test_no_changes_returns_source():
    assert apply_edits(SOURCE, "NO_CHANGES\n") == (SOURCE, None)

def test_text_around_blocks_ignored():
    answer = "Here are the edits.\n" + edit("    count = len(prices)\n", "") + "Done.\n"

    code, reason = apply_edits(SOURCE, answer)

    assert reason is None
    assert "count" not in code

@pytest.mark.parametrize("answer", [
    # A whole file instead of edits.
    SOURCE,
    "",
    # Unclosed or out of order.
    "<edit>\n<search>\n    count = len(prices)\n",
    "<replace>\nx = 1\n</replace>\n",
    "<search>\n    count = len(prices)\n</search>\n</edit>\n",
    # An empty search would match everywhere.
    edit("\n", "x = 1\n"),
])
def test_invalid_answers(answer):
    assert apply_edits(SOURCE, answer) == (None, "invalid_edits")

def test_search_not_found():
    code, reason = apply_edits(SOURCE, edit("  count = len(prices)\n", ""))

    assert code is None
    assert reason == "edit_not_found: count = len(prices)"

def test_search_matching_twice_is_ambiguous():
    code, reason = apply_edits(SOURCE, edit("    return sum(prices)\n", "    return 0\n"))

    # "    return sum(prices) / len(prices)" is not a whole-line match,
    # so this search matches once.
    assert reason is None

    twice = SOURCE + "\ndef again(prices):\n    return sum(prices)\n"
    code, reason = apply_edits(twice, edit("    return sum(prices)\n", "    return 0\n"))

    assert code is None
    assert reason == "edit_ambiguous: return sum(prices)"

def test_overlapping_matches_are_ambiguous():
    source = "x = 1\nx = 1\nx = 1\n"

    assert apply_edits(source, edit("x = 1\nx = 1\n", "x = 2\n"))[1] == "edit_ambiguous: x = 1"

def test_search_matches_whole_lines_only():
    code, reason = apply_edits(SOURCE, edit("count = len(prices)\n", ""))

    assert code is None
    assert reason.startswith("edit_not_found")

def test_crlf_source_keeps_crlf():
    source = SOURCE.replace("\n", "\r\n")

    code, reason = apply_edits(source, edit("    count = len(prices)\n", ""))

    assert reason is None
    assert code == SOURCE.replace("    count = len(prices)\n", "").replace("\n", "\r\n")

def test_crlf_answer_on_lf_source():
    answer = edit("    count = len(prices)\n", "").replace("\n", "\r\n")

    code, reason = apply_edits(SOURCE, answer)

    assert reason is None
    assert "\r" not in code

def test_last_line_without_newline():
    source = "x = 1\ny = 2"

    code, reason = apply_edits(source, edit("y = 2\n", "y = 3\n"))

    assert (code, reason) == ("x = 1\ny = 3", None)

def test_first_line_can_be_edited():
    code, reason = apply_edits(SOURCE, edit("def total(prices):\n", "def total(values):\n"))

    assert reason is None
    assert code.startswith("def total(values):\n")


# BUG-07: an answer of which only a part could be used is rejected whole.
X_AND_Y = "x = 1\ny = 1\n"

@pytest.mark.parametrize("answer", [
    # The second edit's tags are misspelled.
    edit("x = 1\n", "x = 2\n") + "<edit>\n<serch>\ny = 1\n</serch>\n<replce>\ny = 2\n</replce>\n</edit>\n",
    # Misspelled without a wrapper.
    edit("x = 1\n", "x = 2\n") + "<serch>\ny = 1\n</serch>\n",
    # NO_CHANGES next to an edit.
    "NO_CHANGES\n" + edit("x = 1\n", "x = 2\n"),
    edit("x = 1\n", "x = 2\n") + "NO_CHANGES\n",
    # A wrapper without a pair, or with two.
    edit("x = 1\n", "x = 2\n") + "<edit>\n</edit>\n",
    "<edit>\n<search>\nx = 1\n</search>\n<replace>\nx = 2\n</replace>\n"
    "<search>\ny = 1\n</search>\n<replace>\ny = 2\n</replace>\n</edit>\n",
    # A wrapper that never closes.
    "<edit>\n<search>\nx = 1\n</search>\n<replace>\nx = 2\n</replace>\n",
])
def test_partly_usable_answers_are_rejected(answer):
    assert apply_edits(X_AND_Y, answer) == (None, "invalid_edits")

def test_tag_like_lines_inside_blocks_are_code():
    source = 'html = """\n<div>\n"""\n'

    assert apply_edits(source, edit("<div>\n", "<span>\n")) == ('html = """\n<span>\n"""\n', None)

def test_unwrapped_pairs_still_work():
    answer = "<search>\nx = 1\n</search>\n<replace>\nx = 2\n</replace>\n"

    assert apply_edits(X_AND_Y, answer) == ("x = 2\ny = 1\n", None)

# --- A context line that Claude did not copy in full ---

SHORTENED = (
    "def f(a):\n"
    "    p, x = g(a)\n"
    "    # Replace by a space if both exist and\n"
    "    return x\n\n"
    "def h(a):\n"
    "    p, x = g(a)\n"
    "    return a\n"
)
START = "    # Replace by a space"

def answer_with(search, replace):
    return f"<edit>\n<search>\n{search}\n</search>\n<replace>\n{replace}\n</replace>\n</edit>"

@pytest.mark.parametrize("search, replace, old, new", [
    # The shortened line also tells which of the two places is meant.
    (f"    p, x = g(a)\n{START}", f"    _, x = g(a)\n{START}", "p, x", "_, x"),
    (f"{START}\n    return x", f"{START}\n    return x + 1", "return x", "return x + 1"),
    (f"    p, x = g(a)\n{START}", START, "    p, x = g(a)\n", ""),
])
def test_shortened_line_around_a_change_is_completed(search, replace, old, new):
    assert apply_edits(SHORTENED, answer_with(search, replace)) == (SHORTENED.replace(old, new, 1), None)

@pytest.mark.parametrize("search, replace", [
    # The shortened line is changed too: nobody knows what its rest should be.
    (f"    p, x = g(a)\n{START}", "    _, x = g(a)\n    # Replaced"),
    # Two places start like this.
    ("    p, x = g(a)\n    ret", "    _, x = g(a)\n    ret"),
    (START, f"{START}\n    y = 1"),
    (f"    p, x = other(a)\n{START}", f"    _, x = other(a)\n{START}"),
])
def test_unclear_shortened_line_is_refused(search, replace):
    code = SHORTENED.replace("    return x\n\n", "    p, x = g(a)\n    return x\n\n")

    assert apply_edits(code, answer_with(search, replace))[1].startswith("edit_not_found")
