"""
The Docker image a project's tests run in, for any language.

A language says how the image is made (ImageRecipe). Its name holds a
fingerprint of the recipe, the project and Refinery's version, so changed
packages or a new release lead to a new image, with a fresh base. The
project's previous image is then removed. Labels say what an image belongs to.

Images of other versions and of deleted projects stay until the user has them
removed (workflows/docker_cleanup.py). After a build, and in check_setup, the
user hears about them.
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
# On every image Refinery made, also before the other labels existed.
MADE_BY_REFINERY = {"refinery.sandbox": "1"}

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

def to_megabytes(size):
    return round(size / 1024 ** 2)

def find_outdated_reason(labels):
    """Why no run will use an image again, or None."""

    version = labels.get("refinery.version")

    if version is None:
        return "made by a Refinery version before 0.50.0"

    if version != get_engine_version():
        return f"made by another Refinery version ({version})"

    return None if Path(labels.get("refinery.path", "")).is_dir() else "its project folder no longer exists"

def find_refinery_images(containers):
    """Every image Refinery made, for the user: name, project, size_mb, created and outdated_reason."""

    return [
        {
            "name": image["name"],
            "project": image["labels"].get("refinery.path"),
            "size_mb": to_megabytes(image["size"]),
            "created": image["created"][:10],
            "outdated_reason": find_outdated_reason(image["labels"])
        }
        for image in containers.list_images()
    ]

def describe_outdated_images(containers):
    """A sentence for the user when there is something to clean up, or None."""

    outdated = [image for image in find_refinery_images(containers) if image["outdated_reason"]]

    if not outdated:
        return None

    count = f"{len(outdated)} outdated Docker image{'s' if len(outdated) > 1 else ''} of Refinery"

    return (
        f"{count} {'are' if len(outdated) > 1 else 'is'} on this computer "
        f"(up to {sum(image['size_mb'] for image in outdated)} MB). clean_up_docker can remove them."
    )

def ensure_project_image(project_root, recipe, build_timeout, containers):
    """
    Builds the project's image when it does not exist yet. Returns (image,
    notes); notes: what the user should know, only after a build was tried.
    """

    containers.check_available()

    files = [part for name, content in sorted(recipe.files.items()) for part in (name, content)]
    content = get_fingerprint(recipe.base_image, recipe.steps, *files)
    version = get_engine_version()
    root = Path(project_root).resolve()
    project = get_fingerprint(os.path.normcase(root))
    owner = {"refinery.kind": recipe.name, "refinery.project": project}
    same_content = {**owner, "refinery.recipe": content}
    labels = {**MADE_BY_REFINERY, **same_content, "refinery.version": version, "refinery.path": str(root)}
    image = f"{recipe.name}:{get_fingerprint(content, project, version)}"

    if containers.image_exists(image):
        return image, []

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
        earlier = containers.find_images(same_content)

        if not earlier:
            raise

        logger.warning("Using an earlier sandbox image: %s", error)
        return earlier[0], ["The test sandbox could not be rebuilt for this Refinery version, so the earlier one is used."]

    for old in containers.find_images(owner):
        if old != image:
            containers.remove_image(old)

    notice = describe_outdated_images(containers)

    return image, [notice] if notice else []
