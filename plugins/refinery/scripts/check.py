"""
Is the current branch ready to merge? Runs prepare, run, sonar and verdict.

    python check.py <project> --data <folder> [--into <branch>]
    python check.py <project> --data <folder> --approve <settings as JSON>

With --scan, SonarQube judges the new code without any test.

Exit codes: 0 READY or PASSED, 1 NOT READY or NOT PASSED, 2 COULD NOT CHECK, 3 NEEDS APPROVAL.
"""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from prepare import CouldNotCheck, combine, read_git, run_git, write_copy
from run import ensure_docker, run_steps
from sonar import RESERVED, connect, judge
from verdict import (
    COULD_NOT_CHECK, NOT_PASSED, NOT_READY, PASSED, READY, compare_with_main, decide, write_answer
)

SETTINGS_FILE = "refinery-check.json"
COMMANDS = ("install", "build", "test", "start")
# SonarQube properties: for both scans, and for the one after the tests.
PROPERTIES = ("sonar", "coverage")
ALLOWED = ("image", *COMMANDS, *PROPERTIES)
# The copies of local runs: a place the user can find, and a short path.
LOCAL_FOLDER = Path.home() / "refinery-checks"
LOCAL_PREFIX = "check-"
DOCKER_PREFIX = "refinery-check-"
DAY = 24 * 60 * 60
IMAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@-]*")
# In the order they run. The start comes last, so a server never takes a
# port the tests need.
CHECK_STEPS = ("build", "test", "start")
ANALYSIS_STEPS = ("build",)
NEEDS_APPROVAL = "NEEDS APPROVAL"
APPROVED = "APPROVED"
EXIT_CODES = {READY: 0, PASSED: 0, APPROVED: 0, NOT_READY: 1, NOT_PASSED: 1, COULD_NOT_CHECK: 2, NEEDS_APPROVAL: 3}

def read_settings(root, tree):
    """
    The settings of the combined tree, so that a change on main counts.
    An edit the user has not committed yet comes first: that is how new
    settings are tried.
    """

    own = Path(root) / SETTINGS_FILE
    is_edited = own.is_file() and read_git(root, "status", "--porcelain", "--", SETTINGS_FILE)

    if not is_edited and read_git(root, "ls-tree", "--name-only", tree, "--", SETTINGS_FILE):
        content = run_git(root, "cat-file", "blob", f"{tree}:{SETTINGS_FILE}")[1]
    elif own.is_file():
        content = own.read_text(encoding="utf-8", errors="replace")
    else:
        raise CouldNotCheck(f"The project has no {SETTINGS_FILE} yet.")

    return parse_settings(content)

def parse_settings(content):
    try:
        settings = json.loads(content.removeprefix("\ufeff"))
    except ValueError as error:
        raise CouldNotCheck(f"{SETTINGS_FILE} is not valid JSON: {error}") from error

    if not isinstance(settings, dict) or not settings.keys() <= {"run", *ALLOWED}:
        raise CouldNotCheck(f"{SETTINGS_FILE} may only hold run, {', '.join(ALLOWED)}.")

    where = settings.get("run", "docker")

    if where not in ("docker", "local"):
        raise CouldNotCheck(f"run in {SETTINGS_FILE} must be docker or local.")

    is_local = where == "local"
    # Part of what the user approves, so docker never becomes local quietly.
    settings = {**({"run": where} if is_local else {}), **{name: settings.get(name) for name in ALLOWED}}

    if any(value is not None and (not isinstance(value, str) or not value.strip())
           for value in (settings["image"], *(settings[name] for name in COMMANDS))):
        raise CouldNotCheck(f"The image and the commands in {SETTINGS_FILE} must be a text or null.")

    if not settings["test"]:
        raise CouldNotCheck(f"{SETTINGS_FILE} needs a test command.")

    if is_local and settings["image"]:
        raise CouldNotCheck(f"{SETTINGS_FILE} has an image, but a local run does not use one. Remove image or run.")

    if not is_local and not IMAGE_NAME.fullmatch(settings["image"] or ""):
        raise CouldNotCheck(f"{SETTINGS_FILE} needs the name of a Docker image.")

    check_properties(settings)

    return settings

