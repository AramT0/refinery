"""
Docker images for the test sandbox.

The base image only has pytest. When a project declares dependencies,
an image with them installed is built on top of the base image and
cached under a name derived from the dependency list. Only this build
step has network access; tests still run with --network none.

Dependencies are read from:
- requirements files at the project root (requirements.txt,
  requirements-dev.txt, requirements-test.txt, dev-requirements.txt,
  test-requirements.txt), following "-r other.txt" inside the project
- pyproject.toml: [project] dependencies, the test and dev groups of
  [project.optional-dependencies] and [dependency-groups]

Options such as --index-url, editable installs and local paths are not
used, so packages only come from the default package index.

JavaScript and TypeScript projects get an image of their own, with the
packages of their package-lock.json (see node_project.py).
"""

import hashlib
import posixpath
import logging
import re
import subprocess
import tempfile
import tomllib
from pathlib import Path
from progress import report_progress
from config import ENGINE_ROOT, SetupError
from file_manager import resolve_project_path
from languages.javascript.files import KEY as SCRIPTS
from node_project import create_node_dockerfile, read_node_project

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

NODE_IMAGE = "refinery-node-sandbox"

IMAGE_LABEL = "refinery.sandbox=1"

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

def image_exists(image):
    result = subprocess.run(
        ["docker", "image", "inspect", image],
        capture_output=True,
        text=True,
        timeout=30
    )

    return result.returncode == 0

def build_image(tag, dockerfile_content, context_files, build_timeout):
    """Builds an image from a temporary context that holds only the given files."""

    with tempfile.TemporaryDirectory() as context_dir:
        context_path = Path(context_dir)
        (context_path / "Dockerfile").write_text(dockerfile_content, encoding="utf-8")

        for name, content in context_files.items():
            (context_path / name).write_text(content, encoding="utf-8")

        logger.info("Building sandbox image: %s", tag)

        try:
            result = subprocess.run(
                ["docker", "build", "--label", IMAGE_LABEL, "-t", tag, str(context_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=build_timeout
            )
        except subprocess.TimeoutExpired as error:
            raise SetupError(
                f"Building the sandbox image {tag} took longer than {build_timeout} seconds."
            ) from error

    if result.returncode != 0:
        output = (result.stdout + result.stderr)[-3000:]
        raise SetupError(f"Building the sandbox image {tag} failed:\n{output}")

    logger.info("Sandbox image built: %s", tag)

def ensure_docker():
    try:
        result = subprocess.run(
            ["docker", "version", "--format", "{{.Server.Version}}"],
            capture_output=True,
            text=True,
            timeout=30
        )
    except FileNotFoundError as error:
        raise SetupError(
            "Docker was not found. Install Docker (Docker Desktop on Windows and macOS); "
            "the engine runs tests inside Docker containers."
        ) from error
    except subprocess.TimeoutExpired as error:
        raise SetupError("Docker did not answer within 30 seconds. Restart Docker and try again.") from error

    if result.returncode != 0:
        raise SetupError(
            "Docker is installed but not running. Start Docker and try again. "
            f"Docker said: {result.stderr.strip()[:300]}"
        )

def ensure_base_image(sandbox_config):
    ensure_docker()

    image = sandbox_config["image"]

    if image_exists(image):
        return

    logger.info("Sandbox image %s not found. Building it.", image)

    build_image(
        image,
        BASE_DOCKERFILE.read_text(encoding="utf-8"),
        {},
        sandbox_config.get("build_timeout", 900)
    )

def get_dependency_image_tag(base_image, requirements):
    digest = hashlib.sha256(
        "\n".join([base_image, *requirements]).encode("utf-8")
    ).hexdigest()[:16]

    repository = base_image.split(":", 1)[0]

    return f"{repository}-deps:{digest}"

def prepare_node_sandbox(project_root, config):
    """The same as prepare_sandbox for a JavaScript or TypeScript project."""

    if not config.get("install_project_dependencies", True):
        raise SetupError(
            "Improving JavaScript and TypeScript needs the project's packages in the test sandbox, but the "
            "install_project_dependencies setting is off."
        )

    project = read_node_project(project_root)
    node_config = {**config["sandbox"], **config["sandbox"]["node"]}
    dockerfile = create_node_dockerfile(node_config["image"], project.install_options)

    ensure_docker()

    tag = get_dependency_image_tag(NODE_IMAGE, [dockerfile, *project.package_files.values()])

    if not image_exists(tag):
        logger.info("Installing the project's npm packages into the sandbox.")
        report_progress("Installing the project's npm packages into the test sandbox (first run only).")

        build_image(tag, dockerfile, project.package_files, node_config.get("build_timeout", 900))

    return {
        **config,
        "sandbox": {
            **node_config,
            "image": tag,
            "runner": "node",
            "test_command": project.test_command,
            "type_configs": project.type_configs
        }
    }

def prepare_sandbox(project_root, config):
    """
    Makes sure the sandbox image exists and returns a copy of config
    whose sandbox image has the project's dependencies installed.
    """

    if config.get("target") == SCRIPTS:
        return prepare_node_sandbox(project_root, config)

    sandbox_config = dict(config["sandbox"])

    ensure_base_image(sandbox_config)

    if not config.get("install_project_dependencies", True):
        return config

    requirements = collect_project_requirements(project_root)

    if not requirements:
        return config

    tag = get_dependency_image_tag(sandbox_config["image"], requirements)

    if not image_exists(tag):
        logger.info("Installing %s project dependencies into the sandbox.", len(requirements))

        dockerfile = (
            f"FROM {sandbox_config['image']}\n"
            "USER root\n"
            "COPY requirements.txt /tmp/requirements.txt\n"
            "RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt\n"
            "USER 10001:10001\n"
        )

        build_image(
            tag,
            dockerfile,
            {"requirements.txt": "\n".join(requirements) + "\n"},
            sandbox_config.get("build_timeout", 900)
        )

    sandbox_config["image"] = tag

    return {**config, "sandbox": sandbox_config}
