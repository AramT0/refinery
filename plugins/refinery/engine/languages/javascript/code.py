"""
Reads JavaScript and TypeScript source code with tree-sitter: syntax,
comments, imports and the names a file exports. Nothing is ever run.

tree-sitter knows the syntax only, no types. What it cannot see is left
to the TypeScript compiler and the tests in the sandbox.
"""

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Parser
from services.file_manager import split_lines

JAVASCRIPT = Language(tree_sitter_javascript.language())
TYPESCRIPT = Language(tree_sitter_typescript.language_typescript())
TSX = Language(tree_sitter_typescript.language_tsx())

GRAMMARS = {".ts": TYPESCRIPT, ".mts": TYPESCRIPT, ".cts": TYPESCRIPT, ".tsx": TSX}

FUNCTIONS = {
    "function_declaration", "generator_function_declaration", "function_signature",
    "function_expression", "generator_function", "arrow_function",
    "method_definition", "method_signature", "abstract_method_signature"
}
CLASSES = {"class_declaration", "abstract_class_declaration", "class"}
VARIABLES = {"lexical_declaration", "variable_declaration"}
# Types are compared as a whole: every part of them is their API.
TYPES = {"interface_declaration", "type_alias_declaration", "enum_declaration"}
# "namespace X { }" and "declare module X { }".
NAMESPACES = {"internal_module", "module"}
FIELDS = {"field_definition", "public_field_definition", "property_signature"}
# "(x)", "x as T" and "x satisfies T" have the value of x.
WRAPPERS = {"parenthesized_expression", "as_expression", "satisfies_expression"}

MOCK_CALLS = {
    "jest.mock", "jest.doMock", "jest.unstable_mockModule", "jest.setMock", "vi.mock", "vi.doMock"
}
# A mock that still loads the real module does not replace all of it.
REAL_MODULE = re.compile(r"\b(importActual|importOriginal|requireActual)\b")

@dataclass(frozen=True)
class Signature:
    """type is kept apart: adding one where there was none breaks nobody."""

    text: str
    type: str | None = None

    def accepts(self, other):
        return self.text == other.text and self.type in (None, other.type)

    def __str__(self):
        return self.text + (f": {self.type}" if self.type else "")

@dataclass(frozen=True)
class ScriptImport:
    specifier: str
    # The names taken from the module: "default" for the default import,
    # "*" for all of them. Empty: imported only for its side effects.
    names: frozenset = frozenset()
    # "import type" is gone at run time.
    type_only: bool = False

@dataclass
class ScriptModule:
    # Exported name → signature. Members of exported classes and objects
    # are listed too, as "Cart.total".
    exports: dict[str, Signature] = field(default_factory=dict)
    # (exported name, name in the other module, specifier); "*" for all
    reexports: list[tuple[str, str, str]] = field(default_factory=list)
    imports: list[ScriptImport] = field(default_factory=list)
    # Modules a test file replaces by a mock: it does not test them.
    mocked: set[str] = field(default_factory=set)
    has_dynamic_import: bool = False

# ---------------------------------------------------------------------
# Syntax tree
# ---------------------------------------------------------------------

def parse(source_code, path):
    grammar = GRAMMARS.get(PurePosixPath(path).suffix, JAVASCRIPT)

    # A parser per call: files are checked in several threads at once.
    return Parser(grammar).parse(source_code.encode("utf-8", "replace")).root_node

def is_valid_script(source_code, path):
    return not parse(source_code, path).has_error

def text_of(node):
    return node.text.decode("utf-8", "replace")

def walk(root):
    # A loop, not recursion: long expressions nest thousands deep.
    stack = [root]

    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))

def normalized(node):
    """The code of a node without comments, layout and readonly markers."""

    tokens = []
    stack = [node]

    while stack:
        current = stack.pop()

        if current.type in ("comment", "readonly", ";"):
            continue

        if current.type == "generic_type" and text_of(current.child_by_field_name("name")) == "Readonly":
            # "Readonly<Props>" accepts the same values as "Props".
            arguments = current.child_by_field_name("type_arguments")
            stack.extend(reversed(arguments.named_children))
        elif current.children and current.type != "string":
            stack.extend(reversed(current.children))
        else:
            token = text_of(current)

            if token in (")", "]", "}", ">") and tokens and tokens[-1] == ",":
                tokens.pop()

            tokens.append(token)

    return " ".join(tokens)

