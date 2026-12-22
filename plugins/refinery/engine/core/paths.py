"""Which folders and files are left out of a project, in every language."""

import fnmatch

EXCLUDED_DIRECTORIES = {
    "venv",
    "env",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "site-packages"
}

def is_excluded_directory(directory_path):
    name = directory_path.name

    if name.startswith("."):
        return True

    if name in EXCLUDED_DIRECTORIES:
        return True

    # Symbolic links and Windows junctions could point outside
    # the project root, so they are never followed.
    if directory_path.is_symlink() or directory_path.is_junction():
        return True

    return False

def is_excluded_file(relative_path, exclude_patterns):
    """
    exclude_patterns are glob patterns on paths relative to the project
    root, e.g. "typing_tests/*", "*/migrations/*" or "docs/conf.py".
    A plain folder name such as "docs" excludes everything in it.
    "*" also matches "/", so "docs/*" covers nested folders too.
    """

    for pattern in exclude_patterns:
        pattern = pattern.strip().rstrip("/")

        if not pattern:
            continue

        if fnmatch.fnmatchcase(relative_path, pattern):
            return True

        if relative_path.startswith(pattern + "/"):
            return True

    return False
