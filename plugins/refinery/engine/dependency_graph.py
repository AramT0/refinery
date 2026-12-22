import ast
import configparser
import keyword
import logging
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from file_manager import read_source_code, SourceEncodingError
from validation import parse_python

logger = logging.getLogger(__name__)

ALL_NAMES = "*"

@dataclass
class DependencyGraph:
    # Module name → relative path, e.g. "shop.cart" → "shop/cart.py"
    modules: dict[str, str] = field(default_factory=dict)

    # Other import name → module name, e.g. "cart" → "shop.cart" when
    # the tests put shop/ on sys.path.
    import_names: dict[str, str] = field(default_factory=dict)

    # Other import name → the folder that must be on sys.path for it
    import_name_roots: dict[str, str] = field(default_factory=dict)

    # Import names of excluded files: not modules of the graph, but they
    # still win over another file's shorter name.
    reserved_names: set[str] = field(default_factory=set)

    # Module name → project modules it imports
    imports: dict[str, set[str]] = field(default_factory=dict)

    # Module name → project modules that import it
    dependents: dict[str, set[str]] = field(default_factory=dict)

    # Module name → test files that import it directly
    tests_for: dict[str, set[str]] = field(default_factory=dict)

    # Module name → names other project files use from it.
    # "*" means a star import uses every public name.
    used_names: dict[str, set[str]] = field(default_factory=dict)

    # Attribute or overridden method name → files that use it, e.g.
    # "total" → {"main.py"} for "cart.total()" (see used_members).
    member_users: dict[str, set[str]] = field(default_factory=dict)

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

    def used_members(self, module_name):
        """
        The attribute names other files use, on any object. Without type
        information nobody can tell whose "total" a file calls, so a
        member of this module's classes counts as used when any other
        file uses its name. Empty when no file imports the module.
        """

        if not (self.used_names[module_name] or self.dependents[module_name] or self.tests_for[module_name]):
            return set()

        own_file = {self.modules[module_name]}

        return {name for name, files in self.member_users.items() if files - own_file}

    def importable_name(self, module_name):
        """
        The name a generated test imports the module by. Usually the
        module name; a path that is no valid import, such as
        apps/order-service/src/shop/price.py, needs a shorter name
        ("shop.price", with its folder on sys.path). None: no name is
        sure to load this file.
        """

        if is_valid_import_name(module_name):
            return module_name

        paths = set(self.modules.values())
        names = []

        for name, target in self.import_names.items():
            parts = name.split(".")
            parents = {".".join(parts[:length]) for length in range(1, len(parts))}

            # The project root comes first on sys.path: a package or an
            # excluded file with the same name there would be loaded instead.
            is_shadowed = name in self.reserved_names or parents & (self.modules.keys() | self.reserved_names)

            if target == module_name and is_valid_import_name(name) and not is_shadowed:
                # A folder that is a package itself is no import root.
                is_package = f"{self.import_name_roots[name]}/__init__.py" in paths
                names.append((is_package, len(parts), name))

        return min(names)[2] if names else None

    def generated_test_roots(self):
        """The folders generated tests need on sys.path besides the project root and src/."""

        names = {self.importable_name(module) for module in self.modules}

        return sorted({self.import_name_roots[name] for name in names if name in self.import_name_roots})

    def untested_modules(self):
        return sorted(
            module for module in self.modules
            if not self.tests_for[module] and module not in self.empty_modules
        )

# ---------------------------------------------------------------------
# Module names
# ---------------------------------------------------------------------

def is_valid_import_name(name):
    return all(part.isidentifier() and not keyword.iskeyword(part) for part in name.split("."))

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
        root_parts = PurePosixPath(import_root).parts if import_root else ()

        if path.parts[:len(root_parts)] != root_parts or len(path.parts) == len(root_parts):
            continue

        parts = list(path.parts[len(root_parts):])
        parts[-1] = path.stem

        if parts[-1] == "__init__":
            parts = parts[:-1]

        # "src/__init__.py" makes "src" a package itself,
        # so the next import root is tried.
        if not parts:
            continue

        return ".".join(parts)

    return None

# ---------------------------------------------------------------------
# Other import names
# ---------------------------------------------------------------------

# Files that mark the folder pytest and Python tools run from.
PROJECT_MARKERS = ("pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg", "setup.py")

def is_inside_project(relative_root):
    path = PurePosixPath(relative_root)
    return not path.is_absolute() and ".." not in path.parts and ":" not in relative_root

