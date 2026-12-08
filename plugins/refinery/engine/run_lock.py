"""
One run at a time per project.

Two runs on the same project could interleave writes, backups and
SonarQube results, so every tool that analyzes or changes a project
takes a lock file in <project>/.refinery/. A lock left behind by a
process that no longer runs is taken over.
"""

import json
import logging
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from config import get_project_data_dir
from bootstrap import is_process_running

logger = logging.getLogger(__name__)

LOCK_NAME = "run.lock"

class ProjectBusyError(RuntimeError):
    pass

def get_lock_path(project_root):
    return get_project_data_dir(project_root) / LOCK_NAME

def read_lock(lock_path):
    try:
        return json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}

def try_create_lock(lock_path, content):
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False

    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(json.dumps(content))

    return True

@contextmanager
def project_lock(project_root, operation):
    lock_path = get_lock_path(project_root)

    content = {
        "pid": os.getpid(),
        "operation": operation,
        "project_root": str(Path(project_root).resolve()),
        "started": datetime.now().isoformat(timespec="seconds")
    }

    if not try_create_lock(lock_path, content):
        holder = read_lock(lock_path)
        pid = holder.get("pid")

        if isinstance(pid, int) and is_process_running(pid):
            raise ProjectBusyError(
                f"Another {holder.get('operation', 'run')} is already working on this project "
                f"(started {holder.get('started', 'at an unknown time')}). "
                "Wait for it to finish, then try again. If no run is active (for example "
                f"after a crash), delete {lock_path}."
            )

        logger.warning("Removing a lock left by a process that is no longer running: %s", holder)
        lock_path.unlink(missing_ok=True)

        if not try_create_lock(lock_path, content):
            raise ProjectBusyError("Another run started on this project at the same moment. Try again.")

    started = time.monotonic()

    try:
        yield
    finally:
        lock_path.unlink(missing_ok=True)
        logger.debug("Project lock released after %.1f seconds.", time.monotonic() - started)
