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

Options such as --index-url, editable installs and local paths are not
used, so packages only come from the default package index.
"""

import logging
import posixpath
import re
import tomllib
from pathlib import Path
from core.config import ENGINE_ROOT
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

def read_requirements_file(project_root, relative_path, seen):
    # "requirements/../requirements.txt" is the same file as
    # "requirements.txt", so cycles are found on the normalized path.
    relative_path = posixpath.normpath(relative_path)

    if relative_path in seen:
        return []

    seen.add(relative_path)

    try:
        file_path = resolve_project_path(project_root, relative_path)
        lines = file_path.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError, UnicodeDecodeError) as error:
        logger.warning("Requirements file skipped: %s (%s)", relative_path, error)
        return []

    requirements = []

    for line in lines:
        stripped = line.strip()

        # "-r other.txt" includes another file of the project.
        if stripped.startswith(("-r ", "--requirement ")):
            included = stripped.split(None, 1)[1].strip()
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

def read_pyproject_requirements(project_root):
    pyproject_path = Path(project_root) / "pyproject.toml"

    if not pyproject_path.is_file():
        return []

    try:
        pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        logger.warning("pyproject.toml could not be read: %s", error)
        return []

    project = pyproject.get("project", {})
    lines = list(project.get("dependencies", []))

    for group, group_lines in project.get("optional-dependencies", {}).items():
        if group.lower() in TEST_GROUPS:
            lines += group_lines

    for group, group_lines in pyproject.get("dependency-groups", {}).items():
        if group.lower() in TEST_GROUPS:
            # Groups may include other groups as tables; only strings are requirements.
            lines += [line for line in group_lines if isinstance(line, str)]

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

    requirements += read_pyproject_requirements(project_root)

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
