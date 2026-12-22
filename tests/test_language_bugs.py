"""Regression tests for LAN-01 to LAN-07 in docs/archive/MULTILANGUAGE_DESIGN.md."""

import sys
from unittest.mock import patch

import pytest

from workflows import generated_tests
from workflows.analyze import scan_project, without_file_limit
from workflows.approve import find_test_coverage_problem
from languages.python.api import find_api_breaks
from languages.python.modules import get_importable_name
from languages.python.syntax import validate_code, validate_test_code
from project.graph import find_cycles
from workflows.candidates import build_file_context
from workflows.fix_checks import check_candidate
from workflows.generated_tests import generate_project_tests
from workflows.targets import select_target_files
from languages.python.pytest_runner import get_python_path
from stand_ins import fake_services
from workflows.validation import validate_file_path

CONFIG = {"max_project_files": 200, "target": "python"}

def scan(root, files):
    for relative_path, content in files.items():
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    return scan_project(root, CONFIG)

# --- LAN-01: class members and async ---

API = (
    "class Cart:\n"
    "    limit = 5\n\n"
    "    def __init__(self, items):\n"
    "        self.items = items\n\n"
    "    def __len__(self):\n"
    "        return 1\n\n"
    "    def total(self):\n"
    "        return 1\n\n"
    "    @property\n"
    "    def size(self):\n"
    "        return 2\n\n"
    "    def unused(self):\n"
    "        return 3\n\n"
    "async def fetch(url):\n"
    "    return url\n"
)
CALLER = (
    "from api import Cart, fetch\n\n"
    "async def go(url):\n"
    "    cart = Cart([])\n"
    "    print(cart.total(), cart.size, cart.items, cart.limit, len(cart))\n"
    "    await fetch(url)\n"
)

@pytest.mark.parametrize("old, new, reason", [
    ("def total(self)", "def sum_all(self)", "removed: Cart.total"),
    ("def total(self)", "def total(self, tax)", "changed in Cart: total"),
    ("    def total(self)", "    async def total(self)", "changed in Cart: total"),
    ("    def total(self)", "    @staticmethod\n    def total(self)", "changed in Cart: total"),
    ("    @property\n", "", "changed in Cart: size"),
    ("self.items = items", "self.things = items", "removed: Cart.items"),
    ("limit = 5", "maximum = 5", "removed: Cart.limit"),
    ("def __len__(self)", "def count(self)", "removed: Cart.__len__"),
    ("async def fetch", "def fetch", "changed: async fetch(url) -> fetch(url)"),
])
def test_used_members_and_async_are_protected(tmp_path, old, new, reason):
    _, graph = scan(tmp_path, {"api.py": API, "caller.py": CALLER})

    code, rejection = check_candidate(API, API.replace(old, new), "api.py", graph)

    assert code is None
    assert reason in rejection

@pytest.mark.parametrize("old, new", [
    ("return 1", "return 1 + 0"),
    ("def unused(self)", "def renamed(self)"),
    ("class Cart:", "class Cart(object):"),
    # A property that can also be set still does what callers need.
    ("        return 2\n", "        return 2\n\n    @size.setter\n    def size(self, value):\n        pass\n"),
])
def test_harmless_class_changes_are_accepted(tmp_path, old, new):
    _, graph = scan(tmp_path, {"api.py": API, "caller.py": CALLER})
    candidate = API.replace(old, new)

    assert check_candidate(API, candidate, "api.py", graph) == (candidate, None)

def test_member_of_an_object_from_a_function_is_protected(tmp_path):
    # caller.py never names Cart.
    api = "class Cart:\n    def total(self):\n        return 1\n\ndef get_cart():\n    return Cart()\n"
    _, graph = scan(tmp_path, {"api.py": api, "caller.py": "from api import get_cart\n\nget_cart().total()\n"})

    assert check_candidate(api, api.replace("total", "sum_all"), "api.py", graph)[1] == "api_break: removed: Cart.total"

def test_method_overridden_by_a_subclass_is_protected(tmp_path):
    api = "class Job:\n    def run(self):\n        self.step()\n\n    def step(self):\n        pass\n"
    caller = "from api import Job\n\nclass Import(Job):\n    def step(self):\n        print(1)\n"
    _, graph = scan(tmp_path, {"api.py": api, "caller.py": caller})

    assert check_candidate(api, api.replace("step", "work"), "api.py", graph)[1] == "api_break: removed: Job.step"

def test_members_of_an_unimported_module_may_change(tmp_path):
    api = "class Cart:\n    def total(self):\n        return 1\n"
    _, graph = scan(tmp_path, {"api.py": api, "other.py": "def f(x):\n    return x.total()\n"})

    assert check_candidate(api, api.replace("total", "sum_all"), "api.py", graph)[1] is None

def test_base_classes():
    original = "class Cart(Basket):\n    def total(self):\n        return 1\n"
    moved = "class Base(Basket):\n    def total(self):\n        return 1\n\nclass Cart(Base):\n    pass\n"

    assert find_api_breaks(original, moved, {"Cart"}, {"total"}) == []
    assert find_api_breaks(original, original.replace("(Basket)", ""), {"Cart"}) == ["removed base class of Cart: Basket"]

