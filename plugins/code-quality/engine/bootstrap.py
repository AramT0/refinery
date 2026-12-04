"""
Prepares the Python environment of the plugin's MCP server.

Claude Code installs Node.js dependencies of plugins by itself, but not
Python ones. This script (standard library only) creates a virtual
environment in the plugin's data folder and installs requirements.txt
into it. It runs from the plugin's SessionStart hook:

- first session: creates the environment (about half a minute)
- later sessions: compares a hash and returns at once
- after a plugin update with new requirements: installs again

The MCP server is then started with <data>/venv/bin/python on every
system. On Windows a venv keeps python.exe in Scripts\\, so a copy is
placed in bin\\ as well; Windows finds "bin\\python" as bin\\python.exe.

Exit codes: 0 ready, 1 cannot prepare (the message says why).
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

MINIMUM_PYTHON = (3, 12)
ENGINE_ROOT = Path(__file__).resolve().parent
REQUIREMENTS = ENGINE_ROOT / "requirements.txt"
STAMP_NAME = "code-quality-stamp.json"
LOCK_STALE_SECONDS = 15 * 60
INSTALL_TIMEOUT = 15 * 60

def get_data_dir():
    configured = os.getenv("CLAUDE_PLUGIN_DATA")

    if not configured:
        raise SystemExit("CLAUDE_PLUGIN_DATA is not set; run this from the plugin hook.")

    return Path(configured)

def get_stamp():
    return {
        "requirements": hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest(),
        "python": sys.version.split()[0],
        "executable": sys.executable
    }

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
    # The path the plugin's .mcp.json starts the server with.
    return venv / "bin" / ("python.exe" if os.name == "nt" else "python")

def is_ready(venv):
    return read_stamp(venv) == get_stamp() and server_python(venv).is_file()

def acquire_lock(lock_path):
    deadline = time.monotonic() + INSTALL_TIMEOUT

    while True:
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(descriptor, str(os.getpid()).encode())
            os.close(descriptor)
            return
        except FileExistsError:
            # A lock from an interrupted install is taken over.
            try:
                age = time.time() - lock_path.stat().st_mtime
            except OSError:
                continue

            if age > LOCK_STALE_SECONDS:
                lock_path.unlink(missing_ok=True)
                continue

            if time.monotonic() > deadline:
                raise SystemExit("Another installation of the code-quality environment is still running.")

            time.sleep(1)

def run(command):
    result = subprocess.run(command, capture_output=True, text=True, timeout=INSTALL_TIMEOUT)

    if result.returncode != 0:
        output = (result.stdout + result.stderr).strip()[-2000:]
        raise SystemExit(f"Command failed: {' '.join(map(str, command))}\n{output}")

def can_reuse(venv):
    """
    A venv made by the same Python is updated in place: on Windows a venv
    whose python.exe runs a server in another session cannot be deleted.
    """

    stamp = read_stamp(venv)

    return (
        stamp is not None
        and stamp.get("executable") == sys.executable
        and stamp.get("python") == sys.version.split()[0]
        and venv_python(venv).is_file()
    )

def install(venv):
    if not can_reuse(venv):
        if venv.exists():
            shutil.rmtree(venv)

        run([sys.executable, "-m", "venv", str(venv)])

    run([
        str(venv_python(venv)),
        "-m", "pip", "install",
        "--disable-pip-version-check",
        "--no-input",
        "--quiet",
        "-r", str(REQUIREMENTS)
    ])

    if os.name == "nt" and not server_python(venv).is_file():
        # The venv's python.exe finds its environment through pyvenv.cfg
        # in its parent folder, which is the same for Scripts\ and bin\.
        (venv / "bin").mkdir(exist_ok=True)
        shutil.copy2(venv_python(venv), server_python(venv))

    (venv / STAMP_NAME).write_text(json.dumps(get_stamp()), encoding="utf-8")

def main():
    if sys.version_info < MINIMUM_PYTHON:
        print(
            f"code-quality needs Python {'.'.join(map(str, MINIMUM_PYTHON))} or newer; "
            f"found {sys.version.split()[0]} at {sys.executable}."
        )
        return 1

    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    venv = data_dir / "venv"

    if is_ready(venv):
        return 0

    lock_path = data_dir / "venv.lock"
    acquire_lock(lock_path)

    try:
        # Another session may have finished the install while we waited.
        if is_ready(venv):
            return 0

        started = time.monotonic()
        install(venv)
        print(
            "code-quality: installed the Python environment of its MCP server "
            f"in {time.monotonic() - started:.0f} s. If the code-quality tools are "
            "not available yet, run /mcp and reconnect plugin:code-quality:engine."
        )
        return 0
    finally:
        lock_path.unlink(missing_ok=True)

if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit as error:
        if isinstance(error.code, str):
            print(f"code-quality setup failed: {error.code}")
            sys.exit(1)
        raise
