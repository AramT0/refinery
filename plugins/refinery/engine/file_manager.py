import io
import os
import json
import codecs
import tokenize
import uuid
import shutil
import logging
import hashlib
from pathlib import Path
from datetime import datetime
from config import get_data_dir
from reporting import get_project_folder_name

logger = logging.getLogger(__name__)

BACKUP_DIR = "backups"
MANIFEST_NAME = "manifest.json"
SINGLE_FILE_BACKUP_FOLDER = "files"

class SourceEncodingError(ValueError):
    pass

def detect_encoding(raw_bytes):
    """
    Python's own rules: a UTF-8 BOM gives "utf-8-sig", a coding
    declaration in the first two lines gives its encoding, and
    everything else is UTF-8.
    """

    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw_bytes).readline)
    except SyntaxError as error:
        raise SourceEncodingError(f"Unknown source encoding: {error}") from error

    return encoding

def read_source_code(source_file_path):
    # Decoding the bytes directly keeps the original line endings
    # (LF or CRLF), so the hash reflects the exact file content on disk.
    raw_bytes = Path(source_file_path).read_bytes()

    try:
        encoding = detect_encoding(raw_bytes)
        return raw_bytes.decode(encoding)
    except (SourceEncodingError, UnicodeDecodeError) as error:
        raise SourceEncodingError(
            f"File cannot be read: {source_file_path} ({error}). "
            "Save it as UTF-8 or declare its encoding (# -*- coding: ... -*-)."
        ) from error

def choose_encoding(source_code, existing_path=None):
    """
    The encoding a file is written back with: the coding declaration of
    the new code if it has one, otherwise UTF-8, keeping the BOM when the
    existing file has one.
    """

    encoding = detect_encoding(source_code.encode("utf-8"))

    if encoding == "utf-8" and existing_path is not None and Path(existing_path).is_file():
        with open(existing_path, "rb") as file:
            if file.read(len(codecs.BOM_UTF8)) == codecs.BOM_UTF8:
                encoding = "utf-8-sig"

    return encoding

def encode_source_code(source_code, encoding, file_path):
    try:
        return source_code.encode(encoding)
    except UnicodeEncodeError as error:
        raise SourceEncodingError(
            f"The new code has characters that {encoding} cannot store: {file_path}"
        ) from error

def write_source_code(source_file_path, source_code, encoding=None):
    encoding = encoding or choose_encoding(source_code, source_file_path)

    # Encoded before the file is opened, so an encoding error never
    # leaves an empty file behind.
    data = encode_source_code(source_code, encoding, source_file_path)

    with open(source_file_path, "wb") as file:
        file.write(data)

    logger.debug(
        "Source code written to: %s",
        source_file_path
    )

def get_backup_root(project_key):
    # Backups are kept in the data folder, never inside the user's project.
    return get_data_dir() / BACKUP_DIR / get_project_folder_name(project_key)

def create_backup_file(source_file_path, project_root, score=None, project_key=None):
    """
    Single file backup (v1.0):
    <data folder>/backups/<project_folder>/files/<relative dir>/<name>.score_<n>.<timestamp>.bak
    Without a project key, the project folder name is used.
    """

    source_path = Path(source_file_path).resolve()
    root_path = Path(project_root).resolve()

    if not source_path.is_relative_to(root_path):
        raise ValueError("Source file is outside the project directory.")

    relative_path = source_path.relative_to(root_path)

    backup_dir = (
        get_backup_root(project_key or root_path.name)
        / SINGLE_FILE_BACKUP_FOLDER
        / relative_path.parent
    )

    backup_dir.mkdir(parents=True, exist_ok=True)

    source_name = source_path.name
    source_content = source_path.read_bytes()

    for existing_backup in sorted(backup_dir.iterdir()):

        if not existing_backup.is_file():
            continue

        if not existing_backup.name.startswith(f"{source_name}.score_"):
            continue

        if existing_backup.suffix != ".bak":
            continue

        if existing_backup.read_bytes() == source_content:

            logger.info(
                "Existing backup reused: %s",
                existing_backup
            )

            return str(existing_backup)

    score_label = score if score is not None else "unknown"

    timestamp = datetime.now().strftime("%Y%m%d_%H%M")

    backup_name = f"{source_name}.score_{score_label}.{timestamp}"

    backup_path = backup_dir / f"{backup_name}.bak"

    counter = 1

    while backup_path.exists():

        backup_path = backup_dir / f"{backup_name}_{counter}.bak"

        counter += 1

    shutil.copy2(source_path, backup_path)

    logger.info("Backup created: %s", backup_path)

    return str(backup_path)

def restore_backup(backup_path, source_file_path):
    shutil.copy2(backup_path, source_file_path)

    logger.info(
        "Source code restored from backup: %s",
        backup_path
    )

def match_line_endings(new_code, reference_code):
    normalized_code = new_code.replace("\r\n", "\n")

    if "\r\n" in reference_code:
        return normalized_code.replace("\n", "\r\n")

    return normalized_code

def calculate_code_hash(source_code):
    return hashlib.sha256(
        source_code.encode("utf-8")
    ).hexdigest()

