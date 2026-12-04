"""
Lists and restores the backups the engine makes before writing files.

Two kinds exist under <data folder>/backups/<project_folder>/:
- project sets (v2.0): score_<n>.<timestamp>/ with a manifest.json
- single files (v1.0): files/<dir>/<name>.score_<n>.<timestamp>.bak

A restore is itself a change to the user's files, so the current state
is backed up first; that backup can be restored to undo the restore.
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from file_manager import (
    MANIFEST_NAME,
    SINGLE_FILE_BACKUP_FOLDER,
    create_backup_file,
    create_backup_set,
    get_backup_root,
    replace_file,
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

def get_single_file_source(backup_root, backup_path):
    """files/shop/cart.py.score_80.20261204_1300.bak -> shop/cart.py"""

    relative = backup_path.relative_to(backup_root / SINGLE_FILE_BACKUP_FOLDER)
    source_name = relative.name.rsplit(".score_", 1)[0]

    return (relative.parent / source_name).as_posix()

def get_score(name):
    # "score_85.20261204_1300" or "cart.py.score_85.20261204_1300.bak" -> 85
    label = name.rsplit("score_", 1)[-1].split(".", 1)[0]

    return int(label) if label.isdigit() else None

def list_backups(project_key):
    backup_root = get_backup_root(project_key)
    backups = []

    if not backup_root.is_dir():
        return backups

    for entry in backup_root.iterdir():
        if entry.is_dir() and (entry / MANIFEST_NAME).is_file():
            manifest = read_manifest(entry)
            backups.append({
                "backup_id": entry.name,
                "kind": "project",
                "created": get_created_time(entry),
                "score": manifest.get("score"),
                "files": sorted(manifest["files"]),
                "project_root": manifest.get("project_root")
            })

    single_root = backup_root / SINGLE_FILE_BACKUP_FOLDER

    if single_root.is_dir():
        for entry in single_root.rglob("*.bak"):
            backups.append({
                "backup_id": entry.relative_to(backup_root).as_posix(),
                "kind": "file",
                "created": get_created_time(entry),
                "score": get_score(entry.name),
                "files": [get_single_file_source(backup_root, entry)],
                "project_root": None
            })

    backups.sort(key=lambda backup: backup["created"], reverse=True)

    return backups

def resolve_backup(project_key, backup_id):
    """backup_id comes from the MCP client, so it must stay inside the project's backups."""

    backup_root = get_backup_root(project_key).resolve()
    backup_path = (backup_root / backup_id).resolve()

    if Path(backup_id).is_absolute() or not backup_path.is_relative_to(backup_root) or backup_path == backup_root:
        raise BackupError(f"Not a backup of project {project_key}: {backup_id}")

    if not backup_path.exists():
        raise BackupError(f"Backup not found: {backup_id}")

    return backup_root, backup_path

def restore_project_backup(project_root, project_key, backup_path):
    manifest = read_manifest(backup_path)
    root_path = Path(project_root).resolve()

    if Path(manifest["project_root"]).resolve() != root_path:
        raise BackupError(
            f"This backup was made for {manifest['project_root']}, not for {root_path}."
        )

    files = sorted(manifest["files"])
    existing = [path for path in files if resolve_project_path(root_path, path).is_file()]

    safety_backup = create_backup_set(root_path, project_key, existing) if existing else None

    restore_backup_set(backup_path, root_path)

    return files, safety_backup

def restore_file_backup(project_root, project_key, backup_root, backup_path):
    relative_path = get_single_file_source(backup_root, backup_path)
    file_path = resolve_project_path(project_root, relative_path)

    safety_backup = None

    if file_path.is_file():
        safety_backup = create_backup_file(str(file_path), project_root, project_key=project_key)

    file_path.parent.mkdir(parents=True, exist_ok=True)
    replace_file(file_path, source_path=backup_path)

    return [relative_path], safety_backup

def restore_backup(project_root, project_key, backup_id):
    backup_root, backup_path = resolve_backup(project_key, backup_id)

    if backup_path.is_dir():
        if not (backup_path / MANIFEST_NAME).is_file():
            raise BackupError(f"Not a backup set: {backup_id}")

        files, safety_backup = restore_project_backup(project_root, project_key, backup_path)
    else:
        if not backup_path.name.endswith(".bak"):
            raise BackupError(f"Not a backup file: {backup_id}")

        files, safety_backup = restore_file_backup(project_root, project_key, backup_root, backup_path)

    logger.info("Backup restored: %s | Files: %s", backup_id, files)

    return {
        "status": "restored",
        "backup_id": backup_id,
        "restored_files": files,
        # The state before the restore, so the restore can be undone.
        "safety_backup_id": Path(safety_backup).relative_to(get_backup_root(project_key)).as_posix() if safety_backup else None
    }
