"""The names and signatures of a Python file that other files rely on."""

import ast
from languages.python.modules import ALL_NAMES
from languages.python.syntax import FUNCTION_TYPES, is_special_name

LOOPS = (ast.For, ast.AsyncFor, ast.While)

# Decorators that change how callers use a function.
CALL_DECORATORS = {"staticmethod", "classmethod", "contextmanager", "asynccontextmanager"}
PROPERTY_DECORATORS = {"property", "cached_property"}

PROPERTY = "property"
SETTABLE_PROPERTY = "settable property"
ATTRIBUTE = "attribute"

# What can be read and written: a member may gain abilities, not lose them.
MEMBER_ABILITIES = {PROPERTY: 0, SETTABLE_PROPERTY: 1, ATTRIBUTE: 1}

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
    # Definitions inside top-level blocks ("if", "try", "with", loops and
    # "match") are still module-level names, e.g. an import with a fallback:
    #     try:
    #         import ujson as json
    #     except ImportError:
    #         import json
    # Function and class bodies are not entered.
    for node in statements:
        yield node

        if isinstance(node, (ast.If, ast.With, ast.AsyncWith, *LOOPS)):
            yield from iter_module_level_statements(node.body)
            yield from iter_module_level_statements(getattr(node, "orelse", []))

        elif isinstance(node, ast.Match):
            for case in node.cases:
                yield from iter_module_level_statements(case.body)

        elif isinstance(node, (ast.Try, ast.TryStar)):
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

def get_bound_targets(node):
    """What a statement assigns to: the left sides of "=", loop variables and "with ... as" names."""

    if isinstance(node, ast.Assign):
        return node.targets

    if isinstance(node, (ast.AnnAssign, ast.For, ast.AsyncFor)):
        return [node.target]

    if isinstance(node, (ast.With, ast.AsyncWith)):
        return [item.optional_vars for item in node.items if item.optional_vars is not None]

    return []

def extract_module_names(source_code):
    """Returns every module-level name of a module and its signature."""

    return get_names(ast.parse(source_code).body)

def get_names(statements):
    names = {}

    for node in iter_module_level_statements(statements):
        if isinstance(node, FUNCTION_TYPES):
            names[node.name] = get_function_signature(node)

        elif isinstance(node, ast.ClassDef):
            names[node.name] = get_class_signature(node)

        elif isinstance(node, ast.TypeAlias):
            names[node.name.id] = "variable"

        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            # Imported names can be re-exported and used by other modules.
            for alias in node.names:
                if alias.name == ALL_NAMES:
                    # Its names are not known here, but a package may pass them on.
                    names[f"* from {'.' * node.level}{node.module or ''}"] = "import"
                    continue

                local_name = alias.asname or alias.name.split(".")[0]
                names[local_name] = "import"

        for target in get_bound_targets(node):
            names.update(dict.fromkeys(get_assigned_names(target), "variable"))

    return names

def is_main_guard(node):
    # if __name__ == "__main__": nobody can import what it defines.
    return isinstance(node, ast.If) and "__name__" in {
        name.id for name in ast.walk(node.test) if isinstance(name, ast.Name)
    }

def get_listed_names(statements):
    """The names in __all__, which are public whatever they look like."""

    return {
        value.value
        for node in statements
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node.value is not None
        and any(
            isinstance(target, ast.Name) and target.id == "__all__"
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        )
        for value in ast.walk(node.value)
        if isinstance(value, ast.Constant) and isinstance(value.value, str)
    }

def get_public_names(source_code, is_package=False):
    """
    The names that code outside of the project may use, whether a project
    file uses them or not: public functions, classes and variables, and
    what __all__ lists. Imports only count in a package's __init__.py,
    which passes them on. Loop variables and the names of open files
    ("with ... as") are not meant for others.
    """

    statements = [
        node for node in ast.parse(source_code).body if not isinstance(node, LOOPS) and not is_main_guard(node)
    ]
    names = get_names(statements)
    listed = get_listed_names(statements)
    temporary = {
        name for node in iter_module_level_statements(statements) if isinstance(node, (ast.With, ast.AsyncWith))
        for target in get_bound_targets(node) for name in get_assigned_names(target)
    }

    return {
        name for name, signature in names.items()
        if name in listed or (not name.startswith("_") and name not in temporary and (signature != "import" or is_package))
    }

def extract_public_api(source_code):
    """
    Returns the module-level public names of a module and their signatures.
    Names starting with "_" are private and are not included.
    """

    return {
        name: signature
        for name, signature in extract_module_names(source_code).items()
        if not name.startswith("_")
    }

def find_api_breaks(original_code, candidate_code, used_names, used_members=frozenset()):
    """
    Returns a list of problems for names that other project files use
    but that the candidate code removes or changes. used_members: the
    attribute names other files use (see DependencyGraph.used_members).
    """

    original_api = extract_module_names(original_code)
    candidate_api = extract_module_names(candidate_code)

    # A name starting with "_" is protected too once another file uses it.
    protected_names = used_names & set(original_api)

    if ALL_NAMES in used_names:
        protected_names |= set(extract_public_api(original_code))

    api_breaks = []

    for name in sorted(protected_names):
        if name not in candidate_api:
            api_breaks.append(f"removed: {name}")

        elif candidate_api[name] != original_api[name]:
            api_breaks.append(
                f"changed: {original_api[name]} -> {candidate_api[name]}"
            )

    return api_breaks + find_member_breaks(original_code, candidate_code, protected_names, used_members)