def string_value(node):
    """The text of a plain string or a template without parts, else None."""

    if node is None or node.type not in ("string", "template_string"):
        return None

    if any(child.type == "template_substitution" for child in node.children):
        return None

    return text_of(node)[1:-1]

# ---------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------

def get_script_comments(source_code, path):
    """(line, text) of every comment in the code."""

    return [
        (node.start_point[0] + 1, text_of(node).strip())
        for node in walk(parse(source_code, path))
        if node.type in ("comment", "hash_bang_line", "html_comment")
    ]

def get_script_header_end(source_code, path):
    """The line of the first code: comments above it are the file's header."""

    for node in parse(source_code, path).children:
        if node.type not in ("comment", "hash_bang_line", "html_comment"):
            return node.start_point[0] + 1

    return len(split_lines(source_code)) + 1

def get_script_comment_block(source_code, line, path):
    """
    The lines on which the run of comments around line starts, e.g. one
    block of commented-out code. Comments next to code are no part of it.
    """

    lines = split_lines(source_code)
    blocks = [
        (node.start_point[0] + 1, node.end_point[0] + 1)
        for node in walk(parse(source_code, path))
        if node.type == "comment" and not lines[node.start_point[0]].encode()[:node.start_point[1]].strip()
    ]
    current = []

    for start, end in blocks:
        if current and start > current[-1][1] + 1:
            if current[0][0] <= line <= current[-1][1]:
                break
            current = []

        current.append((start, end))

    if current and current[0][0] <= line <= current[-1][1]:
        return {start for start, _ in current}

    return set()

# ---------------------------------------------------------------------
# Signatures
# ---------------------------------------------------------------------

def get_type(node, name="type"):
    annotation = node.child_by_field_name(name)

    return normalized(annotation).removeprefix(": ") if annotation is not None else None

def get_function_signature(node):
    markers = {child.type for child in node.children}
    kind = "arrow" if node.type == "arrow_function" else "function"

    if "async" in markers:
        kind = f"async {kind}"

    if "*" in markers or node.type in ("generator_function", "generator_function_declaration"):
        kind += "*"

    # "x => x" has one parameter without brackets.
    parameters = node.child_by_field_name("parameters") or node.child_by_field_name("parameter")
    text = normalized(parameters) if parameters is not None else "( )"

    if not text.startswith("("):
        text = f"( {text} )"

    generics = node.child_by_field_name("type_parameters")

    return Signature(
        kind + (normalized(generics) if generics is not None else "") + text,
        get_type(node, "return_type")
    )

def is_private(member):
    name = member.child_by_field_name("name") or member.child_by_field_name("property")

    return (
        name is None
        or name.type == "private_property_identifier"
        or any(child.type == "accessibility_modifier" and text_of(child) == "private" for child in member.children)
    )

def get_class_signatures(name, node):
    heritage = next((child for child in node.children if child.type == "class_heritage"), None)
    signatures = {name: Signature("class" + (f" {normalized(heritage)}" if heritage is not None else ""))}
    body = node.child_by_field_name("body")

    for member in body.named_children if body is not None else ():
        if member.type not in FUNCTIONS | FIELDS or is_private(member):
            continue

        # "static", "get" and "set" are part of how a member is used.
        markers = [child.type for child in member.children if child.type in ("static", "get", "set")]
        label = member.child_by_field_name("name") or member.child_by_field_name("property")
        key = " ".join([*markers, f"{name}.{normalized(label)}"])

        if member.type in FUNCTIONS:
            signature = get_function_signature(member)
            # Overloads share a name.
            if key in signatures:
                signature = Signature(f"{signatures[key]} & {signature}")
            signatures[key] = signature
        else:
            signatures[key] = Signature("value", get_type(member))

    return signatures

def unwrap(node):
    while node is not None and node.type in WRAPPERS and node.named_children:
        node = node.named_children[0]

    return node

def get_value_signatures(name, node, declared):
    """The signatures of an exported value; declared: the file's own names."""

    node = unwrap(node)

    if node is None:
        return {name: Signature("value")}

    if node.type in FUNCTIONS:
        return {name: get_function_signature(node)}

    if node.type in CLASSES:
        return get_class_signatures(name, node)

    if node.type == "identifier":
        return rename(declared.get(text_of(node), {}), text_of(node), name)

    signatures = {name: Signature("value")}

    if node.type == "object":
        signatures.update(get_object_signatures(name, node, declared))

    return signatures

