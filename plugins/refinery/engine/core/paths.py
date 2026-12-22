"""Which folders and files are left out of a project, in every language."""

import fnmatch

EXCLUDED_DIRECTORIES = {
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "site-packages"
}

# Usual names of a folder with installed packages, but also of ordinary
# code. A real environment holds one of these (venv, conda).
ENVIRONMENT_NAMES = {"venv", "env"}
ENVIRONMENT_MARKERS = ("pyvenv.cfg", "conda-meta")

def is_excluded_directory(directory_path):
    name = directory_path.name

    if name.startswith("."):
        return True

    if name in EXCLUDED_DIRECTORIES:
        return True

    if name in ENVIRONMENT_NAMES and any((directory_path / marker).exists() for marker in ENVIRONMENT_MARKERS):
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

def get_project_folder_name(project_key: str) -> str:

    safe_characters = "abcdefghijklmnopqrstuvwxyz0123456789_-"

    folder_name = ""

    for character in project_key:

        if character in safe_characters:
            folder_name += character

        else:
            folder_name += f"%{ord(character):02X}"

    reserved_names = {
        "con", "prn", "aux", "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10))
    }

    if folder_name.lower() in reserved_names:
        folder_name = f"%{ord(folder_name[0]):02X}" + folder_name[1:]

    if not folder_name or len(folder_name) > 255:
        raise ValueError("Invalid project folder name length.")

    return folder_name