def check_properties(settings):
    for name in PROPERTIES:
        properties = settings[name]

        if properties is None:
            continue

        if not isinstance(properties, dict) or not all(isinstance(value, str) for value in properties.values()):
            raise CouldNotCheck(f"{name} in {SETTINGS_FILE} must hold SonarQube properties with text values.")

        for key in properties:
            if not re.fullmatch(r"sonar\.[A-Za-z0-9._-]+", key) or key.lower().startswith(
                tuple(prefix.lower() for prefix in RESERVED)
            ):
                raise CouldNotCheck(f"{key} cannot be set in {SETTINGS_FILE}.")

    if settings["coverage"] and settings["sonar"] is None:
        raise CouldNotCheck(f"coverage in {SETTINGS_FILE} needs sonar as well.")

def get_approval_code(root, settings):
    # For this project and exactly these commands.
    content = json.dumps([str(Path(root).resolve()), settings], sort_keys=True)

    return hashlib.sha256(content.encode()).hexdigest()

def get_approvals_path(data_folder):
    # Outside of the project, so nothing that comes with it is an approval.
    return Path(data_folder) / "check-approved.txt"

def is_approved(data_folder, code):
    path = get_approvals_path(data_folder)

    return path.is_file() and code in path.read_text(encoding="utf-8").split()

def approve(project, data_folder, content):
    """content: the settings that the user saw. Only a check with exactly these runs. Returns (verdict, answer)."""

    code = get_approval_code(read_git(project, "rev-parse", "--show-toplevel"), parse_settings(content))
    path = get_approvals_path(data_folder)
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("a", encoding="utf-8") as file:
        file.write(f"{code}\n")

    return APPROVED, f"{APPROVED}\nThe user approved these commands for this project. Call the tool again."

def is_local_run(settings):
    return settings.get("run") == "local"

def ask_for_approval(settings):
    warning = [
        "WARNING: run is local. These commands run on the user's own computer, without a container. They can read "
        "and change all of the user's files and use the internet. Tell the user this.",
        ""
    ]

    return "\n".join([
        NEEDS_APPROVAL,
        "The user has not approved these commands for this project yet:",
        "",
        *(warning if is_local_run(settings) else []),
        *(f"- {name}: {'(none)' if value is None else value}" for name, value in settings.items()),
        "",
        "Call the approve tool with exactly these settings. Claude Code then asks the user:",
        json.dumps(settings, ensure_ascii=False)
    ])

def delete_folder(path):
    path = str(Path(path).resolve())

    # Without this prefix, Windows does not find files whose path is longer than 260 characters.
    if os.name == "nt" and not path.startswith("\\\\"):
        path = f"\\\\?\\{path}"

    shutil.rmtree(path, ignore_errors=True)

def remove_old_copies(parent, prefix):
    """Copies of checks that were stopped halfway, a day or more ago."""

    for path in parent.glob(f"{prefix}*"):
        if path.is_dir() and time.time() - path.stat().st_mtime > DAY:
            delete_folder(path)

@contextmanager
def open_folder(is_local, notes):
    """A folder for the copies, which is deleted afterwards."""

    parent, prefix = (LOCAL_FOLDER, LOCAL_PREFIX) if is_local else (Path(tempfile.gettempdir()), DOCKER_PREFIX)
    parent.mkdir(exist_ok=True)
    remove_old_copies(parent, prefix)

    # Something that is still open for a moment must not hide the answer.
    with tempfile.TemporaryDirectory(prefix=prefix, dir=parent, ignore_cleanup_errors=True) as name:
        yield Path(name).resolve()

    if Path(name).exists():
        time.sleep(2)
        delete_folder(name)

    if Path(name).exists():
        notes.append(f"The copy in {name} could not be deleted completely. Delete that folder by hand.")
    elif is_local and not any(LOCAL_FOLDER.iterdir()):
        LOCAL_FOLDER.rmdir()

def leave_out_coverage(settings):
    """Without tests there is no coverage, and SonarQube would count all new code as untested."""

    if settings["sonar"] is None:
        raise CouldNotCheck(f"An analysis needs SonarQube, but {SETTINGS_FILE} has no sonar.")

    return {**settings, "sonar": {**settings["sonar"], "sonar.coverage.exclusions": "**/*"}, "coverage": None}