def get_object_signatures(prefix, node, declared):
    """The members of an object literal, one level deep."""

    signatures = {}

    for member in node.named_children:
        if member.type == "shorthand_property_identifier":
            found = rename(declared.get(text_of(member), {}), text_of(member), text_of(member))
        elif member.type == "pair":
            key = normalized(member.child_by_field_name("key"))
            value = unwrap(member.child_by_field_name("value"))
            # Only functions and names are looked into, not nested objects.
            nested = value is not None and value.type in FUNCTIONS | {"identifier"}
            found = get_value_signatures(key, value, declared) if nested else {key: Signature("value")}
        elif member.type == "method_definition":
            key = normalized(member.child_by_field_name("name"))
            found = {key: get_function_signature(member)}
        elif member.type == "spread_element":
            found = {normalized(member): Signature("value")}
        else:
            continue

        signatures.update({add_prefix(prefix, key): signature for key, signature in found.items()})

    return signatures

def add_prefix(prefix, key):
    if not prefix:
        return key

    # "static Cart.create" → "static shop.Cart.create"
    *markers, name = key.split(" ")

    return " ".join([*markers, f"{prefix}.{name}"])

def rename(signatures, old_name, new_name):
    """The signatures of a declared name under the name it is exported as."""

    if not signatures:
        return {new_name: Signature("value")}

    renamed = {}

    for key, signature in signatures.items():
        *markers, name = key.split(" ")
        renamed[" ".join([*markers, new_name + name[len(old_name):]])] = signature

    return renamed

def get_pattern_names(node):
    """The variables a declaration such as "const { a, b: [c] } = x" makes."""

    return [
        text_of(child) for child in walk(node)
        if child.type in ("identifier", "shorthand_property_identifier_pattern")
    ]

def get_declared_signatures(node, declared, overloads=None):
    """
    name → its signatures, for one declaration statement. declared: the
    file's names, to look up values. overloads: the statements above.
    """

    overloads = overloads or {}

    if node.type in VARIABLES:
        found = {}

        for declarator in node.named_children:
            if declarator.type != "variable_declarator":
                continue

            name = declarator.child_by_field_name("name")

            if name.type != "identifier":
                found.update({text: {text: Signature("value")} for text in get_pattern_names(name)})
                continue

            signatures = get_value_signatures(text_of(name), declarator.child_by_field_name("value"), declared)
            annotation = get_type(declarator)

            if annotation is not None:
                signatures[text_of(name)] = Signature(signatures[text_of(name)].text, annotation)

            found[text_of(name)] = signatures

        return found

    if node.type == "ambient_declaration":
        return {
            name: signatures
            for child in node.named_children
            for name, signatures in get_declared_signatures(child, declared, overloads).items()
        }

    name_node = node.child_by_field_name("name")

    if name_node is None:
        return {}

    name = text_of(name_node)

    if node.type in FUNCTIONS:
        signature = get_function_signature(node)
        earlier = overloads.get(name, {}).get(name)

        # Overloads: every signature of the function counts.
        if earlier is not None:
            signature = Signature(f"{earlier} & {signature}")

        return {name: {name: signature}}

    if node.type in CLASSES:
        return {name: get_class_signatures(name, node)}

    if node.type in TYPES:
        return {name: {name: Signature(normalized(node))}}

    if node.type in NAMESPACES:
        return {name: {name: Signature("value"), **get_namespace_signatures(name, node, declared)}}

    return {name: {name: Signature("value")}}

def get_namespace_signatures(name, node, declared):
    """What a namespace exports, as "Tax.rate"."""

    signatures = {}
    body = node.child_by_field_name("body")

    for statement in body.named_children if body is not None else ():
        declaration = statement.child_by_field_name("declaration") if statement.type == "export_statement" else None

        if declaration is None:
            continue

        for found in get_declared_signatures(declaration, declared).values():
            signatures.update({add_prefix(name, key): signature for key, signature in found.items()})

    return signatures

# ---------------------------------------------------------------------
# Imports and exports
# ---------------------------------------------------------------------

