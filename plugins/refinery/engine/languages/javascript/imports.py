"""The imports between JavaScript and TypeScript files."""

import json
import logging
import posixpath
import re
from pathlib import Path
from core.graph import DependencyGraph
from services.file_manager import read_source_code, resolve_project_path, SourceEncodingError
from languages.javascript.code import ScriptModule, read_script
from languages.javascript.files import SCRIPT_EXTENSIONS

logger = logging.getLogger(__name__)

# "./price.js" may name price.ts: TypeScript imports the compiled file.
COMPILED_EXTENSIONS = {
    ".js": (".ts", ".tsx"), ".jsx": (".tsx",), ".mjs": (".mts",), ".cjs": (".cts",)
}
# Settings of a tool, e.g. vite.config.ts or jest.config.js.
TOOL_CONFIG_NAME = re.compile(r"\.config\.[cm]?[jt]s$")
TYPE_CONFIG_NAMES = ("tsconfig.json", "jsconfig.json")
# A string, or a comment outside of one.
JSON_WITH_COMMENTS = re.compile(r'("(?:\\.|[^"\\])*+")|//[^\n]*+|/\*.*?\*/', re.DOTALL)
TRAILING_COMMA = re.compile(r'("(?:\\.|[^"\\])*+")|,(?=\s*+[}\]])')

# ---------------------------------------------------------------------
# Import paths
# ---------------------------------------------------------------------

def read_json_with_comments(path):
    text = path.read_text(encoding="utf-8-sig")
    text = JSON_WITH_COMMENTS.sub(lambda match: match.group(1) or " ", text)
    text = TRAILING_COMMA.sub(lambda match: match.group(1) or "", text)
    data = json.loads(text)

    return data if isinstance(data, dict) else {}

def read_path_aliases(project_root, relative_path, seen=None):
    """
    The import aliases of a tsconfig.json or jsconfig.json, for example
    [("@/", "", ["src/"], "")] for "@/*": ["src/*"]: the text before and
    after the "*", and the folders that replace it.
    """

    seen = set() if seen is None else seen

    if relative_path in seen or len(seen) > 20:
        return []

    seen.add(relative_path)

    try:
        config = read_json_with_comments(resolve_project_path(project_root, relative_path))
    except (OSError, ValueError) as error:
        logger.warning("Import aliases not read from %s: %s", relative_path, error)
        return []

    folder = posixpath.dirname(relative_path)
    options = config.get("compilerOptions")
    options = options if isinstance(options, dict) else {}
    base = options.get("baseUrl")
    base_folder = join_path(folder, base) if isinstance(base, str) else folder
    aliases = []

    for pattern, targets in (options.get("paths") or {}).items() if isinstance(options.get("paths"), dict) else ():
        before, _, after = pattern.partition("*")
        targets = [join_path(base_folder, target) for target in targets if isinstance(target, str)]
        aliases.append((before, after, "*" in pattern, [target for target in targets if target is not None]))

    # With baseUrl, "lib/price" also names a file in that folder.
    if isinstance(base, str) and base_folder is not None:
        aliases.append(("", "", True, [posixpath.join(base_folder, "*")]))

    extends = config.get("extends")
    others = [extends] if isinstance(extends, str) else extends if isinstance(extends, list) else []
    references = config.get("references")
    others += [
        reference.get("path") for reference in (references if isinstance(references, list) else [])
        if isinstance(reference, dict)
    ]

    for other in others:
        path = find_type_config(project_root, folder, other)

        if path is not None:
            aliases += read_path_aliases(project_root, path, seen)

    return aliases

def find_type_config(project_root, folder, name):
    """The config file another one names; None for one from a package."""

    if not isinstance(name, str) or not name.startswith("."):
        return None

    path = join_path(folder, name)

    for candidate in (path, f"{path}.json", f"{path}/tsconfig.json") if path is not None else ():
        if (Path(project_root) / candidate).is_file():
            return candidate

    return None

def join_path(folder, relative):
    """The path relative to the project root, or None outside of it."""

    path = posixpath.normpath(posixpath.join(folder, relative))

    return None if path.startswith(("../", "/")) or path == ".." or ":" in path else path

def find_file(path, files):
    """The file an import path means: with its extension, without it, or a folder's index."""

    if path is None:
        return None

    if path in files:
        return path

    stem, extension = posixpath.splitext(path)
    candidates = [stem + other for other in COMPILED_EXTENSIONS.get(extension, ())]
    candidates += [path + other for other in SCRIPT_EXTENSIONS]
    candidates += [posixpath.normpath(posixpath.join(path, f"index{other}")) for other in SCRIPT_EXTENSIONS]

    return next((candidate for candidate in candidates if candidate in files), None)

def resolve_import(specifier, importer, files, aliases):
    """The project file an import loads, or None for a package or another kind of file."""

    # Bundlers allow "./logo.svg?url".
    specifier = specifier.split("?", 1)[0]

    if specifier.startswith("."):
        return find_file(join_path(posixpath.dirname(importer), specifier), files)

    for before, after, has_star, targets in aliases:
        if has_star:
            if not specifier.startswith(before) or not specifier.endswith(after):
                continue
            middle = specifier[len(before):len(specifier) - len(after)]
        elif specifier == before:
            middle = ""
        else:
            continue

        for target in targets:
            found = find_file(join_path("", target.replace("*", middle)), files)

            if found is not None:
                return found

    return None

