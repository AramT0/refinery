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
from core.config import get_project_data_dir

logger = logging.getLogger(__name__)

BACKUP_DIR = "backups"
MANIFEST_NAME = "manifest.json"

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

def get_backup_root(project_root):
    return get_project_data_dir(project_root, BACKUP_DIR)

def match_line_endings(new_code, reference_code):
    normalized_code = new_code.replace("\r\n", "\n")

    if "\r\n" in reference_code:
        return normalized_code.replace("\n", "\r\n")

    return normalized_code

def calculate_code_hash(source_code):
    return hashlib.sha256(
        source_code.encode("utf-8")
    ).hexdigest()

def resolve_project_path(project_root, relative_path):
    # Paths come from manifests and MCP payloads, so a path such as
    # "../outside.py" or an absolute path must never leave the project.
    root_path = Path(project_root).resolve()
    file_path = (root_path / relative_path).resolve()

    if Path(relative_path).is_absolute() or not file_path.is_relative_to(root_path):
        raise ValueError(f"Path is outside the project directory: {relative_path}")

    return file_path

def read_project_file(project_root, relative_path):
    return read_source_code(resolve_project_path(project_root, relative_path))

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

        try:
            current_hash = calculate_code_hash(read_source_code(file_path))
        except SourceEncodingError:
            # A file that can no longer be read has changed.
            changed_files.append(relative_path)
            continue

        if current_hash != expected_hash:
            changed_files.append(relative_path)

    return changed_files

# Manifest version 2 adds the exact bytes of every copy (raw_hashes), so
# a damaged copy is found before anything is restored (TX-03), and the
# files that did not exist when the set was made (created), so undoing
# removes them again (TX-07). Version 1 sets (no "version") still restore.
MANIFEST_VERSION = 2

class BackupIntegrityError(RuntimeError):
    """A backup set that cannot be restored as a whole; nothing was changed."""

def calculate_file_hash(file_path):
    """sha256 of a file's exact bytes, unlike calculate_code_hash."""

    return hashlib.sha256(Path(file_path).read_bytes()).hexdigest()

def create_backup_set(project_root, relative_paths, score=None, created=None):
    """
    Copies all given project files into one backup set:
    <project>/.refinery/backups/score_<n>.<timestamp>/
    The set contains a manifest.json, so it can be restored as a whole.
    created: {relative_path: raw hash} of files the coming change will
    create; see record_created_files.
    """

    score_label = score if score is not None else "unknown"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    set_name = f"score_{score_label}.{timestamp}"

    parent_dir = get_backup_root(project_root)
    backup_set_path = parent_dir / set_name

    counter = 1

    while backup_set_path.exists():
        backup_set_path = parent_dir / f"{set_name}_{counter}"
        counter += 1

    backup_set_path.mkdir(parents=True)

    manifest = create_manifest(project_root, relative_paths)
    raw_hashes = {}

    for relative_path in manifest:
        destination = backup_set_path / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(resolve_project_path(project_root, relative_path), destination)
        # The copy itself is hashed: it is what a restore will write.
        raw_hashes[relative_path] = calculate_file_hash(destination)

    write_manifest(backup_set_path, {
        "version": MANIFEST_VERSION,
        "score": score,
        "files": manifest,
        "raw_hashes": raw_hashes,
        "created": dict(created or {})
    })

    logger.info(
        "Backup set created with %s files: %s",
        len(manifest),
        backup_set_path
    )

    return str(backup_set_path)

def write_manifest(backup_set_path, manifest_content):
    write_bytes_atomically(
        Path(backup_set_path) / MANIFEST_NAME,
        json.dumps(manifest_content, indent=4, sort_keys=True).encode("utf-8")
    )

def read_backup_manifest(backup_set_path):
    """The manifest of a backup set; BackupIntegrityError when it is unusable."""

    path = Path(backup_set_path) / MANIFEST_NAME

    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise BackupIntegrityError(f"The backup manifest {path} cannot be read ({error}). Nothing was restored.") from error

    if (
        not isinstance(content, dict)
        or not isinstance(content.get("files"), dict)
        or not isinstance(content.get("raw_hashes", {}), dict)
        or not isinstance(content.get("created", {}), dict)
    ):
        raise BackupIntegrityError(f"The backup manifest {path} is not valid. Nothing was restored.")

    return content

def record_created_files(backup_set_path, created):
    """
    Adds files a change created after the backup set was made: undoing
    the change with this set removes them again, as long as they still
    hold exactly what was created (TX-07).
    """

    if not created:
        return

    content = read_backup_manifest(backup_set_path)
    content["version"] = MANIFEST_VERSION
    content["created"] = {**content.get("created", {}), **created}
    write_manifest(backup_set_path, content)

