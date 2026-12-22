"""Which fixes of a Python file are refused before any test runs."""

import pytest
from workflows.candidates import build_file_context
from workflows.fix_checks import check_candidate
from test_language_bugs import scan

def reason(tmp_path, original, candidate, path="shop.py", others=None):
    _, graph = scan(tmp_path, {path: original, **(others or {})})

    return check_candidate(original, candidate, path, graph)[1]

# --- An issue is fixed, never hidden ---

CODE = "import os\n\ndef run(text):\n    return eval(text)  # noqa: S307\n"

@pytest.mark.parametrize("comment", [
    "# NOSONAR", "# nosonar: safe", "# noqa", "# type: ignore[arg-type]", "# pylint: disable=eval-used", "# pyright: ignore"
])
def test_comment_that_hides_an_issue_is_refused(tmp_path, comment):
    candidate = CODE.replace("def run(text):", f"def run(text):  {comment}")

    assert reason(tmp_path, CODE, candidate) == f"suppression_added: {comment}"

def test_comments_that_were_there_may_stay(tmp_path):
    assert reason(tmp_path, CODE, CODE.replace("import os\n\n", "")) is None
    assert reason(tmp_path, CODE, CODE.replace("import os", "TEXT = '# NOSONAR'")) is None

# --- Names that code outside of the project may use ---

LIBRARY = (
    "import os\n"
    "from decimal import Decimal\n\n"
    "__all__ = ['Decimal', '_special']\n"
    "LIMIT = 5\n\n"
    "def parse(text, strict):\n    return text\n\n"
    "def _special():\n    pass\n\n"
    "def _helper():\n    pass\n\n"
    "class Cart:\n    def __init__(self, items):\n        self.items = items\n\n"
    "for step in range(3):\n    print(step)\n\n"
    "if __name__ == '__main__':\n    answer = parse('a', True)\n    print(answer)\n"
)

@pytest.mark.parametrize("old, new, problem", [
    ("def parse(text, strict)", "def parse(text)", "changed: parse(text, strict) -> parse(text)"),
    ("def parse(text, strict):\n    return text\n\n", "", "removed: parse"),
    ("LIMIT = 5\n", "", "removed: LIMIT"),
    ("(self, items)", "(self, things)", "changed: class Cart(self, items)"),
    ("from decimal import Decimal\n", "", "removed: Decimal"),
    ("def _special():\n    pass\n\n", "", "removed: _special"),
])
def test_public_names_are_kept_without_any_user(tmp_path, old, new, problem):
    assert reason(tmp_path, LIBRARY, LIBRARY.replace(old, new)).startswith(f"api_break: {problem}")

@pytest.mark.parametrize("old, new", [
    ("import os\n", ""),
    ("def _helper():\n    pass\n\n", ""),
    ("    answer = parse('a', True)\n    print(answer)\n", "    print(parse('a', True))\n"),
    ("for step in range(3):\n    print(step)\n\n", "print('0 1 2')\n\n"),
])
def test_names_nobody_outside_can_need_may_change(tmp_path, old, new):
    assert reason(tmp_path, LIBRARY, LIBRARY.replace(old, new)) is None

def test_imports_of_a_package_are_its_public_names(tmp_path):
    original = "from shop.cart import Cart\nimport os\n"
    others = {"shop/cart.py": "class Cart:\n    pass\n"}

    assert reason(tmp_path, original, "import os\n", "shop/__init__.py", others) == "api_break: removed: Cart"

def test_claude_is_told_the_public_names(tmp_path):
    _, graph = scan(tmp_path, {"shop.py": LIBRARY})
    context = build_file_context(tmp_path, "shop.py", graph, 10_000)

    assert "parse(text, strict)" in context
    assert "LIMIT" in context
    assert "_helper" not in context

# --- Every way to make a name in a module ---

@pytest.mark.parametrize("code", [
    "type Price = int\n",
    "for item in [1]:\n    Price = item\n",
    "for Price in [1]:\n    pass\n",
    "while True:\n    Price = 1\n    break\n",
    "try:\n    Price = 1\nexcept* ValueError:\n    Price = 2\n",
    "with open(__file__) as Price:\n    pass\n",
    "match 1:\n    case 1:\n        Price = 1\n",
])
def test_name_another_file_imports_is_kept(tmp_path, code):
    others = {"user.py": "from shop import Price\n"}

    assert reason(tmp_path, code, "OTHER = 1\n", others=others).startswith("api_break: removed: Price")

FILE_HANDLE = "with open('x') as fh:\n    DATA = fh.read()\n"

def test_name_of_an_open_file_may_change(tmp_path):
    shorter = "from pathlib import Path\nDATA = Path('x').read_text()\n"

    assert reason(tmp_path, FILE_HANDLE, shorter) is None
    assert reason(tmp_path, FILE_HANDLE, "X = 1\n") == "api_break: removed: DATA"
    assert reason(tmp_path, FILE_HANDLE, shorter, others={"user.py": "from shop import fh\n"}) == "api_break: removed: fh"

def test_star_import_of_a_package_is_kept(tmp_path):
    others = {"shop/cart.py": "class Cart:\n    pass\n"}

    assert reason(tmp_path, "from .cart import *\n", "X = 1\n", "shop/__init__.py", others) == "api_break: removed: * from .cart"
    # In an ordinary file it is an import like any other.
    assert reason(tmp_path, "from os import *\n", "X = 1\n") is None