def join_root(base, entry):
    """A pythonpath entry relative to its config folder, as a project-relative root."""

    entry = entry.strip().replace("\\", "/").strip("/")
    joined = PurePosixPath(base, entry).as_posix() if base else entry
    joined = "" if joined in (".", "") else joined.removeprefix("./")
    # "a/./b" and "a/." normalize to "a/b" and "a".
    joined = "/".join(part for part in joined.split("/") if part != ".")

    return joined if is_inside_project(joined) else None

def read_ini_pythonpath(path, section):
    parser = configparser.ConfigParser(interpolation=None)

    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError) as error:
        logger.debug("Cannot read %s: %s", path, error)
        return []

    if not parser.has_option(section, "pythonpath"):
        return []

    return parser.get(section, "pythonpath").split()

def read_toml_pythonpath(path):
    try:
        with open(path, "rb") as file:
            data = tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        logger.debug("Cannot read %s: %s", path, error)
        return []

    # Valid TOML may still have the wrong shape, e.g. "pytest = false".
    tool_settings = data.get("tool", {})
    pytest_settings = tool_settings.get("pytest", {}) if isinstance(tool_settings, dict) else None

    if not isinstance(pytest_settings, dict):
        name = "tool.pytest" if isinstance(tool_settings, dict) else "tool"
        logger.warning("Ignoring the pytest settings in %s: [%s] must be a table.", path, name)
        return []

    # "[tool.pytest.ini_options]", or "[tool.pytest]" since pytest 9.
    for settings in (pytest_settings.get("ini_options", {}), pytest_settings):
        value = settings.get("pythonpath") if isinstance(settings, dict) else None

        if isinstance(value, str):
            return value.split()

        if isinstance(value, list):
            return [entry for entry in value if isinstance(entry, str)]

    return []

def read_pytest_pythonpath(folder):
    """The pythonpath entries of the pytest configuration in one folder."""

    entries = []
    entries += read_ini_pythonpath(folder / "pytest.ini", "pytest")
    entries += read_toml_pythonpath(folder / "pyproject.toml")
    entries += read_ini_pythonpath(folder / "tox.ini", "pytest")
    entries += read_ini_pythonpath(folder / "setup.cfg", "tool:pytest")

    return entries

def get_parent_folders(relative_path):
    # "a/b/c.py" → ["a/b", "a", ""]
    parents = [parent.as_posix() for parent in PurePosixPath(relative_path).parents]
    return ["" if parent == "." else parent for parent in parents]

def get_test_base_folder(root_path, relative_path):
    """
    pytest puts the first folder above a test file that is not a package
    on sys.path, so the test can import the modules next to it.
    """

    for folder in get_parent_folders(relative_path):
        if not (root_path / folder / "__init__.py").is_file():
            return folder

    return ""

def get_extra_import_roots(project_root, project_files):
    """
    Folders, besides the project root and src/, that are on sys.path when
    the project's tests run: the pytest pythonpath setting (also of nested
    projects such as examples/app/pyproject.toml), their src/ folders and
    the folder of each test file.
    """

    root_path = Path(project_root)
    roots = []

    folders = {
        folder
        for relative_path in project_files.all_files
        for folder in get_parent_folders(relative_path)
    }

    for folder in sorted(folders):
        if folder and not any((root_path / folder / marker).is_file() for marker in PROJECT_MARKERS):
            continue

        if folder:
            roots.append(folder)

        if folder and (root_path / folder / "src").is_dir():
            roots.append(f"{folder}/src")

        for entry in read_pytest_pythonpath(root_path / folder):
            root = join_root(folder, entry)

            if root is not None:
                roots.append(root)

    for relative_path in project_files.test_files:
        roots.append(get_test_base_folder(root_path, relative_path))

    return list(dict.fromkeys(roots))

def add_import_names(graph, import_roots):
    """
    Records the other names a module is imported by, for example "sandbox"
    for plugins/refinery/engine/sandbox.py when pytest's pythonpath lists
    plugins/refinery/engine. A name two files could have is left out.
    """

    candidates = {}
    roots = {}

    for module_name, relative_path in graph.modules.items():
        for import_root in import_roots:
            name = get_module_name(relative_path, [import_root])

            if name and name not in graph.modules:
                candidates.setdefault(name, set()).add(module_name)
                roots[name] = import_root

    for name, module_names in candidates.items():
        if len(module_names) == 1:
            graph.import_names[name] = next(iter(module_names))
            graph.import_name_roots[name] = roots[name]
        else:
            logger.debug("Import name %s is ambiguous: %s", name, sorted(module_names))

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

