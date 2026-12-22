"""
The sandbox image of a Python project.

It has the Python version the project asks for, pytest and the project's
dependencies, which are read from:
- requirements files at the project root (requirements.txt,
  requirements-dev.txt, requirements-test.txt, dev-requirements.txt,
  test-requirements.txt), following "-r other.txt" inside the project
- pyproject.toml: [project] dependencies, the test and dev groups of
  [project.optional-dependencies] and [dependency-groups]

Other lists, such as Poetry's or those in setup.py, are not read; a project
that has only one of those is told so when its tests miss a module (see
explain_missing_modules).

Options such as --index-url, editable installs and local paths are not
used, so packages only come from the default package index.
"""

import ast
import codecs
import configparser
import logging
import posixpath
import re
import tomllib
from pathlib import Path
from services.file_manager import resolve_project_path
from services.project_image import DEFAULT_BUILD_TIMEOUT, ImageRecipe, ensure_project_image

logger = logging.getLogger(__name__)

REQUIREMENTS_FILES = [
    "requirements.txt",
    "requirements-dev.txt",
    "requirements-test.txt",
    "dev-requirements.txt",
    "test-requirements.txt"
]

TEST_GROUPS = {"test", "tests", "testing", "dev"}

PYTHON_IMAGE = "refinery-python-sandbox"
# In settings files of older versions: the name of the image they built.
OLD_DEFAULT_IMAGE = "python-test-sandbox"

# The minor versions of Python 3 to choose from, the usual one first. A newer
# one is better than an older one when the project does not run on it.
PYTHON_VERSIONS = (12, 13, 14, 15, 11, 10, 9)
VERSION_RULE = re.compile(r"(\^|~=|==|!=|<=|>=|<|>|~)?\s*(\d+(?:\.\d+)*)(\.\*)?")

# The sandbox runs Linux. pip finds no version of these for it.
WINDOWS_PACKAGES = {"pywin32", "pypiwin32", "pywinpty", "windows-curses", "wmi"}
MISSING_MODULE = re.compile(r"No module named '(\w+)")

# A requirement starts with a distribution name: letters, digits, ".", "_", "-",
# then optional extras, then a version specifier or marker. Possessive
# quantifiers (*+, ++, ?+) never backtrack, so long lines stay fast.
REQUIREMENT_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*+\s*+(?:\[[A-Za-z0-9._,\s-]++\])?+\s*+(?:[<>=!~;@].*)?")

# "-r other.txt", "-rother.txt" and "--requirement=other.txt" include another
# file; a comment may follow.
INCLUDE_PATTERN = re.compile(r"(?:-r|--requirement(?=[\s=]))[\s=]*(?P<path>[^\s=].*)")

def clean_requirement(line):
    """Returns a usable requirement, or None for comments, options and local paths."""

    # pip splits lines on "\r" and other line breaks too, so a hidden one
    # could start an option line such as "--extra-index-url".
    if len(line.splitlines()) > 1:
        return None

    line = line.split(" #", 1)[0].strip()

    if not line or line.startswith("#") or line.startswith("-"):
        return None

    # Direct references ("name @ https://...", "name @ file:...") can point
    # anywhere, so only plain index requirements are installed.
    if "@" in line.split(";", 1)[0]:
        return None

    if not REQUIREMENT_PATTERN.fullmatch(line):
        return None

    return line

def decode_requirements(content):
    """
    Like pip: a byte order mark decides. Windows PowerShell 5.1 writes one,
    for UTF-16 with "pip freeze > requirements.txt". Without it the file is
    UTF-8, or an older encoding, which only matters for comments.
    """

    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return content.decode("utf-16", "replace")

    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("latin-1")

def split_requirement_lines(text):
    """
    The lines as pip reads them: "\\" at the end continues a line, except
    in a comment. Options after a requirement, such as its --hash, are cut
    off: the versions are kept, but the image installs without hashes.
    """

    lines = []
    continued = ""

    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            lines.append(continued)
            continued = ""
            continue

        line = continued + line
        continued = ""

        if line.endswith("\\"):
            continued = line[:-1] + " "
        else:
            lines.append(line)

    lines.append(continued)

    return [line if line.lstrip().startswith("-") else re.split(r"\s--", line, maxsplit=1)[0] for line in lines]