# ---------------------------------------------------------------------
# Project files (v2.0)
# ---------------------------------------------------------------------

def resolve_project_path(project_root, relative_path):
    # Paths come from manifests and MCP payloads, so a path such as
    # "../outside.py" or an absolute path must never leave the project.
    root_path = Path(project_root).resolve()
    file_path = (root_path / relative_path).resolve()

    if Path(relative_path).is_absolute() or not file_path.is_relative_to(root_path):
        raise ValueError(f"Path is outside the project directory: {relative_path}")

    return file_path

def create_manifest(project_root, relative_paths):
    """
    Returns {relative_path: sha256} for the given project files.
    Used to detect changes made after a proposal was created.
    """

    return {
        relative_path: calculate_code_hash(
            read_source_code(resolve_project_path(project_root, relative_path))
        )
        for relative_path in sorted(relative_paths)
    }

def find_changed_files(project_root, manifest):
    changed_files = []

    for relative_path, expected_hash in manifest.items():
        file_path = resolve_project_path(project_root, relative_path)

        if not file_path.is_file():
            changed_files.append(relative_path)
            continue

        if calculate_code_hash(read_source_code(file_path)) != expected_hash:
            changed_files.append(relative_path)

    return changed_files

def create_backup_set(project_root, project_key, relative_paths, score=None):
    """
    Copies all given project files into one backup set:
    <data folder>/backups/<project_folder>/score_<n>.<timestamp>/
    The set contains a manifest.json, so it can be restored as a whole.
    Backups are kept outside the user's project.
    """

    score_label = score if score is not None else "unknown"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    set_name = f"score_{score_label}.{timestamp}"

    parent_dir = get_backup_root(project_key)
    backup_set_path = parent_dir / set_name

    counter = 1

    while backup_set_path.exists():
        backup_set_path = parent_dir / f"{set_name}_{counter}"
        counter += 1

    manifest = create_manifest(project_root, relative_paths)

    for relative_path in manifest:
        destination = backup_set_path / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(resolve_project_path(project_root, relative_path), destination)

    manifest_content = {
        "project_root": str(Path(project_root).resolve()),
        "project_key": project_key,
        "score": score,
        "files": manifest
    }

    (backup_set_path / MANIFEST_NAME).write_text(
        json.dumps(manifest_content, indent=4, sort_keys=True),
        encoding="utf-8"
    )

    logger.info(
        "Backup set created with %s files: %s",
        len(manifest),
        backup_set_path
    )

    return str(backup_set_path)

def replace_file(file_path, content=None, source_path=None):
    """
    Writes a file through a temporary file and os.replace, so a failure
    while writing never leaves a half-written source file behind.
    """

    # A unique name never collides with an existing user file.
    temporary_path = file_path.with_name(
        f".{file_path.name}.{uuid.uuid4().hex}.tmp"
    )

    try:
        if source_path is not None:
            shutil.copy2(source_path, temporary_path)
        else:
            write_source_code(
                temporary_path,
                content,
                choose_encoding(content, file_path)
            )

            # Keeps permissions such as the executable bit of a script.
            # (On Windows the mode is only the read-only flag.)
            if os.name != "nt" and file_path.exists():
                shutil.copymode(file_path, temporary_path)

        os.replace(temporary_path, file_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()

def restore_backup_set(backup_set_path, project_root):
    """
    Restores every file of a backup set into the project and verifies
    the restored content against the manifest.
    """

    backup_path = Path(backup_set_path)

    manifest_content = json.loads(
        (backup_path / MANIFEST_NAME).read_text(encoding="utf-8")
    )

    manifest = manifest_content["files"]

    for relative_path in manifest:
        file_path = resolve_project_path(project_root, relative_path)
        file_path.parent.mkdir(parents=True, exist_ok=True)

        replace_file(
            file_path,
            source_path=resolve_project_path(backup_path, relative_path)
        )

    changed_files = find_changed_files(project_root, manifest)

    if changed_files:
        raise RuntimeError(
            f"Backup restore could not be verified for: {changed_files}"
        )

    logger.info(
        "Backup set restored with %s files: %s",
        len(manifest),
        backup_set_path
    )

def write_project_files(project_root, contents):
    """
    Replaces several existing project files. contents: {relative_path: code}.
    Each file keeps its original line endings.
    Callers must create a backup set first and restore it on failure.
    Only existing files can be written, because a backup set cannot
    remove files that did not exist before.
    """

    for relative_path in contents:
        if not resolve_project_path(project_root, relative_path).is_file():
            raise FileNotFoundError(f"Project file not found: {relative_path}")

    prepared = {}

    # Every file is prepared first, so an encoding problem in one file
    # stops the run before any file is written.
    for relative_path, content in sorted(contents.items()):
        file_path = resolve_project_path(project_root, relative_path)
        content = match_line_endings(content, read_source_code(file_path))
        encode_source_code(content, choose_encoding(content, file_path), file_path)
        prepared[file_path] = content

    for file_path, content in prepared.items():
        replace_file(file_path, content=content)

    logger.info("Project files written: %s", sorted(contents))
