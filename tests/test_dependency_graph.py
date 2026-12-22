import pytest
from languages.python.api import extract_public_api, find_api_breaks
from languages.python.modules import build_module_graph, get_module_name
from project_files import find_python_files, scan_python

def create_project(root, files):
    for relative_path, content in files.items():
        file_path = root / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")

    return build_module_graph(root, find_python_files(root))

def untested_modules(graph):
    return sorted(
        module for module in graph.modules
        if not graph.tests_for[module] and module not in graph.empty_modules
    )

SHOP_PROJECT = {
    "shop/__init__.py": "",
    "shop/pricing.py": (
        "TAX_RATE = 0.2\n\n"
        "def apply_discount(price, rate):\n"
        "    return price * (1 - rate)\n\n"
        "def _round(value):\n"
        "    return round(value, 2)\n"
    ),
    "shop/cart.py": (
        "from .pricing import apply_discount\n\n"
        "class Cart:\n"
        "    def __init__(self, items):\n"
        "        self.items = items\n\n"
        "    def total(self):\n"
        "        return sum(apply_discount(p, 0.1) for p in self.items)\n"
    ),
    "shop/checkout.py": (
        "import shop.pricing\n"
        "from shop import cart\n\n"
        "def checkout(items):\n"
        "    basket = cart.Cart(items)\n"
        "    return basket.total() * (1 + shop.pricing.TAX_RATE)\n"
    ),
    "main.py": "from shop.checkout import checkout\n\nprint(checkout([10]))\n",
    "tests/test_cart.py": (
        "from shop.cart import Cart\n\n"
        "def test_total():\n"
        "    assert Cart([10]).total() == 9\n"
    )
}

def test_module_names():
    assert get_module_name("shop/cart.py", [""]) == "shop.cart"
    assert get_module_name("shop/__init__.py", [""]) == "shop"
    assert get_module_name("main.py", [""]) == "main"
    assert get_module_name("src/shop/cart.py", ["src", ""]) == "shop.cart"
    assert get_module_name("tools/run.py", ["src", ""]) == "tools.run"

def test_imports_and_dependents(tmp_path):
    graph = create_project(tmp_path, SHOP_PROJECT)

    assert graph.modules["shop.cart"] == "shop/cart.py"

    assert graph.imports["shop.cart"] == {"shop.pricing"}
    assert graph.imports["shop.checkout"] == {"shop.pricing", "shop.cart"}
    assert graph.imports["main"] == {"shop.checkout"}

    assert graph.dependents["shop.pricing"] == {"shop.cart", "shop.checkout"}
    assert graph.dependents["main"] == set()

def test_used_names(tmp_path):
    graph = create_project(tmp_path, SHOP_PROJECT)

    # apply_discount via relative import, TAX_RATE via attribute access
    assert graph.used_names["shop.pricing"] == {"apply_discount", "TAX_RATE"}

    # Cart via "from shop import cart" + cart.Cart and from the test file
    assert graph.used_names["shop.cart"] == {"Cart"}
    assert graph.used_names["shop.checkout"] == {"checkout"}

def test_tests_for_modules(tmp_path):
    graph = create_project(tmp_path, SHOP_PROJECT)

    assert graph.tests_for["shop.cart"] == {"tests/test_cart.py"}
    # The empty shop/__init__.py has no code to test.
    assert untested_modules(graph) == [
        "main",
        "shop.checkout",
        "shop.pricing"
    ]
    assert "shop" in graph.empty_modules

def test_test_files_are_not_modules(tmp_path):
    graph = create_project(tmp_path, SHOP_PROJECT)

    assert "tests.test_cart" not in graph.modules

def test_external_imports_ignored(tmp_path):
    graph = create_project(tmp_path, {
        "app.py": "import os\nimport requests\nfrom json import dumps\n"
    })

    assert graph.imports["app"] == set()

def test_cycles_detected(tmp_path):
    create_project(tmp_path, {
        "a.py": "import b\n",
        "b.py": "import c\n",
        "c.py": "import a\n",
        "d.py": "import a\n"
    })

    assert scan_python(tmp_path)[1].cycles == [["a.py", "b.py", "c.py"]]

def test_star_import(tmp_path):
    graph = create_project(tmp_path, {
        "helpers.py": "def add(a, b):\n    return a + b\n",
        "app.py": "from helpers import *\n"
    })

    assert graph.used_names["helpers"] == {"*"}