def read_requirements_file(project_root, relative_path, seen):
    # "requirements/../requirements.txt" is the same file as
    # "requirements.txt", so cycles are found on the normalized path.
    relative_path = posixpath.normpath(relative_path)

    if relative_path in seen:
        return []

    seen.add(relative_path)

    try:
        file_path = resolve_project_path(project_root, relative_path)
        lines = split_requirement_lines(decode_requirements(file_path.read_bytes()))
    except (OSError, ValueError) as error:
        logger.warning("Requirements file skipped: %s (%s)", relative_path, error)
        return []

    requirements = []

    for line in lines:
        stripped = line.strip()

        include = INCLUDE_PATTERN.fullmatch(stripped)

        if include:
            included = re.split(r"\s#", include["path"], maxsplit=1)[0].strip()
            base = Path(relative_path).parent
            requirements += read_requirements_file(
                project_root,
                (base / included).as_posix(),
                seen
            )
            continue

        requirement = clean_requirement(line)

        if requirement is not None:
            requirements.append(requirement)
        elif stripped and not stripped.startswith("#"):
            logger.warning("Requirement line not installed: %s", stripped)

    return requirements

def read_pyproject(project_root):
    pyproject_path = Path(project_root) / "pyproject.toml"

    if not pyproject_path.is_file():
        return {}

    try:
        return tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        logger.warning("pyproject.toml could not be read: %s", error)
        return {}

def get_table(parent, name):
    value = parent.get(name)
    return value if isinstance(value, dict) else {}

def get_list(parent, name):
    value = parent.get(name)
    return value if isinstance(value, list) else []

def has_poetry_packages(pyproject):
    poetry = get_table(get_table(pyproject, "tool"), "poetry")
    groups = get_table(poetry, "group")
    names = {*get_table(poetry, "dependencies"), *get_table(poetry, "dev-dependencies")}

    for group in groups:
        names |= set(get_table(get_table(groups, group), "dependencies"))

    return bool(names - {"python"})

def read_setup_cfg(path):
    parser = configparser.ConfigParser(interpolation=None)

    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError) as error:
        logger.debug("setup.cfg could not be read: %s", error)

    return parser

def has_setup_cfg_packages(path):
    parser = read_setup_cfg(path)
    extras = parser["options.extras_require"] if parser.has_section("options.extras_require") else {}

    return any(
        parser.get("options", name, fallback="").strip() for name in ("install_requires", "tests_require")
    ) or any(extras[group].strip() for group in extras if group.lower() in TEST_GROUPS)

def has_setup_py_packages(path):
    """setup.py is only read, never run: anything but an empty list may name packages."""

    try:
        tree = ast.parse(path.read_bytes())
    except (OSError, SyntaxError, ValueError):
        return False

    return any(
        keyword.arg in ("install_requires", "tests_require") and getattr(keyword.value, "elts", True)
        for node in ast.walk(tree) if isinstance(node, ast.Call)
        for keyword in node.keywords
    )

def find_unread_list(project_root, pyproject):
    """Where the project lists packages that Refinery cannot read, or None."""

    root = Path(project_root)
    tool = get_table(pyproject, "tool")

    if has_poetry_packages(pyproject):
        return "the Poetry part of pyproject.toml"

    for name in ("uv", "pdm"):
        if get_table(tool, name).get("dev-dependencies"):
            return f"the [tool.{name}] part of pyproject.toml"

    if "dependencies" in get_list(get_table(pyproject, "project"), "dynamic"):
        return "another file (dependencies is \"dynamic\" in pyproject.toml)"

    if has_setup_cfg_packages(root / "setup.cfg"):
        return "setup.cfg"

    if has_setup_py_packages(root / "setup.py"):
        return "setup.py"

    for path in sorted((root / "requirements").glob("*.txt")):
        name = path.relative_to(root).as_posix()

        if read_requirements_file(project_root, name, set()):
            return name

    return None

def read_pyproject_requirements(pyproject):
    project = get_table(pyproject, "project")
    groups = get_table(project, "optional-dependencies")
    lines = list(get_list(project, "dependencies"))

    for group in groups:
        if group.lower() in TEST_GROUPS:
            lines += get_list(groups, group)

    groups = get_table(pyproject, "dependency-groups")

    for group in groups:
        if group.lower() in TEST_GROUPS:
            # Groups may include other groups as tables; only strings are requirements.
            lines += [line for line in get_list(groups, group) if isinstance(line, str)]

    requirements = []

    for line in lines:
        requirement = clean_requirement(line) if isinstance(line, str) else None

        if requirement is not None:
            requirements.append(requirement)
        else:
            logger.warning("Requirement not installed: %s", line)

    return requirements

def collect_project_requirements(project_root):
    seen = set()
    requirements = []

    for name in REQUIREMENTS_FILES:
        if (Path(project_root) / name).is_file():
            requirements += read_requirements_file(project_root, name, seen)

    pyproject = read_pyproject(project_root)
    requirements += read_pyproject_requirements(pyproject)

    unread = find_unread_list(project_root, pyproject)

    if unread:
        logger.warning("Packages listed in %s are not installed in the sandbox.", unread)

    return sorted(set(requirements))

