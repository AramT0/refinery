"""
Prepares the Python environment of the plugin's MCP server.

Claude Code installs Node.js dependencies of plugins by itself, but not
Python ones. This module (standard library only) creates a virtual
environment in the plugin's data folder and installs requirements.txt
into it. launcher.py calls prepare() when the server starts:

- first start: creates the environment (about half a minute)
- later starts: compares a hash and returns at once
- after a plugin update with new requirements: installs again

The server runs with <data>/venv/bin/python on every system. On Windows
a venv keeps python.exe in Scripts\\, so a copy is placed in bin\\ too.

It can also be run by hand: CLAUDE_PLUGIN_DATA=<folder> python bootstrap.py
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

MINIMUM_PYTHON = (3, 12)
ENGINE_ROOT = Path(__file__).resolve().parent
REQUIREMENTS = ENGINE_ROOT / "requirements.txt"
STAMP_NAME = "refinery-stamp.json"
INSTALL_TIMEOUT = 15 * 60

class SetupFailed(Exception):
    pass

def is_set(value):
    # An unreplaced plugin variable counts as unset.
    return bool(value) and not value.startswith("${")

def get_data_dir(argument=None):
    """
    The plugin passes its data folder as the launcher's argument;
    Claude Code also sets CLAUDE_PLUGIN_DATA for the process.
    """

    for value in (argument, os.getenv("CLAUDE_PLUGIN_DATA", "")):
        if value and is_set(value):
            return Path(value)

    raise SetupFailed("CLAUDE_PLUGIN_DATA is not set; the server must be started by the plugin.")

def get_requirements_hash():
    return hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()

def read_stamp(venv):
    try:
        return json.loads((venv / STAMP_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

def venv_python(venv):
    if os.name == "nt":
        return venv / "Scripts" / "python.exe"

    return venv / "bin" / "python"

def server_python(venv):
    # The path launcher.py starts the server with.
    return venv / "bin" / ("python.exe" if os.name == "nt" else "python")

def is_ready(venv):
    """
    The requirements decide, not the Python version: a venv made by
    another Python 3.12+ works just as well, and rebuilding it could fail
    on Windows while a server in another session still runs from it.
    The venv must also still look able to start (BUG-12), checked from
    its files alone so the fast start stays fast.
    """

    stamp = read_stamp(venv) or {}

    return stamp.get("requirements") == get_requirements_hash() and find_venv_problem(venv) is None

def read_base_python_home(venv):
    """The folder of the Python the venv was made from (pyvenv.cfg's home)."""

    try:
        lines = (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None

    for line in lines:
        key, _, value = line.partition("=")

        if key.strip().lower() == "home" and value.strip():
            return Path(value.strip())

    return None

def find_venv_problem(venv):
    """
    Why the venv cannot start the server, or None. Only files are
    checked: an empty or missing interpreter, a missing pyvenv.cfg, or
    a base Python that was uninstalled.
    """

    for python in {venv_python(venv), server_python(venv)}:
        try:
            if python.stat().st_size == 0:
                return f"{python} is empty"
        except OSError:
            return f"{python} is missing"

    home = read_base_python_home(venv)

    if home is None:
        return f"{venv / 'pyvenv.cfg'} is missing or has no home"

    pattern = "python*.exe" if os.name == "nt" else "python3*"

    if not any(path.is_file() for path in home.glob(pattern)):
        return f"the Python it was made from ({home}) is gone"

    return None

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

@contextmanager
def file_lock(lock_path, timeout=None, busy_message="Another installation of the refinery environment is still running."):
    """
    One holder at a time, e.g. one installation while several sessions
    start together. Waits up to timeout seconds (default INSTALL_TIMEOUT),
    then raises SetupFailed with busy_message.

    The operating system holds the lock and releases it when the process
    ends, even after a crash. The file itself is never deleted: a second
    process could then lock a new file while the first still holds this one.
    """

    deadline = time.monotonic() + (INSTALL_TIMEOUT if timeout is None else timeout)

    # "a" creates the file when needed and never truncates it.
    with open(lock_path, "a+b") as file:
        while not try_lock_file(file):
            if time.monotonic() >= deadline:
                raise SetupFailed(busy_message)

            time.sleep(1)

        try:
            yield
        finally:
            unlock_file(file)

def run(command):
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=INSTALL_TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SetupFailed(f"Command failed: {' '.join(map(str, command))}\n{error}")

    if result.returncode != 0:
        output = (result.stdout + result.stderr).strip()[-2000:]
        raise SetupFailed(f"Command failed: {' '.join(map(str, command))}\n{output}")

def is_same_file_content(first, second):
    try:
        return first.read_bytes() == second.read_bytes()
    except OSError:
        return False

def is_working_venv(venv):
    python = venv_python(venv)

    if not python.is_file():
        return False

    # A venv stops working when the Python it was made from is removed.
    try:
        return subprocess.run(
            [str(python), "-c", "pass"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False

def install(venv):
    # A working venv is updated in place: on Windows a venv whose
    # python.exe runs a server in another session cannot be deleted.
    if not is_working_venv(venv):
        if venv.exists():
            try:
                shutil.rmtree(venv)
            except OSError as error:
                raise SetupFailed(f"Could not remove the broken environment {venv}: {error}")

        run([sys.executable, "-m", "venv", str(venv)])

    run([
        str(venv_python(venv)),
        "-m", "pip", "install",
        "--disable-pip-version-check",
        "--no-input",
        "--quiet",
        "-r", str(REQUIREMENTS)
    ])

    # An existing copy is kept when it matches: it may be running a
    # server in another session. A broken copy is replaced (BUG-12).
    if os.name == "nt" and not is_same_file_content(venv_python(venv), server_python(venv)):
        # The venv's python.exe finds its environment through pyvenv.cfg
        # in its parent folder, which is the same for Scripts\ and bin\.
        (venv / "bin").mkdir(exist_ok=True)

        try:
            shutil.copy2(venv_python(venv), server_python(venv))
        except OSError as error:
            raise SetupFailed(
                f"Could not replace the server's Python {server_python(venv)}: {error}. "
                "Close other Claude Code sessions that use refinery, then try again."
            )

    stamp = {
        "requirements": get_requirements_hash(),
        "python": sys.version.split()[0],
        "executable": sys.executable
    }
    (venv / STAMP_NAME).write_text(json.dumps(stamp), encoding="utf-8")

def check_python():
    if sys.version_info < MINIMUM_PYTHON:
        raise SetupFailed(
            f"refinery needs Python {'.'.join(map(str, MINIMUM_PYTHON))} or newer; "
            f"found {sys.version.split()[0]} at {sys.executable}. Install it, or set "
            "REFINERY_PYTHON to the full path of a Python 3.12+ executable."
        )

def prepare(data_dir):
    """
    Makes sure the environment exists and matches requirements.txt.
    Returns the server's Python. Raises SetupFailed with a readable reason.
    """

    venv = data_dir / "venv"

    if is_ready(venv):
        return server_python(venv)

    check_python()
    data_dir.mkdir(parents=True, exist_ok=True)

    # Not venv.lock: older versions take that file itself for a lock.
    with file_lock(data_dir / "install.lock"):
        # Another session may have finished the install while we waited.
        if not is_ready(venv):
            install(venv)

        return server_python(venv)

def main():
    try:
        started = time.monotonic()
        python = prepare(get_data_dir())
    except SetupFailed as error:
        print(f"refinery setup failed: {error}")
        return 1

    print(f"refinery environment ready in {time.monotonic() - started:.0f} s: {python}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
