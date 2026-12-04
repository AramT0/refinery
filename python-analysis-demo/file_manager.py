import os
import shutil
import logging
import hashlib
from pathlib import Path
from datetime import datetime

logger = logging.getLogger(__name__)

def read_source_code(source_file_path):
    # newline="" keeps the original line endings (LF or CRLF),
    # so the hash reflects the exact file content on disk.
    with open(source_file_path, "r", encoding="utf-8", newline="") as file:
        source_code = file.read()
        return source_code

def write_source_code(source_file_path, source_code):
    # newline="" prevents Windows from converting LF to CRLF.
    with open(source_file_path, "w", encoding="utf-8", newline="") as file:
        file.write(source_code)

    logger.debug(
        "Source code written to: %s",
        source_file_path
    )

def create_backup_file(source_file_path, project_root, score=None):

    source_path = Path(source_file_path).resolve()
    root_path = Path(project_root).resolve()

    if not source_path.is_relative_to(root_path):
        raise ValueError("Source file is outside the project directory.")

    relative_path = source_path.relative_to(root_path)

    backup_dir = root_path / "backups" / relative_path.parent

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