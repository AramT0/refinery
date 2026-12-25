"""
Makes the copy that a check works on: the newest main with the branch
merged into it. Only Git objects and a temporary folder are written, so
the user's files, branches and staged changes stay as they are.
"""

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

GIT_TIMEOUT = 300

# Files get the line endings stored in Git: with Windows ones, scripts
# do not run in a Linux container.
COPY_OPTIONS = ("-c", "core.autocrlf=false", "-c", "core.eol=lf", "-c", "core.longpaths=true")

class CouldNotCheck(Exception):
    """The check itself cannot run, which says nothing about the branch."""

@dataclass
class Branch:
    """What one check compares. tree is None when the branch conflicts with main."""

    root: Path
    main_name: str
    main: str
    head: str
    tree: str | None
    conflicts: list = field(default_factory=list)
    notes: list = field(default_factory=list)

def run_git(folder, *arguments, accepted=(0,), env=None):
    """Returns (exit code, output). Never asks for a password, and runs no hooks: a project can bring its own."""

    # The programs that Git starts have no business with the token.
    variables = {key: value for key, value in os.environ.items() if key != "SONAR_TOKEN"}

    try:
        result = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *arguments], cwd=folder,
            capture_output=True, stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT,
            text=True, encoding="utf-8", errors="replace",
            env={**variables, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", **(env or {})}
        )
    except FileNotFoundError as error:
        raise CouldNotCheck("Git was not found, or the project folder does not exist.") from error
    except subprocess.TimeoutExpired as error:
        raise CouldNotCheck(f"git {arguments[0]} took longer than {GIT_TIMEOUT} seconds.") from error

    if result.returncode not in accepted:
        raise CouldNotCheck(f"git {arguments[0]} failed: {result.stderr.strip()[-500:]}")

    return result.returncode, result.stdout

def read_git(folder, *arguments):
    return run_git(folder, *arguments)[1].strip()

def choose_remote(remotes, main_branch):
    """Returns (remote, branch). main_branch can name both, such as origin/main."""

    remote, _, name = (main_branch or "").partition("/")

    if name and remote in remotes:
        return remote, name

    if len(remotes) == 1:
        return remotes[0], main_branch

    # In a fork, upstream is the project it came from.
    for usual in ("upstream", "origin"):
        if usual in remotes:
            return usual, main_branch

    raise CouldNotCheck(
        f"The project has several remotes ({', '.join(remotes)}) and none is called upstream or origin. "
        "Name the branch with its remote, such as remote/main."
    )

def fetch_main(root, main_branch=None):
    """
    Downloads the newest main. Returns (name for people, commit).
    main_branch: the branch to merge into, by default the remote's own
    default branch.
    """

    remotes = read_git(root, "remote").split()

    if not remotes:
        for name in [main_branch] if main_branch else ["main", "master"]:
            code, commit = run_git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}", accepted=(0, 1))

            if code == 0:
                return name, commit.strip()

        raise CouldNotCheck("The main branch was not found. Name it with --into.")

    remote, main_branch = choose_remote(remotes, main_branch)

    if main_branch is None:
        # "ref: refs/heads/main	HEAD"
        first_line = read_git(root, "ls-remote", "--symref", remote, "HEAD").partition("\n")[0]
        main_branch = first_line.partition("\t")[0].removeprefix("ref: refs/heads/")

        if not first_line.startswith("ref: "):
            raise CouldNotCheck(f"{remote} does not say which branch is its main one. Name it with --into.")

    target = f"refs/remotes/{remote}/{main_branch}"
    fetch = (
        "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", remote, f"+refs/heads/{main_branch}:{target}"
    )

    # 1: another fetch, of a second check or an editor, changed the same branch at that moment.
    if run_git(root, *fetch, accepted=(0, 1))[0] == 1:
        run_git(root, *fetch)

    return f"{remote}/{main_branch}", read_git(root, "rev-parse", "--verify", target)

def combine(project, main_branch=None):
    """Merges the commits of the current branch into the newest main, without touching either."""

    root = Path(read_git(project, "rev-parse", "--show-toplevel"))
    main_name, main = fetch_main(root, main_branch)
    head = read_git(root, "rev-parse", "--verify", "HEAD")

    if run_git(root, "merge-base", "--is-ancestor", head, main, accepted=(0, 1))[0] == 0:
        raise CouldNotCheck(f"There is nothing to merge: {main_name} already has every commit of this branch.")

    code, output = run_git(
        root, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", main, head, accepted=(0, 1)
    )
    tree, *conflicts = output.rstrip("\0").split("\0")
    branch = Branch(root, main_name, main, head, tree if code == 0 else None, conflicts)

    if read_git(root, "status", "--porcelain", "--", ".", ":(exclude)refinery-check.json"):
        branch.notes.append("Uncommitted changes were not checked, only commits.")

    # "120000 blob 1a2b3c	path"
    kinds = {line[:6] for line in read_git(root, "ls-tree", "-r", tree).splitlines()} if code == 0 else set()

    if "160000" in kinds:
        branch.notes.append("The project has Git submodules. Their files were not in the check.")

    # Git sets this on Windows, unless the user may create symlinks.
    can_link = run_git(root, "config", "--type=bool", "--get", "core.symlinks", accepted=(0, 1))[1].strip() != "false"

    if "120000" in kinds and not can_link:
        branch.notes.append(
            "The project has symlinks. On this computer, the copy has text files in their place, so a step that uses "
            "them can fail although the code is fine."
        )

    return branch

def write_copy(root, tree, folder):
    """Writes the files of a commit or tree into an empty folder."""

    folder = Path(folder)
    folder.mkdir()
    env = {
        "GIT_DIR": read_git(root, "rev-parse", "--absolute-git-dir"),
        "GIT_WORK_TREE": str(folder),
        # Not the user's own index, which holds their staged changes.
        "GIT_INDEX_FILE": str(folder.parent / f"{folder.name}.index")
    }
    run_git(folder, "read-tree", tree, env=env)
    run_git(folder, *COPY_OPTIONS, "checkout-index", "--all", "--quiet", env=env)
