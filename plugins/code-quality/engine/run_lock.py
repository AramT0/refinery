"""
One run at a time per project.

Two runs on the same project could interleave writes, backups and
SonarQube results, so every tool that analyzes or changes a project
takes a lock file in <data folder>/locks/. A lock left behind by a
process that no longer runs is taken over.
"""

import hashlib
import json
import logging
import os
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from config import get_data_dir

logger = logging.getLogger(__name__)

LOCK_DIR = "locks"

class ProjectBusyError(RuntimeError):
    pass

def is_process_running(pid):
    if pid == os.getpid():
        return True

    if sys.platform == "win32":
        # os.kill(pid, 0) would terminate the process on Windows,
        # so the process is looked up through the Windows API instead.
        import ctypes

        process_query_limited_information = 0x1000
        still_active = 259

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)

        if not handle:
            return False

        try:
            exit_code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

    return True

def get_lock_path(project_root):
    key = hashlib.sha256(str(Path(project_root).resolve()).lower().encode("utf-8")).hexdigest()[:24]

    return get_data_dir() / LOCK_DIR / f"{key}.lock"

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
    lock_path.parent.mkdir(parents=True, exist_ok=True)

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
                "Wait for it to finish, then try again."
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