def test_class_named_like_its_own_base_ends():
    code = "class A(B):\n    pass\n\nclass B(A):\n    pass\n"

    assert find_api_breaks(code, code, {"A", "B"}, {"x"}) == []

def test_dataclass_fields_are_its_arguments():
    original = "@dataclass\nclass Item:\n    name: str\n    tags: list = field(default_factory=list)\n    key: int = field(init=False)\n"

    assert find_api_breaks(original, original.replace(": str", ": 'str'"), {"Item"}) == []
    assert find_api_breaks(original, original.replace("    name: str\n", ""), {"Item"}) == [
        "changed: class Item(name, tags=...) -> class Item(tags=...)"
    ]

def test_prompt_lists_the_members_in_use(tmp_path):
    _, graph = scan(tmp_path, {"api.py": API, "caller.py": CALLER})
    context = build_file_context(tmp_path, "api.py", graph, 10_000)

    assert "Cart: total(self)" in context
    assert "Cart: size (property)" in context
    assert "unused" not in context

# --- LAN-02: import aliases per scope ---

MODULES = {"a.py": "def pay():\n    pass\n", "b.py": "def ship():\n    pass\n"}
ONE = "def one():\n    import a as svc\n    svc.pay()\n"
TWO = "def two():\n    import b as svc\n    svc.ship()\n"

@pytest.mark.parametrize("main", [ONE + "\n" + TWO, TWO + "\n" + ONE])
def test_same_alias_in_two_functions(tmp_path, main):
    _, graph = scan(tmp_path, {**MODULES, "main.py": main})

    assert graph.used_names["a.py"] == {"pay"}
    assert graph.used_names["b.py"] == {"ship"}
    assert "removed: pay" in check_candidate(MODULES["a.py"], "def receive():\n    pass\n", "a.py", graph)[1]

@pytest.mark.parametrize("main", [
    # A function sees the alias of the function or module around it.
    "import a as svc\n\ndef one():\n    def inner():\n        svc.pay()\n    return inner\n",
    # "global" and "nonlocal" bind it outside.
    "def load():\n    global svc\n    import a as svc\n\ndef one():\n    svc.pay()\n",
    "def one():\n    svc = None\n    def load():\n        nonlocal svc\n        import a as svc\n    load()\n    svc.pay()\n",
    # Not known which branch ran: both modules are protected.
    "if X:\n    import a as svc\nelse:\n    import b as svc\n\nsvc.pay()\n",
    # A method does not see its class's alias, only the module's.
    "import a as svc\n\nclass C:\n    import b as svc\n    def f(self):\n        svc.pay()\n",
    # Defaults belong to the scope outside the function.
    "import a as svc\n\ndef one(x=svc.pay):\n    import b as svc\n    svc.ship()\n",
])
def test_alias_scopes(tmp_path, main):
    _, graph = scan(tmp_path, {**MODULES, "main.py": main})

    assert "pay" in graph.used_names["a.py"]

def test_relative_import_alias_in_a_function(tmp_path):
    _, graph = scan(tmp_path, {
        "shop/__init__.py": "", "shop/a.py": MODULES["a.py"], "shop/b.py": MODULES["b.py"],
        "shop/main.py": "def one():\n    from . import a as svc\n    svc.pay()\n\ndef two():\n    from . import b as svc\n    svc.ship()\n"
    })

    assert graph.used_names["shop/a.py"] == {"pay"}
    assert graph.used_names["shop/b.py"] == {"ship"}

# --- LAN-03: code that parses but does not compile ---

@pytest.mark.parametrize("code", [
    "return 1\n", "break\n", "def f(a, a):\n    pass\n", "def f():\n    x = 1\n    global x\n", "x = 1\0\n"
])
def test_code_python_cannot_compile_is_rejected(code):
    assert validate_code(code) is False
    assert validate_test_code("def test_a():\n    pass\n" + code) is False

def test_compiling_does_not_run_or_warn(recwarn):
    assert validate_code("def f():\n    return 1\n\nraise SystemExit(f() is 1)\n") is True
    assert not recwarn.list

def test_uncompilable_project_file_still_protects_names(tmp_path):
    _, graph = scan(tmp_path, {**MODULES, "main.py": "from a import pay\nreturn pay()\n"})

    assert graph.parse_errors == ["main.py"]
    assert graph.used_names["a.py"] == {"pay"}

# --- LAN-04: import names in nested projects ---

PRICE = "apps/order-service/src/shop/price.py"
NESTED = {
    "apps/order-service/pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["src"]\n',
    PRICE: "def cost():\n    return 9\n"
}
PRICE_TESTS = "from shop.price import cost\n\ndef test_a():\n    assert cost() == 9\n"
GENERATION = {"test_generation_max_attempts": 3, "llm_timeout": 1, "project_test_timeout": 1, "sandbox": {}}

