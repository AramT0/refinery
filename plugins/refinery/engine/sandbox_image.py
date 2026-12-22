"""
Docker images for the test sandbox.

A language puts the packages of a project into an image of its own,
cached under a name derived from what is in it (see TestRunner.prepare
in languages/base.py). Only the build has network access; tests still
run with --network none.
"""

import hashlib
import logging
import subprocess
import tempfile
from pathlib import Path
from config import SetupError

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

def get_dependency_image_tag(base_image, requirements):
    digest = hashlib.sha256(
        "\n".join([base_image, *requirements]).encode("utf-8")
    ).hexdigest()[:16]

    repository = base_image.split(":", 1)[0]

    return f"{repository}-deps:{digest}"
