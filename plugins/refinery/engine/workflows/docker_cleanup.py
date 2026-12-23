"""Lists the Docker images Refinery made, and removes those the user chose."""

from services.project_image import find_refinery_images, to_megabytes

def clean_up_images(containers, names=None):
    """
    Without names: only the list, each image with why it is outdated. With
    names: removes these, all of which must be images Refinery made.
    """

    containers.check_available()
    images = {image["name"]: image for image in find_refinery_images(containers)}

    if names is None:
        outdated = [image for image in images.values() if image["outdated_reason"]]

        return {
            "status": "listed",
            "images": list(images.values()),
            "outdated_count": len(outdated),
            # Docker counts shared parts in every image, so less than this gets free.
            "outdated_size_mb": sum(image["size_mb"] for image in outdated)
        }

    foreign = [name for name in names if name not in images]

    if foreign:
        raise ValueError(f"These are not images made by Refinery, so nothing was removed: {', '.join(foreign)}")

    problems = {name: containers.remove_image(name) for name in names}
    removed = [name for name, problem in problems.items() if problem is None]

    return {
        "status": "removed",
        "removed": removed,
        "removed_size_mb": sum(images[name]["size_mb"] for name in removed),
        "not_removed": {name: problem for name, problem in problems.items() if problem is not None}
    }
