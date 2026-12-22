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
    "languages": set(),
    "services": set(),
    # bootstrap stays next to the launcher that starts it, but uses only the
    # standard library and is shared by every layer.
    "core": {"bootstrap", "config", "progress", "logger_config"}
}
ORDER = list(LAYERS)

# The files that contact SonarQube, Claude and Docker. The workflows get
# them handed in (core/services.py); check_setup checks the real ones.
REAL_SERVICES = {"services.sonarqube", "services.sonar_api", "services.sonar_details", "services.claude", "services.docker"}
MAY_USE_REAL_SERVICES = {"mcp_server", "setup_check"} | REAL_SERVICES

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
    assert find_violations() == set()

def test_real_services_are_handed_in():
    assert REAL_SERVICES <= set(get_modules())

    users = {module for module in get_modules() if REAL_SERVICES & set(get_imports(module))}

    assert users - MAY_USE_REAL_SERVICES == set()
