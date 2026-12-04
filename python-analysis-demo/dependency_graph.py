import ast
import logging
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from file_manager import read_source_code, SourceEncodingError

logger = logging.getLogger(__name__)

ALL_NAMES = "*"

@dataclass
class DependencyGraph:
    # Module name → relative path, e.g. "shop.cart" → "shop/cart.py"
    modules: dict[str, str] = field(default_factory=dict)

    # Module name → project modules it imports
    imports: dict[str, set[str]] = field(default_factory=dict)

    # Module name → project modules that import it
    dependents: dict[str, set[str]] = field(default_factory=dict)

    # Module name → test files that import it directly
    tests_for: dict[str, set[str]] = field(default_factory=dict)

    # Module name → names other project files use from it.
    # "*" means a star import uses every public name.
    used_names: dict[str, set[str]] = field(default_factory=dict)

    # Informational findings for the project report
    duplicate_modules: list[str] = field(default_factory=list)
    unnamed_files: list[str] = field(default_factory=list)
    cycles: list[list[str]] = field(default_factory=list)
    dynamic_imports: list[str] = field(default_factory=list)
    parse_errors: list[str] = field(default_factory=list)
    unreadable_files: list[str] = field(default_factory=list)
    excluded_files: list[str] = field(default_factory=list)

    # Modules without code (e.g. an empty __init__.py) need no tests.
    empty_modules: set[str] = field(default_factory=set)

    def module_for_path(self, relative_path):
        for module_name, path in self.modules.items():
            if path == relative_path:
                return module_name

        return None

    def untested_modules(self):
        return sorted(
            module for module in self.modules
            if not self.tests_for[module] and module not in self.empty_modules
        )

# ---------------------------------------------------------------------
# Module names
# ---------------------------------------------------------------------

def get_import_roots(project_root):
    # Files under "src/" are imported without the "src." prefix.
    if (Path(project_root) / "src").is_dir():
        return ["src", ""]

    return [""]

def get_module_name(relative_path, import_roots):
    """
    Returns the import name of a file, e.g. "shop/cart.py" → "shop.cart".
    Returns None for a file that has no import name, such as an
    __init__.py placed directly in the project root.
    """

    path = PurePosixPath(relative_path)

    for import_root in import_roots:
        if import_root and path.parts[0] != import_root:
            continue

        parts = list(path.parts[1:] if import_root else path.parts)
        parts[-1] = path.stem

        if parts[-1] == "__init__":
            parts = parts[:-1]

        # "src/__init__.py" makes "src" a package itself,
        # so the next import root is tried.
        if not parts:
            continue

        return ".".join(parts)

    return None

def get_package_name(module_name, relative_path):
    # The package used as the starting point of relative imports.
    if PurePosixPath(relative_path).name == "__init__.py":
        return module_name

    return module_name.rpartition(".")[0]

# ---------------------------------------------------------------------
# Import resolution
# ---------------------------------------------------------------------

def find_project_module(dotted_name, modules):
    # Returns the longest prefix of dotted_name that is a project module,
    # e.g. "shop.cart.Cart" → "shop.cart".
    parts = dotted_name.split(".")

    for length in range(len(parts), 0, -1):
        candidate = ".".join(parts[:length])

        if candidate in modules:
            return candidate

    return None

def resolve_relative_module(node, package_name):
    if node.level == 0:
        return node.module

    package_parts = package_name.split(".") if package_name else []

    levels_up = node.level - 1

    if levels_up > len(package_parts):
        return None

    base_parts = package_parts[:len(package_parts) - levels_up]

    if node.module:
        base_parts.append(node.module)

    return ".".join(base_parts)

def get_dotted_name(node):
    # Converts an attribute chain such as shop.cart.Cart into "shop.cart.Cart".
    parts = []

    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value

    if not isinstance(node, ast.Name):
        return None

    parts.append(node.id)

    return ".".join(reversed(parts))

def is_dynamic_import(node):
    if not isinstance(node, ast.Call):
        return False

    function = node.func

    # Covers "importlib.import_module(...)", "import_module(...)"
    # after "from importlib import import_module" and "__import__(...)".
    if isinstance(function, ast.Name):
        return function.id in {"__import__", "import_module"}

    if isinstance(function, ast.Attribute):
        return function.attr == "import_module"

    return False

