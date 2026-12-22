"""
Lists and restores the backups the engine makes before writing files.

Each backup set is a folder <project>/.refinery/backups/score_<n>.<timestamp>/
with a manifest.json and the files as they were.

A restore is itself a change to the user's files, so the current state
is backed up first; that backup can be restored to undo the restore.
"""

import logging
from datetime import datetime
from pathlib import Path
from services.file_manager import (
    MANIFEST_NAME,
    BackupIntegrityError,
    calculate_file_hash,
    create_backup_set,
    get_backup_root,
    read_backup_manifest,
    record_created_files,
    resolve_project_path,
    restore_backup_set
)

logger = logging.getLogger(__name__)

class BackupError(ValueError):
    pass

def get_created_time(path):
    return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")

def list_backups(project_root):
    """The backup sets, newest first; one with an unusable manifest is marked as damaged."""

    backups = []

    for entry in get_backup_root(project_root).iterdir():
        if entry.is_dir() and (entry / MANIFEST_NAME).is_file():
            try:
                manifest = read_backup_manifest(entry)
            except BackupIntegrityError as error:
                logger.warning("%s", error)
                manifest = None

            backups.append({
                "backup_id": entry.name,
                "created": get_created_time(entry),
                "score": manifest.get("score") if manifest else None,
                "files": sorted(manifest["files"]) if manifest else [],
                "damaged": manifest is None
            })

    backups.sort(key=lambda backup: backup["created"], reverse=True)

    return backups

def resolve_backup(project_root, backup_id):
    """backup_id comes from the MCP client, so it must stay inside the project's backups."""

    backup_root = get_backup_root(project_root).resolve()
    backup_path = (backup_root / backup_id).resolve()

    if Path(backup_id).is_absolute() or not backup_path.is_relative_to(backup_root) or backup_path == backup_root:
        raise BackupError(f"Not a backup of this project: {backup_id}")

    if not (backup_path / MANIFEST_NAME).is_file():
        raise BackupError(f"Backup not found: {backup_id}")

    return backup_root, backup_path

def restore_backup(project_root, backup_id):
    backup_root, backup_path = resolve_backup(project_root, backup_id)
    root_path = Path(project_root).resolve()

    manifest = read_backup_manifest(backup_path)
    files = sorted(manifest["files"])
    existing = [path for path in files if resolve_project_path(root_path, path).is_file()]
    # Files the restore removes again (see restore_backup_set) are backed
    # up too, so undoing the restore brings them back.
    removable = [
        path for path in manifest.get("created", {})
        if path not in manifest["files"] and resolve_project_path(root_path, path).is_file()
    ]

    # Always made, even when no file exists yet: undoing the restore must
    # remove the files it creates (TX-07).
    safety_backup = create_backup_set(root_path, existing + removable)

    result = restore_backup_set(backup_path, root_path)

    created = {
        path: calculate_file_hash(resolve_project_path(root_path, path))
        for path in files if path not in existing
    }
    record_created_files(safety_backup, created)

    logger.info("Backup restored: %s | Files: %s", backup_id, files)

    return {
        "status": "restored",
        "backup_id": backup_id,
        "restored_files": files,
        "removed_files": result["removed"],
        # Created by the change, but edited since: never removed.
        "kept_files": result["kept"],
        # The state before the restore, so the restore can be undone.
        "safety_backup_id": Path(safety_backup).relative_to(backup_root).as_posix()
    }