class ImportScope:
    """
    The import aliases of one module, function or class body. Two
    functions can use the same alias for different modules.
    """

    def __init__(self, parent=None, is_class=False):
        self.parent = parent
        self.is_class = is_class
        self.module_scope = parent.module_scope if parent else self
        # Alias → full names. More than one when the same scope binds the
        # alias again, e.g. in an if/else: each of them may be the target.
        self.aliases = {}
        self.global_names = set()
        self.nonlocal_names = set()

    def bind(self, alias, full_name):
        if alias in self.global_names:
            scopes = [self.module_scope]
        elif alias in self.nonlocal_names:
            # Which enclosing function owns the name is not worked out:
            # binding it in all of them only protects more.
            scopes = [self]
            scope = self.parent

            while scope is not self.module_scope:
                scopes.append(scope)
                scope = scope.parent
        else:
            scopes = [self]

        for scope in scopes:
            scope.aliases.setdefault(alias, set()).add(full_name)

    def lookup(self, alias):
        if alias in self.global_names:
            return self.module_scope.aliases.get(alias, set())

        if alias in self.aliases:
            return self.aliases[alias]

        # Functions do not see the names of the class around them.
        scope = self.parent

        while scope is not None and (scope.is_class or alias not in scope.aliases):
            scope = scope.parent

        return scope.aliases[alias] if scope else set()

def walk_with_scopes(tree):
    """Yields (node, scope) for every node. Not recursive, so deep code is safe."""

    pending = [(tree, ImportScope())]

    while pending:
        node, scope = pending.pop()

        yield node, scope

        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # Decorators, defaults, annotations and base classes are
            # evaluated outside the body.
            inner = ImportScope(scope, isinstance(node, ast.ClassDef))
            body = {id(statement) for statement in node.body}

            pending.extend(
                (child, inner if id(child) in body else scope)
                for child in ast.iter_child_nodes(node)
            )
        else:
            pending.extend((child, scope) for child in ast.iter_child_nodes(node))

def collect_member_names(tree):
    """
    The attribute names a file uses ("cart.total", getattr(cart, "total"))
    and the methods its subclasses define, which may override a method
    another file calls.
    """

    names = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            names.add(node.attr)

        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in {"getattr", "hasattr", "setattr", "delattr"} and len(node.args) > 1:
                name = node.args[1]

                if isinstance(name, ast.Constant) and isinstance(name.value, str):
                    names.add(name.value)

        elif isinstance(node, ast.ClassDef) and node.bases:
            names.update(
                item.name for item in node.body
                if isinstance(item, FUNCTION_TYPES) and not is_special_name(item.name)
            )

    return names