def test_dynamic_import_and_parse_error(tmp_path):
    graph = create_project(tmp_path, {
        "loader.py": "import importlib\nplugin = importlib.import_module('x')\n",
        "broken.py": "def broken(:\n"
    })

    assert graph.dynamic_imports == ["loader.py"]
    assert graph.parse_errors == ["broken.py"]

def test_src_layout(tmp_path):
    graph = create_project(tmp_path, {
        "src/shop/__init__.py": "",
        "src/shop/cart.py": "from shop.pricing import TAX\n",
        "src/shop/pricing.py": "TAX = 0.2\n"
    })

    assert graph.imports["shop.cart"] == {"shop.pricing"}

def test_extract_public_api():
    source_code = (
        "import os\n"
        "from math import floor as round_down\n"
        "LIMIT = 10\n"
        "_cache = {}\n\n"
        "def add(a, b=1, *args, **kwargs):\n"
        "    return a + b\n\n"
        "async def fetch(url):\n"
        "    pass\n\n"
        "def _private():\n"
        "    pass\n\n"
        "class Cart:\n"
        "    def __init__(self, items):\n"
        "        self.items = items\n"
    )

    assert extract_public_api(source_code) == {
        "os": "import",
        "round_down": "import",
        "LIMIT": "variable",
        "add": "add(a, b=1, *args, **kwargs)",
        "fetch": "async fetch(url)",
        "Cart": "class Cart(self, items)"
    }

ORIGINAL_CODE = (
    "def apply_discount(price, rate):\n"
    "    unused = 1\n"
    "    return price * (1 - rate)\n\n"
    "def unused_helper():\n"
    "    pass\n"
)

def test_compatible_change_accepted():
    candidate_code = (
        "def apply_discount(price, rate):\n"
        "    return price * (1 - rate)\n"
    )

    # unused_helper was removed, but no other file uses it.
    assert find_api_breaks(ORIGINAL_CODE, candidate_code, {"apply_discount"}) == []

def test_removed_name_rejected():
    candidate_code = "def unused_helper():\n    pass\n"

    assert find_api_breaks(ORIGINAL_CODE, candidate_code, {"apply_discount"}) == [
        "removed: apply_discount"
    ]

def test_changed_signature_rejected():
    candidate_code = (
        "def apply_discount(price, rate=0.1):\n"
        "    return price * (1 - rate)\n"
    )

    assert find_api_breaks(ORIGINAL_CODE, candidate_code, {"apply_discount"}) == [
        "changed: apply_discount(price, rate) -> apply_discount(price, rate=0.1)"
    ]

def test_star_import_protects_all_public_names():
    candidate_code = (
        "def apply_discount(price, rate):\n"
        "    return price * (1 - rate)\n"
    )

    assert find_api_breaks(ORIGINAL_CODE, candidate_code, {"*"}) == [
        "removed: unused_helper"
    ]

def test_src_package_and_root_init(tmp_path):
    assert get_module_name("src/__init__.py", ["src", ""]) == "src"
    assert get_module_name("__init__.py", [""]) is None

    graph = create_project(tmp_path, {
        "__init__.py": "",
        "app.py": "X = 1\n"
    })

    assert graph.unnamed_files == ["__init__.py"]
    assert list(graph.modules) == ["app"]

def test_duplicate_module_names_reported(tmp_path):
    graph = create_project(tmp_path, {
        "app.py": "X = 1\n",
        "src/app.py": "Y = 2\n"
    })

    assert graph.modules["app"] == "app.py"
    assert graph.duplicate_modules == ["src/app.py"]

def test_dynamic_import_by_function_name(tmp_path):
    graph = create_project(tmp_path, {
        "loader.py": "from importlib import import_module\nm = import_module('x')\n"
    })

    assert graph.dynamic_imports == ["loader.py"]

def test_public_api_in_top_level_blocks():
    source_code = (
        "try:\n"
        "    import ujson as json\n"
        "except ImportError:\n"
        "    import json\n"
        "A, (B, C) = 1, (2, 3)\n"
        "if True:\n"
        "    def helper(x):\n"
        "        inner = 1\n"
        "        return x\n"
    )

    assert extract_public_api(source_code) == {
        "json": "import",
        "A": "variable",
        "B": "variable",
        "C": "variable",
        "helper": "helper(x)"
    }


