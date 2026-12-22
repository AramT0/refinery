"""
The Docker image a project's tests run in, for any language.

A language says how the image is made (ImageRecipe). Its name holds a
fingerprint of the recipe, the project and Refinery's version, so changed
packages or a new release lead to a new image, with a fresh base. The
project's previous image is then removed. Labels say what an image belongs to.
"""

import hashlib
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from core.config import SetupError, get_engine_version
from core.progress import report_progress

logger = logging.getLogger(__name__)

DEFAULT_BUILD_TIMEOUT = 900

@dataclass(frozen=True)
class ImageRecipe:
    # The first part of the image's name, e.g. "refinery-python-sandbox".
    name: str
    base_image: str
    # The Dockerfile after its FROM line.
    steps: str
    # File name → content: all that the build can see.
    files: dict[str, str] = field(default_factory=dict)

def get_fingerprint(*parts):
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]

def ensure_project_image(project_root, recipe, build_timeout, containers):
    """
    Builds the project's image when it does not exist yet. Returns (image,
    note); note tells the user about an image that could not be renewed.
    """

    containers.check_available()

    files = [part for name, content in sorted(recipe.files.items()) for part in (name, content)]
    content = get_fingerprint(recipe.base_image, recipe.steps, *files)
    version = get_engine_version()
    project = get_fingerprint(os.path.normcase(Path(project_root).resolve()))
    owner = {"refinery.kind": recipe.name, "refinery.project": project}
    labels = {**owner, "refinery.recipe": content}
    image = f"{recipe.name}:{get_fingerprint(content, project, version)}"

    if containers.image_exists(image):
        return image, None

    report_progress("Building the project's test sandbox (once per project and Refinery version, or when packages change).")
    # A build alone would keep using the base image that is already here.
    containers.pull_image(recipe.base_image, build_timeout)

    # Docker repeats a finished step from its cache, with the packages of that
    # day. The ARG is part of every step after it, so a new version runs them.
    dockerfile = f"FROM {recipe.base_image}\nARG REFINERY_VERSION={version}\n{recipe.steps}"

    try:
        containers.build_image(image, dockerfile, recipe.files, build_timeout, labels)
    except SetupError as error:
        # For example without internet. The same packages are in the image of an earlier version.
        earlier = containers.find_images(labels)

        if not earlier:
            raise

        logger.warning("Using an earlier sandbox image: %s", error)
        return earlier[0], "The test sandbox could not be rebuilt for this Refinery version, so the earlier one is used."

    for old in containers.find_images(owner):
        if old != image:
            containers.remove_image(old)

    return image, None
