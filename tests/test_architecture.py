"""
The layers of docs/ARCHITECTURE.md: a file may use only its own layer
and those below it.
"""

import ast
from pathlib import Path
import pytest

ENGINE = Path(__file__).resolve().parent.parent / "plugins" / "refinery" / "engine"

# From the top to the bottom. Folders are layers of their own; the files
# that did not move yet are listed with the layer they belong to.
LAYERS = {
    "server": {"launcher", "mcp_server"},
    "workflows": {
        "analysis", "improvement", "approval", "backups", "setup_check", "report_details", "reporting", "validation"
    },
    "project": {"scoring"},
    "languages": {"node_project"},
    "services": {
        "sonar", "sonar_details", "llm", "edits", "sandbox", "sandbox_image", "file_manager", "pending_reviews",
        "run_lock"
    },
    # bootstrap stays next to the launcher that starts it, but uses only the
    # standard library and is shared by every layer.
    "core": {"bootstrap", "config", "progress", "logger_config"}
}
ORDER = list(LAYERS)

# Uses of a higher layer from before the rework. Each step removes some;
# none may be added.
KNOWN_VIOLATIONS = {
    ("llm", "languages.javascript.files"),
    ("sandbox", "node_project"),
    ("sandbox_image", "languages.javascript.files"),
    ("sandbox_image", "node_project"),
    ("sonar", "reporting")
}

def get_layer(module):
    folder = module.split(".")[0]

    return next((layer for layer, files in LAYERS.items() if folder == layer or module in files), None)

def get_modules():
    names = (path.relative_to(ENGINE).with_suffix("").as_posix().replace("/", ".") for path in ENGINE.rglob("*.py"))

    return sorted(name.removesuffix(".__init__") for name in names)

def get_imports(module):
    path = ENGINE / module.replace(".", "/")
    path = path / "__init__.py" if path.is_dir() else path.with_name(f"{path.name}.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
            yield from (f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)

def find_violations():
    modules = set(get_modules())

    return {
        (module, used)
        for module in modules for used in get_imports(module)
        if used in modules and ORDER.index(get_layer(used)) < ORDER.index(get_layer(module))
    }

@pytest.mark.parametrize("module", get_modules())
def test_every_file_has_a_layer(module):
    assert get_layer(module) is not None

def test_no_file_uses_a_higher_layer():
    assert find_violations() - KNOWN_VIOLATIONS == set()

def test_solved_violations_are_removed_from_the_list():
    assert KNOWN_VIOLATIONS - find_violations() == set()
