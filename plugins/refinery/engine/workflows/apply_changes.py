"""
Writes accepted changes into the project, and undoes them when they make it worse.
"""

import hashlib
import logging
from core.progress import report_progress
from services.file_manager import (
    SourceChangedError,
    create_backup_set,
    find_changed_files,
    finish_pending_change,
    prepare_project_files,
    read_backup_manifest,
    restore_backup_set,
    start_pending_change,
    write_prepared_files
)
from project.scoring import find_regression
from workflows.analyze import run_project_analysis, scan_project

logger = logging.getLogger(__name__)

def back_up_and_prepare(project_root, candidates, expected, score):
    """
    Backs up the files and prepares their new content. Returns
    (backup_path, prepared), or None when a file no longer has the
    content in expected ({path: hash}), which the candidates were made from.
    """

    changed_files = find_changed_files(project_root, expected)

    if changed_files:
        logger.warning("Source files changed during improvement: %s", changed_files)
        return None

    backup_path = create_backup_set(project_root, sorted(candidates), score)

    # The backup must hold the version the candidates were made from: a
    # file saved between the check above and the copy is not overwritten
    # (TX-02).
    backed_up = read_backup_manifest(backup_path)["files"]

    if any(backed_up.get(path) != expected[path] for path in candidates):
        logger.warning("Source files changed while they were backed up.")
        return None

    try:
        return backup_path, prepare_project_files(project_root, candidates, expected)
    except SourceChangedError as error:
        logger.warning("%s", error)
        return None

def undo_change(project_root, backup_path, written):
    """
    written: {path: hash of what the engine wrote}. Only files that still
    hold it are restored; an edit saved meanwhile is kept (TX-02).
    """

    result = restore_backup_set(backup_path, project_root, expected_current=written)

    if result["kept"]:
        logger.warning(
            "Files edited while the engine worked were kept as they are: %s",
            result["kept"]
        )

    finish_pending_change(project_root)

def apply_project_changes(
    project_root,
    project_key,
    candidates,
    manifest,
    report,
    analyzer,
    config
):
    """
    Applies all candidates together or none of them.
    Returns (status, report, backup_path).
    status: completed, rolled_back or source_changed.
    """

    def analyze():
        # Imports may have changed (e.g. an unused import was removed),
        # so the project is scanned again before the analysis.
        return run_project_analysis(
            project_root,
            project_key,
            analyzer,
            config,
            *scan_project(project_root, config)
        )

    report_progress(f"Applying {len(candidates)} change(s) and analyzing the project again.")

    expected = {path: manifest[path] for path in candidates}
    change = back_up_and_prepare(project_root, candidates, expected, report["project_score"])

    if change is None:
        return "source_changed", report, None

    backup_path, prepared = change
    written = {path: hashlib.sha256(data).hexdigest() for path, data in prepared.items()}

    # Until the change is kept or undone, the next run can undo it, even
    # if this process is killed (TX-10).
    start_pending_change(project_root, backup_path, written)

    try:
        write_prepared_files(project_root, prepared, expected)
        new_report = analyze()

    except SourceChangedError as error:
        logger.warning("%s Undoing the files already written.", error)
        undo_change(project_root, backup_path, written)
        return "source_changed", report, backup_path

    except BaseException:
        # BaseException: an interrupted run (KeyboardInterrupt) is undone
        # too, not only an analysis error (TX-10).
        logger.error("Failed to apply or analyze project changes. Rolling back.")
        undo_change(project_root, backup_path, written)
        raise

    regression = find_regression(report, new_report)

    if regression is not None:
        logger.warning("%s Rolling back.", regression)
        undo_change(project_root, backup_path, written)

        return "rolled_back", analyze(), backup_path

    finish_pending_change(project_root)

    logger.info("Project changes applied: %s", sorted(candidates))

    return "completed", new_report, backup_path