def collect_file_imports(tree, module_name, package_name, modules, import_names=None):
    """
    Returns (imported_modules, used_names, has_dynamic_import) for one file.
    used_names maps each imported project module to the names used from it.
    import_names maps other names of a module to its module name.
    """

    # Every name a module can be imported by → its module name
    modules = {**(import_names or {}), **{name: name for name in modules}}

    imported_modules = set()
    used_names = {}
    has_dynamic_import = False
    scoped_nodes = list(walk_with_scopes(tree))

    # A "global" statement counts for its whole function, so these are
    # known before the first import is bound.
    for node, scope in scoped_nodes:
        if isinstance(node, ast.Global):
            scope.global_names.update(node.names)
        elif isinstance(node, ast.Nonlocal):
            scope.nonlocal_names.update(node.names)

    def add_usage(target_name, name=None):
        target_module = modules[target_name]

        if target_module == module_name:
            return

        imported_modules.add(target_module)
        names = used_names.setdefault(target_module, set())

        if name is not None:
            names.add(name)

    for node, scope in scoped_nodes:

        if isinstance(node, ast.Import):
            for alias in node.names:
                target_module = find_project_module(alias.name, modules)

                if target_module is None:
                    continue

                add_usage(target_module)

                if alias.asname:
                    scope.bind(alias.asname, alias.name)
                else:
                    first_part = alias.name.split(".")[0]
                    scope.bind(first_part, first_part)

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
                    scope.bind(alias.asname or alias.name, submodule)

                elif base_module in modules:
                    add_usage(base_module, alias.name)

        elif is_dynamic_import(node):
            has_dynamic_import = True

    # Attribute access through imported modules,
    # e.g. "import shop.cart" followed by "shop.cart.Cart()".
    for node, scope in scoped_nodes:
        if not isinstance(node, ast.Attribute):
            continue

        dotted_name = get_dotted_name(node)

        if dotted_name is None:
            continue

        local_name, _, rest = dotted_name.partition(".")

        for imported_name in scope.lookup(local_name):
            full_name = f"{imported_name}.{rest}"
            target_module = find_project_module(full_name, modules)

            if target_module is None or modules[target_module] == module_name:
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
    # It keeps its own stack instead of calling itself, because a long
    # import chain would exceed Python's recursion limit.
    indexes = {}
    low_links = {}
    stack = []
    on_stack = set()
    cycles = []

    def enter(module):
        indexes[module] = low_links[module] = len(indexes)
        stack.append(module)
        on_stack.add(module)
        visits.append((module, iter(sorted(imports[module]))))

    def close_component(module):
        component = []

        while not component or component[-1] != module:
            member = stack.pop()
            on_stack.remove(member)
            component.append(member)

        if len(component) > 1 or module in imports[module]:
            cycles.append(sorted(component))

    for start in sorted(imports):
        if start in indexes:
            continue

        visits = []
        enter(start)

        while visits:
            module, remaining = visits[-1]
            imported = next(remaining, None)

            if imported is None:
                visits.pop()

                if low_links[module] == indexes[module]:
                    close_component(module)

                if visits:
                    importer = visits[-1][0]
                    low_links[importer] = min(low_links[importer], low_links[module])

            elif imported not in indexes:
                enter(imported)

            elif imported in on_stack:
                low_links[module] = min(low_links[module], indexes[imported])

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
        return parse_python(source_code)
    except SyntaxError as error:
        logger.warning(
            "Cannot parse %s at line %s: %s",
            relative_path,
            error.lineno,
            error.msg
        )
        graph.parse_errors.append(relative_path)

    try:
        # Python cannot compile the file, but when its structure can be
        # read, the names it uses from other files stay protected.
        return ast.parse(source_code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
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

    add_import_names(graph, get_extra_import_roots(project_root, project_files))
    graph.reserved_names = {
        name for name in (get_module_name(path, import_roots) for path in graph.excluded_files) if name
    }

    for module_name in graph.modules:
        graph.imports[module_name] = set()
        graph.dependents[module_name] = set()
        graph.tests_for[module_name] = set()
        graph.used_names[module_name] = set()

    for relative_path in project_files.all_files:
        tree = parse_project_file(project_root, relative_path, graph)

        if tree is None:
            continue

        for name in collect_member_names(tree):
            graph.member_users.setdefault(name, set()).add(relative_path)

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
            graph.modules,
            graph.import_names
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

FUNCTION_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)

# Decorators that change how callers use a function.
CALL_DECORATORS = {"staticmethod", "classmethod", "contextmanager", "asynccontextmanager"}
PROPERTY_DECORATORS = {"property", "cached_property"}

PROPERTY = "property"
SETTABLE_PROPERTY = "settable property"
ATTRIBUTE = "attribute"

# What can be read and written: a member may gain abilities, not lose them.
MEMBER_ABILITIES = {PROPERTY: 0, SETTABLE_PROPERTY: 1, ATTRIBUTE: 1}

def is_special_name(name):
    return name.startswith("__") and name.endswith("__")

def get_decorator_names(node):
    # "@functools.wraps(f)" → "wraps"
    names = []

    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        names.append(target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", ""))

    return names

def get_function_signature(node):
    # "async" and some decorators are part of it: they change the call.
    prefix = "".join(f"@{name} " for name in get_decorator_names(node) if name in CALL_DECORATORS)

    if isinstance(node, ast.AsyncFunctionDef):
        prefix += "async "

    return f"{prefix}{node.name}({ast.unparse(node.args)})"

def get_dataclass_fields(node):
    """The arguments of the __init__ that @dataclass generates, e.g. ["name", "price=..."]."""

    fields = []

    for item in node.body:
        if not isinstance(item, ast.AnnAssign) or not isinstance(item.target, ast.Name):
            continue

        if "ClassVar" in ast.unparse(item.annotation):
            continue

        has_default = item.value is not None

        if isinstance(item.value, ast.Call) and ast.unparse(item.value.func).split(".")[-1] == "field":
            options = {option.arg: option.value for option in item.value.keywords}

            if isinstance(options.get("init"), ast.Constant) and options["init"].value is False:
                continue

            has_default = "default" in options or "default_factory" in options

        fields.append(item.target.id + ("=..." if has_default else ""))

    return fields

def get_class_signature(node):
    for item in node.body:
        if isinstance(item, FUNCTION_TYPES):
            if item.name == "__init__":
                return f"class {node.name}({ast.unparse(item.args)})"

    if "dataclass" in get_decorator_names(node):
        return f"class {node.name}({', '.join(get_dataclass_fields(node))})"

    return f"class {node.name}"

def get_instance_attributes(function):
    # The names set as "self.name = ..." in a method.
    arguments = function.args.posonlyargs + function.args.args

    if not arguments or "staticmethod" in get_decorator_names(function):
        return set()

    return {
        node.attr for node in ast.walk(function)
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)
        and isinstance(node.value, ast.Name) and node.value.id == arguments[0].arg
    }