def fits_version(minor, rule):
    """Whether Python 3.<minor> fits one rule such as ">=3.10"; only the first two numbers are compared."""

    match = VERSION_RULE.fullmatch(rule)

    if match is None:
        raise ValueError(f"not a version rule: {rule}")

    operator = match[1] or "=="
    version = tuple(int(part) for part in match[2].split("."))
    limit = (*version, 0)[:2]
    python = (3, minor)
    same = python[0] == version[0] if len(version) == 1 else python == limit
    has_patch = len(version) > 2

    if operator in ("==", "~"):
        return same
    if operator == "!=":
        return (has_patch and not match[3]) or not same
    if operator in ("^", "~="):
        return same if operator == "~=" and has_patch else python >= limit and python[0] == version[0]
    if operator == ">=" or (operator == ">" and has_patch):
        return python >= limit
    if operator == "<=" or (operator == "<" and any(version[2:])):
        return python <= limit

    return python > limit if operator == ">" else python < limit

def choose_python_version(project_root):
    """The Python version of the sandbox, e.g. "3.12", from what the project says it needs."""

    pyproject = read_pyproject(project_root)
    poetry = get_table(get_table(pyproject, "tool"), "poetry")
    requires = (
        get_table(pyproject, "project").get("requires-python")
        or get_table(poetry, "dependencies").get("python")
        or read_setup_cfg(Path(project_root) / "setup.cfg").get("options", "python_requires", fallback="")
    )

    try:
        rules = [rule.strip() for rule in requires.split(",") if rule.strip()]
        fitting = [minor for minor in PYTHON_VERSIONS if all(fits_version(minor, rule) for rule in rules)]
    except (AttributeError, ValueError) as error:
        logger.warning("The project's Python version could not be read: %s", error)
        fitting = []

    return f"3.{(fitting or PYTHON_VERSIONS)[0]}"

def is_windows_package(requirement):
    name = re.match(r"[A-Za-z0-9._-]+", requirement)[0]

    return re.sub(r"[-_.]+", "-", name).lower() in WINDOWS_PACKAGES

def create_image_steps(has_requirements):
    packages = "pytest -r /tmp/requirements.txt && rm /tmp/requirements.txt" if has_requirements else "pytest"

    return (
        "USER root\n"
        + ("COPY requirements.txt /tmp/requirements.txt\n" if has_requirements else "")
        + f"RUN pip install --no-cache-dir {packages}\n"
        "WORKDIR /app\n"
        "USER 10001:10001\n"
    )

def prepare_python_sandbox(project_root, config, containers):
    """
    Makes sure the project's sandbox image exists and returns a copy of
    config that names it. notes: what the user should know about it.
    """

    sandbox_config = dict(config["sandbox"])
    base_image = sandbox_config.get("image")
    requirements = []
    notes = []

    if base_image in (None, OLD_DEFAULT_IMAGE):
        base_image = f"python:{choose_python_version(project_root)}-slim"

    if config.get("install_project_dependencies", True):
        requirements = collect_project_requirements(project_root)
        left_out = [requirement for requirement in requirements if is_windows_package(requirement)]
        requirements = [requirement for requirement in requirements if requirement not in left_out]

        if left_out:
            notes.append(
                f"Left out of the test sandbox, because they only exist for Windows: {', '.join(left_out)}."
            )

    files = {"requirements.txt": "\n".join(requirements) + "\n"} if requirements else {}
    image, note = ensure_project_image(
        project_root,
        ImageRecipe(PYTHON_IMAGE, base_image, create_image_steps(bool(files)), files),
        sandbox_config.get("build_timeout", DEFAULT_BUILD_TIMEOUT),
        containers
    )

    if note:
        notes.append(note)

    return {**config, "sandbox": {**sandbox_config, "image": image, "notes": notes}}

def explain_missing_modules(project_root, output):
    """What to do about modules that the tests did not find, or None. output: of a failed test run."""

    root = Path(project_root)

    def is_own(name):
        return any(path.exists() for folder in (root, root / "src") for path in (folder / name, folder / f"{name}.py"))

    missing = sorted({name for name in MISSING_MODULE.findall(output) if not is_own(name)})

    if not missing:
        return None

    unread = find_unread_list(project_root, read_pyproject(project_root))
    reason = f" The project lists its packages in {unread}, which Refinery cannot read." if unread else ""

    return (
        f"The tests need {', '.join(missing)}, which the test sandbox does not have.{reason} Add the packages to a "
        "requirements.txt in the project's folder. List only those the project uses itself: a full 'pip freeze' "
        "from Windows can hold packages that do not exist for Linux, which the sandbox runs. Tests that need "
        "Windows itself cannot run there."
    )