def add_new_folders(properties, project, main, notes):
    """
    The scanner refuses a path that does not exist, so main gets the
    branch's new ones as empty folders. Also for a file: an empty file
    could break main's build.
    """

    for name in ("sonar.sources", "sonar.tests"):
        for path in properties.get(name, "").split(","):
            new = main / path.strip()

            if (project / path.strip()).exists() and not new.exists() and new.resolve().is_relative_to(main):
                new.mkdir(parents=True)
                notes.append(
                    f"Main has no {path.strip()}, so SonarQube counts all of it as new, also code that only moved."
                )

def check_main(branch, settings, names, steps, folder):
    """Runs the same commands on main alone. Returns (its steps, what that says)."""

    try:
        if not (folder / "main").exists():
            write_copy(branch.root, branch.main, folder / "main")

        # An install from memory would pass also without internet, and the branch would get the blame.
        main_steps = run_steps(settings, folder / "main", names, is_fresh=steps[-1].name == "install")
    except CouldNotCheck as error:
        return [], f"Whether {branch.main_name} has the same problem is not known: {error}"

    return main_steps, compare_with_main(branch.main_name, steps, main_steps)

def check(project, data_folder, main_branch=None, has_tests=True):
    """Returns (verdict, the answer as text)."""

    names = CHECK_STEPS if has_tests else ANALYSIS_STEPS
    branch = combine(project, main_branch)
    steps, main_steps, gates = [], [], []

    if branch.tree:
        settings = read_settings(branch.root, branch.tree)
        code = get_approval_code(branch.root, settings)

        if not is_approved(data_folder, code):
            return NEEDS_APPROVAL, ask_for_approval(settings)

        if is_local_run(settings):
            branch.notes.append(f"The commands ran on this computer ({platform.system()}), not in a container.")

        if not has_tests:
            settings = leave_out_coverage(settings)

        with open_folder(is_local_run(settings), branch.notes) as folder:
            write_copy(branch.root, branch.tree, folder / "project")
            finish = None

            if settings["sonar"] is None:
                branch.notes.append("SonarQube is not part of this check: the project's settings have no sonar.")
            else:
                # First, so that a missing token does not cost a whole test run.
                server = connect()
                # The scanner needs it, also when the commands do not.
                ensure_docker()
                write_copy(branch.root, branch.main, folder / "main")

                def finish(place):
                    add_new_folders(settings["sonar"], folder / "project", folder / "main", branch.notes)
                    gates.append(judge(server, settings, place, folder / "main"))

            steps = run_steps(settings, folder / "project", names, finish)

            if not steps[-1].passed:
                main_steps, note = check_main(branch, settings, names, steps, folder)
                branch.notes.append(note)

    gate = gates[0] if gates else None
    verdict, reason = decide(branch, steps, gate, has_tests)

    return verdict, write_answer(verdict, reason, branch, steps, main_steps, branch.notes, gate)

def main(arguments=None):
    parser = argparse.ArgumentParser(description="Is the current branch ready to merge?")
    parser.add_argument("project", help="a folder of the project")
    parser.add_argument("--data", required=True, help="the folder that keeps the approvals")
    parser.add_argument("--into", help="the branch to merge into (default: the main branch)")
    parser.add_argument("--approve", metavar="JSON", help="remember that the user approved these settings")
    parser.add_argument("--scan", action="store_true", help="run no tests; SonarQube alone judges the new code")
    options = parser.parse_args(arguments)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    # The scanner is another user in its container, and must be able to read
    # the copy. The folder around the copy stays closed to others.
    os.umask(0o022)
    # A cancelled check cleans up. Windows has no such signal: there, server.py ends every program.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))

    try:
        if options.approve:
            verdict, answer = approve(options.project, options.data, options.approve)
        else:
            verdict, answer = check(options.project, options.data, options.into, not options.scan)
    except CouldNotCheck as error:
        verdict, answer = COULD_NOT_CHECK, write_answer(COULD_NOT_CHECK, str(error))
    # An error in the check itself must not look like a verdict.
    except Exception as error:
        verdict, answer = COULD_NOT_CHECK, write_answer(COULD_NOT_CHECK, f"{type(error).__name__}: {error}")

    print(answer)

    return EXIT_CODES[verdict]

if __name__ == "__main__":
    sys.exit(main())
