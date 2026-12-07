"""
Lists and restores the backups the engine makes before writing files.

Each backup set is a folder <project>/.refinery/backups/score_<n>.<timestamp>/
with a manifest.json and the files as they were.

A restore is itself a change to the user's files, so the current state
is backed up first; that backup can be restored to undo the restore.
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from file_manager import (
    MANIFEST_NAME,
    create_backup_set,
    get_backup_root,
    resolve_project_path,
    restore_backup_set
)

logger = logging.getLogger(__name__)

class BackupError(ValueError):
    pass

def get_created_time(path):
    return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")

def read_manifest(backup_set_path):
    return json.loads((backup_set_path / MANIFEST_NAME).read_text(encoding="utf-8"))

def list_backups(project_root):
    backups = []

    for entry in get_backup_root(project_root).iterdir():
        if entry.is_dir() and (entry / MANIFEST_NAME).is_file():
            manifest = read_manifest(entry)
            backups.append({
                "backup_id": entry.name,
                "created": get_created_time(entry),
                "score": manifest.get("score"),
                "files": sorted(manifest["files"])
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

    files = sorted(read_manifest(backup_path)["files"])
    existing = [path for path in files if resolve_project_path(root_path, path).is_file()]

    safety_backup = create_backup_set(root_path, existing) if existing else None

    restore_backup_set(backup_path, root_path)

    logger.info("Backup restored: %s | Files: %s", backup_id, files)

    return {
        "status": "restored",
        "backup_id": backup_id,
        "restored_files": files,
        # The state before the restore, so the restore can be undone.
        "safety_backup_id": Path(safety_backup).relative_to(backup_root).as_posix() if safety_backup else None
    }