def collect_file_imports(tree, module_name, package_name, modules):
    """
    Returns (imported_modules, used_names, has_dynamic_import) for one file.
    used_names maps each imported project module to the names used from it.
    """

    imported_modules = set()
    used_names = {}
    module_aliases = {}
    has_dynamic_import = False

    def add_usage(target_module, name=None):
        if target_module == module_name:
            return

        imported_modules.add(target_module)
        names = used_names.setdefault(target_module, set())

        if name is not None:
            names.add(name)

    for node in ast.walk(tree):

        if isinstance(node, ast.Import):
            for alias in node.names:
                target_module = find_project_module(alias.name, modules)

                if target_module is None:
                    continue

                add_usage(target_module)

                if alias.asname:
                    module_aliases[alias.asname] = alias.name
                else:
                    first_part = alias.name.split(".")[0]
                    module_aliases[first_part] = first_part

        elif isinstance(node, ast.ImportFrom):
            base_module = resolve_relative_module(node, package_name)

            if not base_module:
                continue

            for alias in node.names:
                if alias.name == ALL_NAMES:
                    if base_module in modules:
                        add_usage(base_module, ALL_NAMES)
                    continue

                submodule = f"{base_module}.{alias.name}"

                if submodule in modules:
                    # "from shop import cart" imports the module shop.cart.
                    add_usage(submodule)
                    module_aliases[alias.asname or alias.name] = submodule

                elif base_module in modules:
                    add_usage(base_module, alias.name)

        elif is_dynamic_import(node):
            has_dynamic_import = True

    # Attribute access through imported modules,
    # e.g. "import shop.cart" followed by "shop.cart.Cart()".
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue

        dotted_name = get_dotted_name(node)

        if dotted_name is None:
            continue

        local_name, _, rest = dotted_name.partition(".")

        if local_name not in module_aliases or not rest:
            continue

        full_name = f"{module_aliases[local_name]}.{rest}"

        target_module = find_project_module(full_name, modules)

        if target_module is None or target_module == module_name:
            continue

        remainder = full_name[len(target_module) + 1:]

        if remainder:
            add_usage(target_module, remainder.split(".")[0])

    return imported_modules, used_names, has_dynamic_import

# ---------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------

def find_cycles(imports):
    # Tarjan's algorithm: every strongly connected component with more
    # than one module (or a module importing itself) is an import cycle.
    index_counter = [0]
    indexes = {}
    low_links = {}
    stack = []
    on_stack = set()
    cycles = []

    def visit(module):
        indexes[module] = index_counter[0]
        low_links[module] = index_counter[0]
        index_counter[0] += 1
        stack.append(module)
        on_stack.add(module)

        for imported in sorted(imports[module]):
            if imported not in indexes:
                visit(imported)
                low_links[module] = min(low_links[module], low_links[imported])
            elif imported in on_stack:
                low_links[module] = min(low_links[module], indexes[imported])

        if low_links[module] == indexes[module]:
            component = []

            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)

                if member == module:
                    break

            if len(component) > 1 or module in imports[module]:
                cycles.append(sorted(component))

    for module in sorted(imports):
        if module not in indexes:
            visit(module)

    return sorted(cycles)

def is_empty_module(tree):
    body = tree.body

    # A module docstring alone is still an empty module.
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
        body = body[1:]

    return not body

def parse_project_file(project_root, relative_path, graph):
    try:
        source_code = read_source_code(Path(project_root) / relative_path)
    except SourceEncodingError as error:
        logger.warning("Cannot read %s: %s", relative_path, error)
        graph.unreadable_files.append(relative_path)
        graph.parse_errors.append(relative_path)
        return None

    try:
        return ast.parse(source_code)
    except SyntaxError as error:
        logger.warning(
            "Cannot parse %s at line %s: %s",
            relative_path,
            error.lineno,
            error.msg
        )
        graph.parse_errors.append(relative_path)
        return None

def add_package_tests(graph):
    """
    Libraries are usually tested through their package, for example
    "import attr; attr.asdict(...)", while the code lives in a private
    module (attr/_funcs.py) that __init__.py re-exports. A test that
    imports a package therefore also tests the modules the package's
    __init__.py imports, also through nested packages. Only __init__.py
    files pass tests on; ordinary modules do not, or almost every module
    would count as tested.
    """

    packages = [
        module for module, path in graph.modules.items()
        if path.endswith("__init__.py")
    ]

    changed = True

    while changed:
        changed = False

        for package in packages:
            tests = graph.tests_for[package]

            if not tests:
                continue

            for imported_module in graph.imports.get(package, set()):
                if not tests <= graph.tests_for[imported_module]:
                    graph.tests_for[imported_module] |= tests
                    changed = True

