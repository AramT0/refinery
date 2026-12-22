"""
One run at a time per project.

Two runs on the same project could interleave writes, backups and
SonarQube results, so every tool that analyzes or changes a project
holds an operating-system lock on <project>/.refinery/run.lock while it
runs (TX-01). The lock file itself is never deleted: deleting it would
let a second run lock a new file while the first still holds the old
one. The operating system releases the lock when its process ends, even
after a crash, so a lock is never left behind and never taken over.

Who holds the lock is written next to it (run.lock.json), only to
explain a refusal; it never decides who may run.
"""

import json
import logging
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from core.config import get_project_data_dir
from bootstrap import is_process_running

if os.name == "nt":
    import msvcrt
else:
    import fcntl

logger = logging.getLogger(__name__)

LOCK_NAME = "run.lock"
HOLDER_NAME = "run.lock.json"

class ProjectBusyError(RuntimeError):
    pass

def get_lock_path(project_root):
    return get_project_data_dir(project_root) / LOCK_NAME

def get_holder_path(project_root):
    return get_project_data_dir(project_root) / HOLDER_NAME

def read_lock(holder_path):
    try:
        holder = json.loads(Path(holder_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}

    return holder if isinstance(holder, dict) else {}

def try_lock_file(file):
    """Locks the open file without waiting; False when another holder has it."""

    try:
        if os.name == "nt":
            file.seek(0)
            # A lock on the first byte; Windows locks are per handle, so a
            # second handle in the same process is refused too.
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            # flock locks belong to the open file, so a second open in the
            # same process is refused too (unlike fcntl record locks).
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False

    return True

def unlock_file(file):
    if os.name == "nt":
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(file.fileno(), fcntl.LOCK_UN)

def busy_error(holder, lock_path):
    pid = holder.get("pid")
    process = f", process {pid}" if isinstance(pid, int) and is_process_running(pid) else ""

    return ProjectBusyError(
        f"Another {holder.get('operation', 'run')} is already working on this project "
        f"(started {holder.get('started', 'at an unknown time')}{process}). "
        "Wait for it to finish, then try again. The lock is released when that "
        f"process ends; it is held on {lock_path}."
    )

@contextmanager
def project_lock(project_root, operation):
    lock_path = get_lock_path(project_root)
    holder_path = get_holder_path(project_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    # "a" creates the file when needed and never truncates it.
    file = open(lock_path, "a+b")

    try:
        if not try_lock_file(file):
            raise busy_error(read_lock(holder_path), lock_path)
    except BaseException:
        file.close()
        raise

    started = time.monotonic()

    try:
        holder = {
            "pid": os.getpid(),
            "operation": operation,
            "project_root": str(Path(project_root).resolve()),
            "started": datetime.now().isoformat(timespec="seconds")
        }

        try:
            holder_path.write_text(json.dumps(holder), encoding="utf-8")
        except OSError as error:
            logger.debug("Could not write the lock holder file: %s", error)

        yield
    finally:
        try:
            # Only the holder writes or removes the holder file.
            holder_path.unlink(missing_ok=True)
        except OSError:
            pass

        try:
            unlock_file(file)
        finally:
            file.close()

        logger.debug("Project lock released after %.1f seconds.", time.monotonic() - started)