# ---------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------

class ExportFinder:
    """Finds the files whose code stands behind an imported name."""

    def __init__(self, scripts, resolve):
        self.scripts = scripts
        self.resolve = resolve

    def provides(self, path, name, seen=()):
        if path in seen or path not in self.scripts:
            return False

        if name in self.scripts[path].exports:
            return True

        return any(
            exported == "*" and self.provides(self.resolve(specifier, path), name, (*seen, path))
            for exported, _, specifier in self.scripts[path].reexports
        )

    def find(self, path, name, seen=None):
        """
        (file, name) pairs. An index file that only passes a name on is
        followed to the file that defines it, so a test that imports from
        "../src" counts as a test of that file.
        """

        seen = set() if seen is None else seen

        if (path, name) in seen or path not in self.scripts:
            return set()

        seen.add((path, name))
        found = {(path, name)}

        for exported, original, specifier in self.scripts[path].reexports:
            target = self.resolve(specifier, path)

            if target is None:
                continue

            if exported == "*":
                if name == "*" or self.provides(target, name):
                    found |= self.find(target, name, seen)
            elif name in (exported, "*"):
                found |= self.find(target, original, seen)

        return found

def build_script_context(project_root, path, graph):
    """What Claude is told about the files around the one it fixes."""

    lines = ["Project files this file imports:"]

    for imported in sorted(graph.imports[path]):
        exports = read_exports(project_root, imported)
        lines.append(f"- {imported}: {'; '.join(exports) or 'no exported names'}")

    if len(lines) == 1:
        lines.append("- none")

    users = sorted(graph.dependents[path]) + sorted(graph.tests_for[path])
    names = sorted(graph.used_names[path])

    return "\n".join([
        *lines,
        "Files that use this file: " + (", ".join(users) or "none"),
        "Names they use (\"*\" means all): " + (", ".join(names) or "none"),
        "Exports of this file (keep every one, with exactly the same signature): "
        + ("; ".join(read_exports(project_root, path)) or "none")
    ])

def read_exports(project_root, path):
    try:
        exports = read_script(read_source_code(resolve_project_path(project_root, path)), path).exports
    except (SyntaxError, SourceEncodingError, OSError):
        return []

    return [f"{name}: {signature}" for name, signature in exports.items()]

def read_scripts(project_root, paths, graph):
    scripts = {}

    for path in paths:
        try:
            scripts[path] = read_script(read_source_code(resolve_project_path(project_root, path)), path)
        except (SourceEncodingError, OSError) as error:
            logger.warning("File cannot be read: %s (%s)", path, error)
            graph.parse_errors.append(path)
            graph.unreadable_files.append(path)
        except SyntaxError:
            logger.warning("File could not be parsed: %s", path)
            graph.parse_errors.append(path)

    return scripts

def find_alias_configs(project_root, path):
    """The tsconfig.json or jsconfig.json files of the folders above a file, nearest first."""

    folder = posixpath.dirname(path)

    while True:
        found = next((
            candidate for candidate in (posixpath.join(folder, name) for name in TYPE_CONFIG_NAMES)
            if (Path(project_root) / candidate).is_file()
        ), None)

        if found is not None:
            yield found

        if not folder:
            return

        folder = posixpath.dirname(folder)

def read_script_graph(project_root, project_files):
    graph = DependencyGraph.for_files(project_files.source_files, excluded_files=list(project_files.excluded_files))
    files = set(project_files.all_files)
    folder_aliases = {}
    scripts = read_scripts(project_root, project_files.all_files, graph)
    tests = set(project_files.test_files)

    def resolve(specifier, importer):
        folder = posixpath.dirname(importer)

        # A project can hold several packages, each with its own aliases.
        if folder not in folder_aliases:
            folder_aliases[folder] = [
                alias for config in find_alias_configs(project_root, importer)
                for alias in read_path_aliases(project_root, config)
            ]

        return resolve_import(specifier, importer, files, folder_aliases[folder])

    finder = ExportFinder(scripts, resolve)

    for path, script in scripts.items():
        if script.has_dynamic_import:
            graph.dynamic_imports.append(path)

        mocked = {resolve(specifier, path) for specifier in script.mocked}

        for item in script.imports:
            target = resolve(item.specifier, path)

            if target is None or target == path:
                continue

            origins = {(target, None)}.union(*(finder.find(target, name) for name in item.names))

            for origin, name in origins:
                if origin not in graph.files or origin == path:
                    continue

                if name is not None:
                    graph.used_names[origin].add(name)

                if path in tests:
                    # Types and modules replaced by a mock are not tested.
                    if not item.type_only and origin not in mocked and target not in mocked:
                        graph.tests_for[origin].add(path)
                elif path in graph.files and origin == target:
                    graph.imports[path].add(origin)
                    graph.dependents[origin].add(path)

    graph.unknown_links = graph.files & set(graph.parse_errors)
    graph.need_no_tests = {
        path for path, script in scripts.items() if path in graph.files and (
            TOOL_CONFIG_NAME.search(path) or script == ScriptModule()
            and not read_source_code(resolve_project_path(project_root, path)).strip()
        )
    }

    return graph
