"""
The sandbox image of a Python project.

The base image only has pytest. When a project declares dependencies,
an image with them installed is built on top of the base image.

Dependencies are read from:
- requirements files at the project root (requirements.txt,
  requirements-dev.txt, requirements-test.txt, dev-requirements.txt,
  test-requirements.txt), following "-r other.txt" inside the project
- pyproject.toml: [project] dependencies, the test and dev groups of
  [project.optional-dependencies] and [dependency-groups]

Other lists, such as Poetry's or those in setup.py, are not read; a project
that has only one of those is told to write a requirements.txt (see
find_unread_list).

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
from core.config import ENGINE_ROOT, SetupError
from services.file_manager import resolve_project_path
from services.sandbox import get_dependency_image_tag

logger = logging.getLogger(__name__)

REQUIREMENTS_FILES = [
    "requirements.txt",
    "requirements-dev.txt",
    "requirements-test.txt",
    "dev-requirements.txt",
    "test-requirements.txt"
]

TEST_GROUPS = {"test", "tests", "testing", "dev"}

BASE_DOCKERFILE = ENGINE_ROOT / "Dockerfile.test"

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

def has_setup_cfg_packages(path):
    parser = configparser.ConfigParser(interpolation=None)

    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError):
        return False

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

    # Without its packages the tests would fail with "No module named ...",
    # which does not say what is wrong.
    unread = find_unread_list(project_root, pyproject)

    if unread and requirements:
        logger.warning("Packages listed in %s are not installed; the other lists are used.", unread)
    elif unread:
        raise SetupError(
            f"The project lists its packages in {unread}, which Refinery cannot read. Write them to a requirements.txt "
            "in the project's folder, for example with 'pip freeze > requirements.txt' in the project's own Python "
            "environment ('poetry export --with dev -o requirements.txt' for Poetry), or set "
            "install_project_dependencies to false in your config.json if the tests do not need them."
        )

    return sorted(set(requirements))

def ensure_base_image(sandbox_config, containers):
    containers.check_available()

    image = sandbox_config["image"]

    if containers.image_exists(image):
        return

    logger.info("Sandbox image %s not found. Building it.", image)

    containers.build_image(
        image,
        BASE_DOCKERFILE.read_text(encoding="utf-8"),
        {},
        sandbox_config.get("build_timeout", 900)
    )

def prepare_python_sandbox(project_root, config, containers):
    """
    Makes sure the sandbox image exists and returns a copy of config
    whose sandbox image has the project's dependencies installed.
    """

    sandbox_config = dict(config["sandbox"])

    ensure_base_image(sandbox_config, containers)

    if not config.get("install_project_dependencies", True):
        return config

    requirements = collect_project_requirements(project_root)

    if not requirements:
        return config

    tag = get_dependency_image_tag(sandbox_config["image"], requirements)

    if not containers.image_exists(tag):
        logger.info("Installing %s project dependencies into the sandbox.", len(requirements))

        dockerfile = (
            f"FROM {sandbox_config['image']}\n"
            "USER root\n"
            "COPY requirements.txt /tmp/requirements.txt\n"
            "RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt\n"
            "USER 10001:10001\n"
        )

        containers.build_image(
            tag,
            dockerfile,
            {"requirements.txt": "\n".join(requirements) + "\n"},
            sandbox_config.get("build_timeout", 900)
        )

    sandbox_config["image"] = tag

    return {**config, "sandbox": sandbox_config}