def get_class_members(node, classes, seen=()):
    """
    Returns (members, outside_bases) of a class. members maps a name to a
    signature, PROPERTY, SETTABLE_PROPERTY or ATTRIBUTE. Base classes
    of the same file are followed, so a method may move into one of them;
    the others are listed in outside_bases.
    """

    members = {}
    outside_bases = set()

    for base in reversed(node.bases):
        name = ast.unparse(base)

        if name in classes and name != node.name and name not in seen:
            base_members, base_outside = get_class_members(classes[name], classes, (*seen, node.name))
            members.update(base_members)
            outside_bases |= base_outside

        # "class Cart(object)" and "Generic[T]" have shorter modern forms.
        elif name != "object" and name.split("[")[0].split(".")[-1] != "Generic":
            outside_bases.add(name)

    instance_attributes = set()

    for item in iter_module_level_statements(node.body):
        if isinstance(item, FUNCTION_TYPES):
            decorators = get_decorator_names(item)
            instance_attributes |= get_instance_attributes(item)

            if "setter" in decorators:
                members[item.name] = SETTABLE_PROPERTY
            elif "deleter" in decorators or "getter" in decorators:
                members.setdefault(item.name, PROPERTY)
            elif PROPERTY_DECORATORS & set(decorators):
                members[item.name] = PROPERTY
            else:
                members[item.name] = get_function_signature(item)

        elif isinstance(item, ast.ClassDef):
            members[item.name] = f"class {item.name}"

        elif isinstance(item, (ast.Assign, ast.AnnAssign)):
            for target in item.targets if isinstance(item, ast.Assign) else [item.target]:
                members.update(dict.fromkeys(get_assigned_names(target), ATTRIBUTE))

    for name in instance_attributes:
        members.setdefault(name, ATTRIBUTE)

    return members, outside_bases

def get_module_classes(source_code):
    return {
        node.name: node
        for node in iter_module_level_statements(ast.parse(source_code).body)
        if isinstance(node, ast.ClassDef)
    }

def get_protected_members(source_code, used_members):
    """The class members that other files may use, for the prompt, e.g. ["Cart.total(self)"]."""

    classes = get_module_classes(source_code)
    protected = []

    for class_name, node in sorted(classes.items()):
        members, _ = get_class_members(node, classes)

        for name in sorted(members.keys() & used_members):
            signature = members[name]
            shown = f"{name} ({signature})" if signature in MEMBER_ABILITIES else signature
            protected.append(f"{class_name}: {shown}")

    return protected

def is_compatible_member(original, candidate):
    if original in MEMBER_ABILITIES and candidate in MEMBER_ABILITIES:
        return MEMBER_ABILITIES[candidate] >= MEMBER_ABILITIES[original]

    return original == candidate

def find_member_breaks(original_code, candidate_code, protected_names, used_members):
    """
    Like find_api_breaks, for the members of classes: methods, properties
    and attributes. Special methods such as __len__ are used without
    their name ("len(cart)"), so a class that other files use keeps them
    all, and its base classes too.
    """

    original_classes = get_module_classes(original_code)
    candidate_classes = get_module_classes(candidate_code)
    breaks = []

    for class_name in sorted(original_classes.keys() & candidate_classes.keys()):
        members, bases = get_class_members(original_classes[class_name], original_classes)
        new_members, new_bases = get_class_members(candidate_classes[class_name], candidate_classes)
        is_used = class_name in protected_names

        if is_used:
            breaks.extend(f"removed base class of {class_name}: {base}" for base in sorted(bases - new_bases))

        for name, signature in sorted(members.items()):
            is_special_method = is_special_name(name) and signature not in MEMBER_ABILITIES

            if name not in used_members and not (is_used and is_special_method):
                continue

            if name not in new_members:
                breaks.append(f"removed: {class_name}.{name}")

            elif not is_compatible_member(signature, new_members[name]):
                breaks.append(f"changed in {class_name}: {name}: {signature} -> {new_members[name]}")

    return breaks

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
        if isinstance(node, FUNCTION_TYPES):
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

def find_api_breaks(original_code, candidate_code, used_names, used_members=frozenset()):
    """
    Returns a list of problems for names that other project files use
    but that the candidate code removes or changes. used_members: the
    attribute names other files use (see DependencyGraph.used_members).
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

    return api_breaks + find_member_breaks(original_code, candidate_code, protected_names, used_members)
