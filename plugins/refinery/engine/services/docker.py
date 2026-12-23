"""
Docker: the images of the test sandbox, and running its containers.

Every project has an image of its own with its packages (see
services/project_image.py). Only the build has network access; tests still
run with --network none.
"""

import json
import logging
import subprocess
import tempfile
from pathlib import Path
from core.config import SetupError
from core.services import Containers
from services.sandbox import CRASHED, EXIT_CODES, OUT_OF_MEMORY, TestRun

logger = logging.getLogger(__name__)

IMAGE_LABEL = "refinery.sandbox=1"

def image_exists(image):
    result = subprocess.run(
        ["docker", "image", "inspect", image],
        capture_output=True,
        text=True,
        timeout=30
    )

    return result.returncode == 0

def pull_image(image, timeout):
    try:
        result = subprocess.run(
            ["docker", "pull", "--quiet", image],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
        problem = result.stderr if result.returncode else None
    except subprocess.TimeoutExpired as error:
        problem = str(error)

    if problem:
        # No internet, or an image of the user's own that is in no registry.
        logger.warning("Image %s not updated: %s", image, problem.strip()[-300:])

def find_images(labels):
    filters = [part for name, value in labels.items() for part in ("--filter", f"label={name}={value}")]
    result = subprocess.run(
        ["docker", "images", *filters, "--format", "{{.Repository}}:{{.Tag}}"],
        capture_output=True, text=True, timeout=30
    )

    return result.stdout.split() if result.returncode == 0 else []

def list_images():
    result = subprocess.run(
        ["docker", "images", "--quiet", "--filter", f"label={IMAGE_LABEL}"],
        capture_output=True, text=True, timeout=30
    )
    # The same image is listed once for each of its names.
    ids = set(result.stdout.split() if result.returncode == 0 else [])

    if not ids:
        return []

    result = subprocess.run(
        ["docker", "image", "inspect", *sorted(ids)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
    )

    return [
        {
            "name": name,
            "size": image["Size"],
            "created": image["Created"],
            "labels": (image.get("Config") or {}).get("Labels") or {}
        }
        for image in json.loads(result.stdout or "[]") for name in image.get("RepoTags") or []
    ]

def remove_image(image):
    """Returns why the image could not be removed, or None."""

    # Without --force: an image that a container still uses stays.
    try:
        result = subprocess.run(["docker", "rmi", image], capture_output=True, text=True, timeout=60)
        problem = result.stderr if result.returncode else None
    except subprocess.TimeoutExpired as error:
        problem = str(error)

    if problem:
        logger.warning("Sandbox image %s not removed: %s", image, problem.strip()[:300])

    return problem.strip()[:300] if problem else None

def build_image(tag, dockerfile_content, context_files, build_timeout, labels):
    """Builds an image from a temporary context that holds only the given files."""

    with tempfile.TemporaryDirectory() as context_dir:
        context_path = Path(context_dir)
        (context_path / "Dockerfile").write_text(dockerfile_content, encoding="utf-8")

        for name, content in context_files.items():
            (context_path / name).write_text(content, encoding="utf-8")

        logger.info("Building sandbox image: %s", tag)

        try:
            result = subprocess.run(
                [
                    "docker", "build",
                    *(part for name, value in labels.items() for part in ("--label", f"{name}={value}")),
                    "-t", tag, str(context_path)
                ],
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

def execute_container(command, container_name, test_timeout, sandbox_config, tag, read_output):
    """
    Runs the test container and returns a TestRun (exit_code None when the
    tests did not finish). read_output(exit_code, output, tag) makes it from the output. Infrastructure errors (e.g. Docker is not running, or the
    container could not be removed) raise RuntimeError.
    """

    logger.debug("Sandbox container name: %s", container_name)

    try:
        run = run_container(command, test_timeout, sandbox_config, tag, read_output)
    except BaseException:
        # The run's own error is the one to report; a cleanup problem on
        # top of it is only logged.
        try:
            remove_container(container_name, sandbox_config)
        except RuntimeError as cleanup_error:
            logger.warning("%s", cleanup_error)
        raise

    # A container that may still run is an infrastructure problem: no
    # verdict is given while that is unclear.
    remove_container(container_name, sandbox_config)

    return run

def run_container(command, test_timeout, sandbox_config, tag, read_output):
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=test_timeout
        )
    except subprocess.TimeoutExpired:
        return TestRun(None, f"Timed out after {test_timeout} seconds.")

    logger.debug("Sandbox return code: %s", result.returncode)
    logger.debug("Sandbox output:\n%s", result.stdout)

    if result.returncode == OUT_OF_MEMORY:
        return TestRun(None, (
            f"The tests were stopped, most likely because they need more than {sandbox_config['memory']} of memory "
            "(a memory setting under sandbox in your config.json)."
        ))

    if result.returncode == CRASHED:
        return TestRun(None, "The test process crashed (segmentation fault).")

    if result.returncode not in EXIT_CODES:
        raise RuntimeError(
            f"Unexpected sandbox return code: {result.returncode}. "
            "Check that Docker is running and the sandbox image exists (run check_setup).\n"
            f"{(result.stderr or '')[-500:]}"
        )

    # Test tools write errors that stop them before any test runs to
    # stderr, so both are kept.
    output = (result.stdout or "") + (result.stderr or "")

    return read_output(result.returncode, output, tag)

def remove_container(container_name, sandbox_config):
    """Makes sure the container is gone; raises RuntimeError when that is unclear."""

    logger.debug("Cleaning up sandbox container: %s", container_name)

    try:
        cleanup_result = subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            text=True,
            timeout=sandbox_config["cleanup_timeout"]
        )
    except (subprocess.TimeoutExpired, OSError) as error:
        raise RuntimeError(
            f"The test container {container_name} could not be removed ({error}). "
            "Check Docker, remove the container with 'docker rm -f', then try again."
        ) from error

    # --rm may have removed it already.
    if cleanup_result.returncode != 0 and "no such container" not in (cleanup_result.stderr or "").lower():
        raise RuntimeError(
            f"The test container {container_name} could not be removed "
            f"(return code {cleanup_result.returncode}). Check Docker, then try again."
        )

class Docker(Containers):
    def check_available(self):
        ensure_docker()

    def image_exists(self, image):
        return image_exists(image)

    def pull_image(self, image, timeout):
        pull_image(image, timeout)

    def build_image(self, tag, dockerfile, context_files, build_timeout, labels):
        build_image(tag, dockerfile, context_files, build_timeout, labels)

    def find_images(self, labels):
        return find_images(labels)

    def list_images(self):
        return list_images()

    def remove_image(self, image):
        return remove_image(image)

    def run(self, command, container_name, test_timeout, sandbox_config, tag, read_output):
        return execute_container(command, container_name, test_timeout, sandbox_config, tag, read_output)