def get_specifiers(clause):
    """(name in the module, name here) for each entry of "{ a, b as c }"."""

    for entry in clause.named_children:
        if entry.type in ("import_specifier", "export_specifier"):
            name = text_of(entry.child_by_field_name("name")).strip("\"'")
            alias = entry.child_by_field_name("alias")
            yield name, text_of(alias).strip("\"'") if alias is not None else name

def get_import_bindings(node):
    """The local name → name in the module of one import statement."""

    clause = next((child for child in node.children if child.type == "import_clause"), None)
    bindings = {}

    for part in clause.named_children if clause is not None else ():
        if part.type == "identifier":
            bindings[text_of(part)] = "default"
        elif part.type == "namespace_import":
            bindings[text_of(part.named_children[-1])] = "*"
        elif part.type == "named_imports":
            bindings.update({alias: name for name, alias in get_specifiers(part)})

    return bindings

def is_type_import(node):
    """True for "import type { A }" and "import { type A }"."""

    if any(child.type == "type" for child in node.children):
        return True

    clause = next((child for child in node.children if child.type == "import_clause"), None)
    parts = clause.named_children if clause is not None else []

    if [part.type for part in parts] != ["named_imports"]:
        return False

    entries = parts[0].named_children

    return bool(entries) and all(any(child.type == "type" for child in entry.children) for entry in entries)

def get_required_names(call):
    """The names "const { a, b: c } = require(...)" takes, or "*"."""

    parent = call.parent

    while parent is not None and parent.type in ("await_expression", *WRAPPERS):
        parent = parent.parent

    if parent is not None and parent.type == "expression_statement":
        return frozenset()

    if parent is not None and parent.type == "member_expression":
        return frozenset({text_of(parent.child_by_field_name("property"))})

    pattern = parent.child_by_field_name("name") if parent is not None and parent.type == "variable_declarator" else None

    if pattern is None or pattern.type != "object_pattern":
        return frozenset({"*"})

    names = set()

    for entry in pattern.named_children:
        if entry.type == "shorthand_property_identifier_pattern":
            names.add(text_of(entry))
        elif entry.type == "pair_pattern":
            names.add(text_of(entry.child_by_field_name("key")))
        elif entry.type == "object_assignment_pattern":
            names.add(text_of(entry.child_by_field_name("left")))
        else:
            return frozenset({"*"})

    return frozenset(names)

def collect_call(module, call):
    """Adds what a require(), import() or mock call loads."""

    function = text_of(call.child_by_field_name("function"))
    arguments = call.child_by_field_name("arguments")
    first = arguments.named_children[0] if arguments is not None and arguments.named_children else None

    if function in MOCK_CALLS:
        # vi.mock(import("./price")) names the module the same way.
        if first is not None and first.type == "call_expression":
            inner = first.child_by_field_name("arguments")
            first = inner.named_children[0] if inner is not None and inner.named_children else None

        specifier = string_value(first)

        if specifier is not None and not REAL_MODULE.search(text_of(arguments)):
            module.mocked.add(specifier)
    elif function in ("require", "import"):
        specifier = string_value(first)

        if specifier is None:
            module.has_dynamic_import = True
        else:
            module.imports.append(ScriptImport(specifier, get_required_names(call)))

def add_export_statement(module, node, declared, bindings):
    specifier = string_value(node.child_by_field_name("source"))
    clause = next((child for child in node.children if child.type == "export_clause"), None)
    namespace = next((child for child in node.children if child.type == "namespace_export"), None)

    if specifier is not None:
        if clause is not None:
            entries = list(get_specifiers(clause))
        elif namespace is not None:
            entries = [("*", text_of(namespace.named_children[-1]))]
        else:
            entries = [("*", "*")]

        for name, alias in entries:
            add_reexport(module, alias, name, specifier)

        module.imports.append(ScriptImport(specifier, frozenset(name for name, _ in entries)))
        return

    if clause is not None:
        for name, alias in get_specifiers(clause):
            if name in bindings:
                add_reexport(module, alias, *bindings[name])
            else:
                module.exports.update(rename(declared.get(name, {}), name, alias))
        return

    declaration = node.child_by_field_name("declaration")
    is_default = any(child.type == "default" for child in node.children)

    if is_default:
        value = declaration if declaration is not None else node.child_by_field_name("value")

        if value is not None and value.type == "identifier" and text_of(value) in bindings:
            add_reexport(module, "default", *bindings[text_of(value)])
        else:
            module.exports.update(get_value_signatures("default", value, declared))
    elif declaration is not None:
        for name in get_declared_signatures(declaration, {}):
            module.exports.update(declared.get(name, {}))
    else:
        # TypeScript's "export = value" and "export as namespace X".
        module.exports[normalized(node).split("=")[0].strip()] = Signature("value")