def write_bytes_atomically(file_path, data):
    file_path = Path(file_path)
    temporary_path = file_path.with_name(f".{file_path.name}.{uuid.uuid4().hex}.tmp")

    try:
        temporary_path.write_bytes(data)
        os.replace(temporary_path, file_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()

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

def find_backup_problems(backup_path, manifest_content):
    """Why the copies of a backup set cannot be trusted, or an empty list."""

    problems = []
    raw_hashes = manifest_content.get("raw_hashes")

    for relative_path, text_hash in sorted(manifest_content["files"].items()):
        try:
            copy_path = resolve_project_path(backup_path, relative_path)
        except ValueError as error:
            problems.append(f"{relative_path}: {error}")
            continue

        if not copy_path.is_file():
            problems.append(f"{relative_path}: the copy is missing")
            continue

        try:
            if raw_hashes is not None:
                # Version 2: the exact bytes, so a changed BOM is found too.
                matches = calculate_file_hash(copy_path) == raw_hashes.get(relative_path)
            else:
                matches = calculate_code_hash(read_source_code(copy_path)) == text_hash
        except (OSError, SourceEncodingError) as error:
            problems.append(f"{relative_path}: {error}")
            continue

        if not matches:
            problems.append(f"{relative_path}: the copy was changed")

    return problems

def restore_backup_set(backup_set_path, project_root, expected_current=None):
    """
    Restores every file of a backup set into the project, or none (TX-03):
    every copy is checked before the first file is written, and when a
    write fails, the files already written get their previous content
    back. Files the set lists as created are removed again when they
    still hold exactly what was created; changed ones are kept.

    expected_current: {relative_path: raw hash} the engine wrote, for
    undoing the engine's own change (TX-02). A file is then restored only
    when it still holds exactly that; one that already holds the backup's
    content is left alone, and any other (an edit saved while the engine
    worked) is kept, never overwritten.

    Returns {"restored": [...], "removed": [...], "kept": [...]}.
    """

    backup_path = Path(backup_set_path)
    manifest_content = read_backup_manifest(backup_path)
    manifest = dict(manifest_content["files"])

    problems = find_backup_problems(backup_path, manifest_content)

    if problems:
        raise BackupIntegrityError(
            f"The backup set {backup_path.name} is damaged, so nothing was restored: "
            + "; ".join(problems[:10])
        )

    to_remove = []
    kept = []

    if expected_current is not None:
        raw_hashes = manifest_content.get("raw_hashes", {})

        for relative_path in sorted(manifest):
            file_path = resolve_project_path(project_root, relative_path)
            current = calculate_file_hash(file_path) if file_path.is_file() else None

            if current == expected_current.get(relative_path):
                continue

            del manifest[relative_path]

            if current is None or current != raw_hashes.get(relative_path):
                kept.append(relative_path)

    for relative_path, created_hash in sorted(manifest_content.get("created", {}).items()):
        if relative_path in manifest:
            continue

        file_path = resolve_project_path(project_root, relative_path)

        if not file_path.is_file():
            continue

        if calculate_file_hash(file_path) == created_hash:
            to_remove.append(relative_path)
        else:
            # Changed since it was created: it may hold the user's work.
            kept.append(relative_path)

    # The previous content of every file this restore touches, so a
    # failure halfway can put each one back.
    previous = {}

    for relative_path in [*manifest, *to_remove]:
        file_path = resolve_project_path(project_root, relative_path)
        previous[relative_path] = file_path.read_bytes() if file_path.is_file() else None

    touched = []

    try:
        for relative_path in manifest:
            file_path = resolve_project_path(project_root, relative_path)
            file_path.parent.mkdir(parents=True, exist_ok=True)
            touched.append(relative_path)
            replace_file(file_path, source_path=resolve_project_path(backup_path, relative_path))

        for relative_path in to_remove:
            touched.append(relative_path)
            resolve_project_path(project_root, relative_path).unlink()
    except BaseException:
        logger.error("Restore of %s failed; putting back the files already written.", backup_path)
        put_back(project_root, touched, previous)
        raise

    raw_hashes = manifest_content.get("raw_hashes")

    if raw_hashes is not None and raw_hashes:
        changed_files = [
            relative_path for relative_path in manifest
            if calculate_file_hash(resolve_project_path(project_root, relative_path)) != raw_hashes[relative_path]
        ]
    else:
        changed_files = find_changed_files(project_root, manifest)

    if changed_files:
        raise RuntimeError(
            f"Backup restore could not be verified for: {changed_files}"
        )

    if kept:
        logger.warning("Files created by the change were edited since, so they were kept: %s", kept)

    logger.info(
        "Backup set restored with %s files: %s",
        len(manifest),
        backup_set_path
    )

    return {"restored": sorted(manifest), "removed": to_remove, "kept": kept}

def put_back(project_root, relative_paths, previous):
    """Gives files their previous content back; a file that did not exist is removed."""

    for relative_path in reversed(relative_paths):
        file_path = resolve_project_path(project_root, relative_path)

        try:
            if previous[relative_path] is None:
                file_path.unlink(missing_ok=True)
            else:
                write_bytes_atomically(file_path, previous[relative_path])
        except OSError as error:
            logger.error("Could not put back %s: %s", relative_path, error)

class SourceChangedError(RuntimeError):
    """A project file changed after the engine read it; it is not written."""

def prepare_project_files(project_root, contents, expected_hashes=None):
    """
    The exact bytes each file will get: {relative_path: bytes}. Each file
    keeps its original line endings and encoding. Every file is prepared
    before any is written, so an encoding problem stops the run first.
    expected_hashes: {relative_path: code hash} the change was made from;
    a file that no longer has it raises SourceChangedError (TX-02).
    """

    prepared = {}

    for relative_path, content in sorted(contents.items()):
        file_path = resolve_project_path(project_root, relative_path)

        # Only existing files can be written: a backup set made before
        # the change could not remove a file the change created.
        if not file_path.is_file():
            raise FileNotFoundError(f"Project file not found: {relative_path}")

        current = read_source_code(file_path)

        if expected_hashes is not None and calculate_code_hash(current) != expected_hashes[relative_path]:
            raise SourceChangedError(f"{relative_path} changed after it was read; it was not written.")

        content = match_line_endings(content, current)
        prepared[relative_path] = encode_source_code(content, choose_encoding(content, file_path), file_path)

    return prepared

def write_prepared_files(project_root, prepared, expected_hashes=None, written=None):
    """
    Writes prepared bytes. Each file is checked against expected_hashes
    again right before it is replaced, so an edit saved while the engine
    worked is never overwritten (the window between that check and the
    replace stays). written, a dict, receives {relative_path: raw hash}
    of every file written so far, also when a later file fails.
    """

    written = {} if written is None else written

    for relative_path, data in prepared.items():
        file_path = resolve_project_path(project_root, relative_path)

        if expected_hashes is not None:
            try:
                current_hash = calculate_code_hash(read_source_code(file_path))
            except (OSError, SourceEncodingError):
                current_hash = None

            if current_hash != expected_hashes[relative_path]:
                raise SourceChangedError(f"{relative_path} changed while the engine worked; it was not written.")

        mode = file_path.stat().st_mode
        write_bytes_atomically(file_path, data)

        # Keeps permissions such as the executable bit of a script.
        if os.name != "nt":
            os.chmod(file_path, mode)

        written[relative_path] = hashlib.sha256(data).hexdigest()

    logger.info("Project files written: %s", sorted(written))

    return written

def write_project_files(project_root, contents, expected_hashes=None, written=None):
    """
    Replaces several existing project files. contents: {relative_path: code}.
    Callers must create a backup set first and restore it on failure.
    Returns {relative_path: raw hash} of what was written.
    """

    prepared = prepare_project_files(project_root, contents, expected_hashes)

    return write_prepared_files(project_root, prepared, expected_hashes, written)

# ---------------------------------------------------------------------
# A change that is being written (TX-10)
# ---------------------------------------------------------------------

# While a change is written and checked, this record says which backup
# set undoes it and what the engine wrote. A run that ends normally
# removes it; one that is killed leaves it, and the next run finds it.
PENDING_CHANGE_NAME = "pending_change.json"

def get_pending_change_path(project_root):
    return get_project_data_dir(project_root) / PENDING_CHANGE_NAME

def start_pending_change(project_root, backup_set_path, targets):
    """targets: {relative_path: raw hash} the change will write."""

    write_bytes_atomically(get_pending_change_path(project_root), json.dumps({
        "backup_set": Path(backup_set_path).name,
        "targets": targets,
        "started": datetime.now().isoformat(timespec="seconds")
    }, indent=4).encode("utf-8"))

def finish_pending_change(project_root):
    get_pending_change_path(project_root).unlink(missing_ok=True)

def recover_interrupted_change(project_root):
    """
    Undoes a change that was interrupted while it was written or checked,
    before anything else runs on the project. Only files that still hold
    the original or exactly what the engine wrote are restored; a file
    edited since is kept as it is. Returns None when there was nothing
    to recover, else {"backup_set", "restored", "kept"}.
    """

    path = get_pending_change_path(project_root)

    if not path.is_file():
        return None

    try:
        pending = json.loads(path.read_text(encoding="utf-8"))
        backup_set_path = get_backup_root(project_root) / pending["backup_set"]
        targets = dict(pending["targets"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise BackupIntegrityError(
            f"A change to this project was interrupted, and its record {path} cannot be read ({error}). "
            "Check the project's files (the backups are listed by list_backups), then delete that file."
        ) from error

    logger.warning("Recovering a change that was interrupted: backup set %s", backup_set_path.name)

    try:
        result = restore_backup_set(backup_set_path, project_root, expected_current=targets)
    except BackupIntegrityError as error:
        raise BackupIntegrityError(
            f"A change to this project was interrupted and could not be undone automatically: {error} "
            f"Check the project's files, then delete {path}."
        ) from error

    path.unlink(missing_ok=True)

    return {"backup_set": backup_set_path.name, "restored": result["restored"], "kept": result["kept"]}