def test_nested_project_uses_its_short_name(tmp_path):
    project_files, graph = scan(tmp_path, NESTED)

    with (
        patch.object(generated_tests, "generate_tests", return_value=PRICE_TESTS) as generate,
        patch.object(generated_tests, "run_project_tests_with_output", return_value=(True, ""))
    ):
        result = generate_project_tests(tmp_path, project_files, PRICE, graph, GENERATION, fake_services(), "tests_generated/test_x.py")

    assert result == ("tests_generated/test_x.py", PRICE_TESTS)
    assert generate.call_count == 1
    assert generate.call_args.args[1] == "shop.price"
    assert project_files.generated_test_roots == ["apps/order-service/src"]

    # The approval step looks for the same name.
    changes = [{"path": PRICE}]
    assert find_test_coverage_problem(changes, [{"code": PRICE_TESTS}], graph) is None
    assert "shop.price" in find_test_coverage_problem(changes, [{"code": "def test_a():\n    pass\n"}], graph)

@pytest.mark.parametrize("extra", [
    # Two nested projects with the same module: neither proves the other.
    {"apps/bill-service/pyproject.toml": "", "apps/bill-service/src/shop/price.py": "X = 1\n"},
    # A package of the same name in the project root would be loaded instead.
    {"shop/__init__.py": ""},
])
def test_unclear_import_name_is_skipped_before_any_claude_call(tmp_path, extra):
    _, graph = scan(tmp_path, {**NESTED, **extra})
    assert get_importable_name(graph, PRICE) not in ("shop.price", graph.names[PRICE])

def test_file_without_import_name_is_skipped(tmp_path):
    _, graph = scan(tmp_path, {"my-script.py": "X = 1\n"})
    report = {"failed_files": ["my-script.py"], "files": {"my-script.py": {"score": 50, "passed": False, "issues": []}}}

    targets, skipped = select_target_files(report, graph, {"max_files_per_run": 5})

    assert targets == []
    assert skipped == {"my-script.py": "no_import_name"}

def test_ordinary_projects_need_no_extra_folders(tmp_path):
    project_files, graph = scan(tmp_path, {
        "shop/cart.py": "X = 1\n", "tests/test_cart.py": "from cart import X\n", "pytest.ini": "[pytest]\npythonpath = shop\n"
    })

    assert get_importable_name(graph, "shop/cart.py") == "shop.cart"
    assert project_files.generated_test_roots == []
    assert get_python_path(tmp_path) == "/app"
    assert get_python_path(tmp_path, ["a/src"]) == "/app:/app/a/src"

def test_submodule_import_form_counts():
    assert validate_test_code("from shop import price\n\ndef test_a():\n    pass\n", "shop.price") is True
    assert validate_test_code("from .shop import price\n\ndef test_a():\n    pass\n", "shop.price") is False

# --- LAN-05: long import chains ---

def test_long_import_chain():
    size = sys.getrecursionlimit() + 100
    chain = {f"m{i:05}": {f"m{i + 1:05}"} for i in range(size)}
    chain[f"m{size:05}"] = set()

    assert find_cycles(chain) == []

    chain[f"m{size:05}"] = {"m00000"}

    assert find_cycles(chain) == [sorted(chain)]

def test_several_cycles():
    imports = {"a": {"b"}, "b": {"a", "c"}, "c": {"d"}, "d": {"c"}, "e": {"e"}, "f": {"a", "e"}}

    assert find_cycles(imports) == [["a", "b"], ["c", "d"], ["e"]]

# --- LAN-06: valid TOML of the wrong shape ---

@pytest.mark.parametrize("content", [
    "[tool]\npytest = false\n", "tool = 1\n", "[tool.pytest]\nini_options = 3\n", "[tool.pytest.ini_options]\npythonpath = 5\n"
])
def test_wrong_pytest_settings_are_ignored(tmp_path, content):
    project_files, _ = scan(tmp_path, {"app.py": "X = 1\n", "pyproject.toml": content})

    assert project_files.source_files == ["app.py"]

# --- LAN-07: one rule for the extension ---

def test_uppercase_extension_is_refused_everywhere(tmp_path):
    project_files, _ = scan(tmp_path, {"OTHER.PY": "X = 1\n", "api.py": "X = 1\n"})

    assert project_files.source_files == ["api.py"]
    assert validate_file_path(str(tmp_path / "api.py"), tmp_path.resolve()).name == "api.py"

    with pytest.raises(ValueError, match="lowercase"):
        validate_file_path(str(tmp_path / "OTHER.PY"), tmp_path.resolve())

def test_both_analyses_agree_on_code_python_cannot_compile(tmp_path):
    from languages.python.syntax import find_syntax_error
    from project_files import scan_python

    (tmp_path / "broken.py").write_text("x = 1\nreturn x\n", encoding="utf-8")
    _, graph = scan_python(tmp_path)

    assert graph.parse_errors == ["broken.py"]
    assert find_syntax_error(tmp_path / "broken.py") == "Syntax error at line 2: 'return' outside function"

def test_syntax_error_without_a_line(tmp_path):
    from languages.python.syntax import find_syntax_error

    (tmp_path / "null.py").write_text("x = 1\0\n", encoding="utf-8")

    assert "None" not in find_syntax_error(tmp_path / "null.py")