def add_reexport(module, exported, name, specifier):
    # "import { a } from './x'; export { a }" and "export { a } from './x'"
    # are the same to everyone who imports a.
    key = f"* from {specifier}" if exported == "*" else exported
    module.exports[key] = Signature(f"{name} from {specifier}")
    module.reexports.append((exported, name, specifier))

def add_commonjs_exports(module, expression, declared):
    """module.exports = ..., exports.name = ... and module.exports.name = ..."""

    while expression is not None and expression.type == "assignment_expression":
        target = text_of(expression.child_by_field_name("left"))
        value = unwrap(expression.child_by_field_name("right"))
        final = value

        # "exports = module.exports = value"
        while final is not None and final.type == "assignment_expression":
            final = unwrap(final.child_by_field_name("right"))

        if target == "module.exports":
            if final is not None and final.type == "object":
                module.exports.update(get_object_signatures("", final, declared))
            else:
                module.exports.update(get_value_signatures("module.exports", final, declared))
        else:
            name = re.fullmatch(r"(?:module\.)?exports\.([\w$]+)", target)

            if name:
                module.exports.update(get_value_signatures(name.group(1), final, declared))

        expression = value

def find_conditional_expressions(statement):
    """The expressions in an "if" and its "else", e.g. "if (...) { module.exports = f }"."""

    stack = [statement]

    while stack:
        node = stack.pop()

        if node.type == "expression_statement":
            yield node.named_children[0]
        elif node.type in ("if_statement", "else_clause", "statement_block"):
            stack.extend(reversed(node.named_children))

def read_script(source_code, path):
    """The imports and exports of a file. Raises SyntaxError."""

    root = parse(source_code, path)

    if root.has_error:
        raise SyntaxError("not valid JavaScript or TypeScript")

    module = ScriptModule()
    declared = {}
    # local name → (name in the module, specifier)
    bindings = {}

    # Two rounds: a value may name a function declared further down.
    for _ in range(2):
        found = {}

        for statement in root.named_children:
            if statement.type == "export_statement":
                statement = statement.child_by_field_name("declaration") or statement

            if statement.type != "export_statement":
                found.update(get_declared_signatures(statement, {**declared, **found}, found))

        declared = found

    for statement in root.named_children:
        if statement.type == "import_statement":
            specifier = string_value(statement.child_by_field_name("source"))

            if specifier is not None:
                names = get_import_bindings(statement)
                bindings.update({local: (name, specifier) for local, name in names.items()})
                module.imports.append(
                    ScriptImport(specifier, frozenset(names.values()), is_type_import(statement))
                )

    in_directives = True

    for statement in root.named_children:
        expression = statement.named_children[0] if statement.type == "expression_statement" else None

        if statement.type == "export_statement":
            add_export_statement(module, statement, declared, bindings)
        elif expression is not None and expression.type == "assignment_expression":
            add_commonjs_exports(module, expression, declared)
        elif statement.type == "if_statement":
            for inner in find_conditional_expressions(statement):
                add_commonjs_exports(module, inner, declared)

        if in_directives and expression is not None and expression.type == "string":
            # "use client" or "use strict" decides how the whole file runs.
            module.exports[f"directive {string_value(expression)}"] = Signature("directive")
        elif statement.type not in ("comment", "hash_bang_line"):
            in_directives = False

    for node in walk(root):
        if node.type == "call_expression":
            collect_call(module, node)

    return module

def find_script_api_breaks(original_code, candidate_code, path):
    """
    Exported names the candidate removes or changes. Every export is kept,
    not only the ones other files import: frameworks load files by their
    exports, and other packages may use them.
    """

    original = read_script(original_code, path).exports
    candidate = read_script(candidate_code, path).exports
    breaks = []

    for name, signature in original.items():
        if name not in candidate:
            breaks.append(f"{name} was removed")
        elif not signature.accepts(candidate[name]):
            breaks.append(f"{name} changed from {signature} to {candidate[name]}")

    return breaks