def build_dependency_graph(project_root, project_files):
    graph = DependencyGraph()
    graph.excluded_files = list(getattr(project_files, "excluded_files", []))

    import_roots = get_import_roots(project_root)

    for relative_path in project_files.source_files:
        module_name = get_module_name(relative_path, import_roots)

        if module_name is None:
            logger.warning("File has no import name: %s", relative_path)
            graph.unnamed_files.append(relative_path)
            continue

        # e.g. "app.py" and "src/app.py" both become "app".
        # The first one is kept and the conflict is reported.
        if module_name in graph.modules:
            logger.warning(
                "Module name %s is used by both %s and %s.",
                module_name,
                graph.modules[module_name],
                relative_path
            )
            graph.duplicate_modules.append(relative_path)
            continue

        graph.modules[module_name] = relative_path

    for module_name in graph.modules:
        graph.imports[module_name] = set()
        graph.dependents[module_name] = set()
        graph.tests_for[module_name] = set()
        graph.used_names[module_name] = set()

    for relative_path in project_files.all_files:
        tree = parse_project_file(project_root, relative_path, graph)

        if tree is None:
            continue

        if relative_path in graph.unnamed_files + graph.duplicate_modules:
            continue

        module_name = get_module_name(relative_path, import_roots) or ""
        package_name = get_package_name(module_name, relative_path)

        if module_name in graph.modules and is_empty_module(tree):
            graph.empty_modules.add(module_name)

        imported_modules, used_names, has_dynamic_import = collect_file_imports(
            tree,
            module_name,
            package_name,
            graph.modules
        )

        if has_dynamic_import:
            graph.dynamic_imports.append(relative_path)

        for imported_module in imported_modules:
            graph.used_names[imported_module].update(
                used_names.get(imported_module, set())
            )

        # Excluded files are not modules of the graph, but the names they
        # use stay protected (recorded above), so a change cannot break them.
        if relative_path in graph.excluded_files:
            continue

        if relative_path in project_files.test_files:
            for imported_module in imported_modules:
                graph.tests_for[imported_module].add(relative_path)
            continue

        graph.imports[module_name] = imported_modules

        for imported_module in imported_modules:
            graph.dependents[imported_module].add(module_name)

    add_package_tests(graph)

    graph.cycles = find_cycles(graph.imports)

    logger.info(
        "Dependency graph built. Modules: %s | Import edges: %s | Cycles: %s",
        len(graph.modules),
        sum(len(targets) for targets in graph.imports.values()),
        len(graph.cycles)
    )

    return graph

# ---------------------------------------------------------------------
# Public API compatibility
# ---------------------------------------------------------------------

def get_function_signature(node):
    return f"{node.name}({ast.unparse(node.args)})"

def get_class_signature(node):
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if item.name == "__init__":
                return f"class {node.name}({ast.unparse(item.args)})"

    return f"class {node.name}"

def iter_module_level_statements(statements):
    # Definitions inside top-level "if", "try" and "with" blocks are
    # still module-level names, e.g. an import with a fallback:
    #     try:
    #         import ujson as json
    #     except ImportError:
    #         import json
    # Function and class bodies are not entered.
    for node in statements:
        yield node

        if isinstance(node, (ast.If, ast.With, ast.AsyncWith)):
            yield from iter_module_level_statements(node.body)
            yield from iter_module_level_statements(getattr(node, "orelse", []))

        elif isinstance(node, ast.Try):
            yield from iter_module_level_statements(node.body)
            yield from iter_module_level_statements(node.orelse)
            yield from iter_module_level_statements(node.finalbody)

            for handler in node.handlers:
                yield from iter_module_level_statements(handler.body)

def get_assigned_names(target):
    # Handles "A = 1" as well as "A, B = 1, 2" and "[A, B] = values".
    if isinstance(target, ast.Name):
        return [target.id]

    if isinstance(target, (ast.Tuple, ast.List)):
        names = []

        for element in target.elts:
            names.extend(get_assigned_names(element))

        return names

    return []

def extract_public_api(source_code):
    """
    Returns the module-level public names of a module and their signatures.
    Names starting with "_" are private and are not included.
    """

    tree = ast.parse(source_code)
    public_api = {}

    for node in iter_module_level_statements(tree.body):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            public_api[node.name] = get_function_signature(node)

        elif isinstance(node, ast.ClassDef):
            public_api[node.name] = get_class_signature(node)

        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]

            for target in targets:
                for name in get_assigned_names(target):
                    public_api[name] = "variable"

        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            # Imported names can be re-exported and used by other modules.
            for alias in node.names:
                if alias.name == ALL_NAMES:
                    continue

                local_name = alias.asname or alias.name.split(".")[0]
                public_api[local_name] = "import"

    return {
        name: signature
        for name, signature in public_api.items()
        if not name.startswith("_")
    }

def find_api_breaks(original_code, candidate_code, used_names):
    """
    Returns a list of problems for names that other project files use
    but that the candidate code removes or changes.
    """

    original_api = extract_public_api(original_code)
    candidate_api = extract_public_api(candidate_code)

    if ALL_NAMES in used_names:
        protected_names = set(original_api)
    else:
        protected_names = used_names & set(original_api)

    api_breaks = []

    for name in sorted(protected_names):
        if name not in candidate_api:
            api_breaks.append(f"removed: {name}")

        elif candidate_api[name] != original_api[name]:
            api_breaks.append(
                f"changed: {original_api[name]} -> {candidate_api[name]}"
            )

    return api_breaks