def test_unreadable_file_reported(tmp_path):
    from languages.python.modules import build_module_graph

    (tmp_path / "good.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "bad.py").write_bytes(b"name = '\xe7'\n")

    graph = build_module_graph(tmp_path, find_python_files(tmp_path))

    assert graph.unreadable_files == ["bad.py"]
    assert "bad.py" in graph.parse_errors


def test_tests_reach_modules_through_packages(tmp_path):
    # attrs-style layout: tests import the package, the code lives in
    # private modules that the package's __init__.py re-exports.
    graph = create_project(tmp_path, {
        "lib/__init__.py": "from ._funcs import asdict\nfrom .inner import helper\n",
        "lib/_funcs.py": "def asdict(x):\n    return {}\n",
        "lib/inner/__init__.py": "from ._impl import helper\n",
        "lib/inner/_impl.py": "def helper():\n    return 1\n",
        "lib/unused.py": "def other():\n    return 2\n",
        "tests/test_lib.py": "import lib\n\ndef test_asdict():\n    assert lib.asdict(1) == {}\n"
    })

    assert graph.tests_for["lib._funcs"] == {"tests/test_lib.py"}
    assert graph.tests_for["lib.inner._impl"] == {"tests/test_lib.py"}

    # A module the package does not import is still untested.
    assert untested_modules(graph) == ["lib.unused"]


def test_excluded_files_keep_names_protected(tmp_path):
    from languages.python.modules import build_module_graph

    files = {
        "shop/__init__.py": "",
        "shop/cart.py": "def total():\n    return 1\n",
        "scripts/report.py": "from shop.cart import total\n\nprint(total())\n"
    }

    for path, content in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(content, encoding="utf-8")

    project_files = find_python_files(tmp_path, exclude=["scripts"])
    graph = build_module_graph(tmp_path, project_files)

    assert graph.excluded_files == ["scripts/report.py"]
    assert "scripts/report.py" not in graph.modules.values()

    # The excluded script still uses total(), so removing it is an API break.
    assert "total" in graph.used_names["shop.cart"]

# ---------------------------------------------------------------------
# Import names from pytest's pythonpath, nested projects and test folders
# ---------------------------------------------------------------------

def test_pytest_ini_pythonpath(tmp_path):
    graph = create_project(tmp_path, {
        "pytest.ini": "[pytest]\npythonpath = plugin/engine\n",
        "plugin/engine/sandbox.py": "def run():\n    return 1\n",
        "plugin/engine/llm.py": "from sandbox import run\n",
        "tests/test_sandbox.py": "import sandbox\n\ndef test_run():\n    assert sandbox.run() == 1\n",
    })

    assert graph.import_names["sandbox"] == "plugin.engine.sandbox"
    assert graph.tests_for["plugin.engine.sandbox"] == {"tests/test_sandbox.py"}
    assert graph.dependents["plugin.engine.sandbox"] == {"plugin.engine.llm"}
    assert graph.used_names["plugin.engine.sandbox"] == {"run"}
    assert untested_modules(graph) == ["plugin.engine.llm"]

def test_nested_project_pyproject(tmp_path):
    graph = create_project(tmp_path, {
        "examples/shop/pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["."]\n',
        "examples/shop/shop/__init__.py": "",
        "examples/shop/shop/cart.py": "X = 1\n",
        "examples/shop/tests/test_cart.py": "from shop.cart import X\n\ndef test_x():\n    assert X\n",
    })

    assert graph.tests_for["examples.shop.shop.cart"] == {"examples/shop/tests/test_cart.py"}

@pytest.mark.parametrize("config_file, content", [
    ("pyproject.toml", '[tool.pytest]\npythonpath = ["lib"]\n'),
    ("pyproject.toml", '[tool.pytest.ini_options]\npythonpath = "lib"\n'),
    ("tox.ini", "[pytest]\npythonpath = lib\n"),
    ("setup.cfg", "[tool:pytest]\npythonpath = ./lib/\n"),
])
def test_pytest_config_formats(tmp_path, config_file, content):
    graph = create_project(tmp_path, {
        config_file: content,
        "lib/util.py": "X = 1\n",
        "tests/test_util.py": "import util\n",
    })

    assert graph.tests_for["lib.util"] == {"tests/test_util.py"}

def test_nested_src_layout(tmp_path):
    graph = create_project(tmp_path, {
        "packages/core/setup.cfg": "[metadata]\nname = core\n",
        "packages/core/src/core/__init__.py": "",
        "packages/core/src/core/math.py": "X = 1\n",
        "packages/core/tests/test_math.py": "from core.math import X\n",
    })

    assert graph.tests_for["packages.core.src.core.math"] == {"packages/core/tests/test_math.py"}

def test_test_file_next_to_its_module(tmp_path):
    graph = create_project(tmp_path, {
        "tools/util.py": "X = 1\n",
        "tools/test_util.py": "from util import X\n",
    })

    assert graph.tests_for["tools.util"] == {"tools/test_util.py"}

def test_ambiguous_and_outside_names_are_ignored(tmp_path):
    graph = create_project(tmp_path, {
        "pytest.ini": "[pytest]\npythonpath = a b ../outside\n",
        "a/util.py": "X = 1\n",
        "b/util.py": "X = 2\n",
        "tests/test_util.py": "import util\n",
    })

    assert "util" not in graph.import_names
    assert untested_modules(graph) == ["a.util", "b.util"]

def test_broken_config_files_are_skipped(tmp_path):
    graph = create_project(tmp_path, {
        "pyproject.toml": "[tool.pytest\n",
        "pytest.ini": "pythonpath = lib\n",
        "lib/util.py": "X = 1\n",
        "tests/test_util.py": "import util\n",
    })

    assert untested_modules(graph) == ["lib.util"]

# ---------------------------------------------------------------------
# The graph the engine works with knows files by path
# ---------------------------------------------------------------------

def test_graph_by_path_says_the_same(tmp_path):
    modules = create_project(tmp_path, SHOP_PROJECT)
    _, graph = scan_python(tmp_path)

    assert graph.files == set(modules.modules.values())
    assert graph.names["shop/cart.py"] == "shop.cart"
    assert graph.imports["shop/checkout.py"] == {"shop/pricing.py", "shop/cart.py"}
    assert graph.dependents["shop/pricing.py"] == {"shop/cart.py", "shop/checkout.py"}
    assert graph.tests_for["shop/cart.py"] == {"tests/test_cart.py"}
    assert graph.used_names["shop/cart.py"] == {"Cart"}
    assert graph.untested_files() == sorted(modules.modules[name] for name in untested_modules(modules))
    assert "shop/__init__.py" in graph.need_no_tests

# ---------------------------------------------------------------------
# Private names and scripts that other files use
# ---------------------------------------------------------------------

PRIVATE_HELPER = "def _round(v, n):\n    return round(v, 2)\n\ndef total(v):\n    return _round(v, 2)\n"

def test_private_name_another_file_uses_is_protected():
    changed = PRIVATE_HELPER.replace("_round(v, n)", "_round(v)")

    assert find_api_breaks(PRIVATE_HELPER, changed, {"_round"}) == ["changed: _round(v, n) -> _round(v)"]

def test_private_name_only_its_own_file_uses_may_change():
    changed = PRIVATE_HELPER.replace("_round(v, n)", "_round(v)")

    # A star import does not take names that start with "_".
    assert find_api_breaks(PRIVATE_HELPER, changed, {"total"}) == []
    assert find_api_breaks(PRIVATE_HELPER, changed, {"*"}) == []

def test_private_name_stays_protected_next_to_a_star_import():
    changed = PRIVATE_HELPER.replace("_round(v, n)", "_round(v)")

    assert find_api_breaks(PRIVATE_HELPER, changed, {"*", "_round"}) == ["changed: _round(v, n) -> _round(v)"]

def test_script_imports_a_file_next_to_it(tmp_path):
    # Python puts a script's own folder on sys.path.
    graph = create_project(tmp_path, {
        "tools/run.py": "from helpers import load\n\nload('a', 'r')\n",
        "tools/helpers.py": "def load(path, mode):\n    return path\n",
        "tests/test_helpers.py": "import tools.helpers\n",
    })

    assert graph.dependents["tools.helpers"] == {"tools.run"}
    assert graph.used_names["tools.helpers"] == {"load"}

def test_project_module_wins_over_a_file_next_to_the_script(tmp_path):
    graph = create_project(tmp_path, {
        "tools/run.py": "from helpers import load\n",
        "tools/helpers.py": "def load():\n    pass\n",
        "helpers.py": "def load():\n    pass\n",
    })

    assert graph.imports["tools.run"] == {"helpers"}

def test_standard_library_is_not_a_file_next_to_the_module(tmp_path):
    graph = create_project(tmp_path, {
        "shop/__init__.py": "",
        "shop/cart.py": "import json\n\njson.dumps({})\n",
        "shop/json.py": "def dumps(value):\n    return ''\n",
    })

    assert graph.imports["shop.cart"] == set()
