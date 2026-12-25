"""
Runs a project's own commands, in a container or on this computer. Knows
nothing about any language: a command that ends with 0 passed, anything
else failed.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from prepare import CouldNotCheck, read_git

STEP_TIMEOUT = 15 * 60
DOCKER_TIMEOUT = 60
# A program that still runs after this many seconds has started.
START_SECONDS = 10
MEMORY = "4g"
LABEL = "refinery.check=1"
OUTPUT_BYTES = 6000
# A program that prints without end would fill the disk.
MAX_OUTPUT_BYTES = 100_000_000
TERMINAL_CODES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

# What the commands of a local run have no business with. The last one is
# set by refinery-server.cmd and would change how they find programs.
PRIVATE_VARIABLES = ("SONAR_", "CLAUDE", "ANTHROPIC_", "NODEFAULTCURRENTDIRECTORYINEXEPATH")

LIMITS = (
    "--network", "none", "--memory", MEMORY, "--memory-swap", MEMORY, "--pids-limit", "2048",
    "--cap-drop", "ALL", "--security-opt", "no-new-privileges"
)

@dataclass
class Step:
    """One command that ran. exit_code is None when it was stopped at the time limit."""

    name: str
    command: str
    passed: bool
    exit_code: int | None
    output: str
    seconds: int

@dataclass
class Container:
    """Where the steps ran. mount: docker options that show its files to the SonarQube scanner."""

    name: str

    @property
    def mount(self):
        return "--volumes-from", f"{self.name}:ro"

    def has_file(self, path):
        return run_docker("exec", self.name, "test", "-f", path)[0] == 0

    def adapt(self, pattern):
        """Nothing to do: the scanner sees the same paths as the tests did."""

@dataclass
class Folder:
    """The same for a run on this computer."""

    path: Path

    @property
    def mount(self):
        return "--volume", f"{self.path}:/app:ro"

    def has_file(self, path):
        return (self.path / path).is_file()

    def adapt(self, pattern):
        """
        Coverage files can name the code by its full path on this
        computer. The scanner finds the same files under /app, and knows
        no backslashes.
        """

        # Windows accepts both slashes, and any upper and lower case. JSON doubles the backslashes.
        parts = r"[\\/]+".join(re.escape(part) for part in re.split(r"[\\/]", str(self.path)))
        full_path = re.compile(parts + r"""((?:[\\/][^\\/<>"'|:*?\r\n]*)*)""", re.IGNORECASE if os.name == "nt" else 0)

        for path in self.path.glob(pattern):
            # Never a file outside of the copy.
            if path.is_file() and path.resolve().is_relative_to(self.path):
                text = path.read_bytes().decode("utf-8", errors="surrogateescape")
                text = full_path.sub(lambda match: "/app" + use_slashes(match[1]), text)

                if os.name == "nt":
                    text = re.sub(r"""[^<>"'|:*?\r\n]+""", self.adapt_short_path, text)

                path.write_bytes(text.encode("utf-8", errors="surrogateescape"))

    def adapt_short_path(self, match):
        # Other text can hold backslashes too, so only what is a file.
        path = match[0].strip()
        is_file = "\\" in path and not path.startswith("\\") and os.path.isfile(self.path / path)

        return use_slashes(match[0]) if is_file else match[0]

def use_slashes(path):
    return re.sub(r"\\+", "/", path)

def stop(process):
    # With the helper programs it started.
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGKILL)

    process.wait()

def run_docker(*arguments, timeout=DOCKER_TIMEOUT, env=None):
    """The same as run_program. env: more variables for docker itself."""

    env = {**os.environ, "BUILDKIT_PROGRESS": "plain", "DOCKER_CLI_HINTS": "false", **(env or {})}

    try:
        return run_program(["docker", *arguments], timeout, env=env, stdin=subprocess.DEVNULL)
    except FileNotFoundError as error:
        raise CouldNotCheck("Docker was not found. Install it first.") from error

def wait(process, timeout, output):
    """Returns the exit code, or None when the time is over or the output too long."""

    deadline = time.monotonic() + timeout

    while (left := deadline - time.monotonic()) > 0 and os.fstat(output.fileno()).st_size <= MAX_OUTPUT_BYTES:
        with suppress(subprocess.TimeoutExpired):
            return process.wait(min(left, 1))

    return None

def run_program(command, timeout, **options):
    """Returns (exit code, end of the output); the exit code is None when it was stopped at a limit."""

    # A file, not a pipe: it cannot fill up, and a helper program that is
    # still running does not keep us waiting for its end.
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(
            command, stdout=output, stderr=subprocess.STDOUT, start_new_session=os.name != "nt", **options
        )

        try:
            code = wait(process, timeout, output)
        finally:
            if process.poll() is None:
                stop(process)

            if process.stdin:
                process.stdin.close()

            if os.name != "nt":
                # Helpers can outlive the program, but they are still in its group.
                with suppress(OSError):
                    os.killpg(process.pid, signal.SIGKILL)

        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - OUTPUT_BYTES))

        text = output.read().decode("utf-8", errors="replace").replace("\r\n", "\n")

        if code is None and size > MAX_OUTPUT_BYTES:
            text += f"\n(Stopped, because it printed more than {MAX_OUTPUT_BYTES // 1_000_000} MB.)"

        # Colors would hide the number of tests from the bar.
        return code, TERMINAL_CODES.sub("", text).strip()

def ensure_docker():
    code, output = run_docker("version", "--format", "{{.Server.Version}}")

    if code != 0:
        raise CouldNotCheck(f"Docker is not running. Start it and try again. Docker said: {output[-300:]}")

def ensure_image(image):
    # Apart from the install step: without internet, the branch is not to blame.
    if run_docker("image", "inspect", "--format", "{{.Id}}", image)[0] != 0:
        code, output = run_docker("pull", "--quiet", image, timeout=STEP_TIMEOUT)

        if code != 0:
            raise CouldNotCheck(f"The Docker image {image} could not be downloaded: {output[-300:]}")

def create_dockerfile(settings, project_folder):
    lines = [f"FROM {settings['image']}", "USER root", "ENV CI=true", "WORKDIR /app", f"COPY {project_folder}/ ./"]

    if settings["install"]:
        # As a JSON list, no character of the command means something to Docker.
        lines.append(f"RUN {json.dumps(['sh', '-c', settings['install']])}")

    return "\n".join(lines) + "\n"

@contextmanager
def open_container(name):
    """
    Keeps the container of an image with the same name running. It reads
    from this program, so it also ends when a check is stopped halfway.
    """

    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(
            [
                "docker", "run", "--rm", "--interactive", "--init", "--name", name, *LIMITS,
                # A volume, so that the SonarQube scanner can read the files too.
                "--volume", "/app",
                "--entrypoint", "sh", name, "-c", "cat"
            ],
            stdin=subprocess.PIPE, stdout=output, stderr=subprocess.STDOUT, start_new_session=os.name != "nt"
        )

        try:
            deadline = time.monotonic() + DOCKER_TIMEOUT

            while not is_running(name):
                if process.poll() is not None or time.monotonic() > deadline:
                    output.seek(0)
                    message = output.read().decode("utf-8", errors="replace").strip()
                    raise CouldNotCheck(f"The container could not be started: {message[-300:]}")

                time.sleep(0.2)

            yield
        finally:
            run_docker("rm", "--force", "--volumes", name)
            process.stdin.close()

            if process.poll() is None:
                stop(process)

def is_running(container):
    return run_docker("inspect", "--format", "{{.State.Running}}", container) == (0, "true")

def run_step(name, command, run):
    """run: called with the time limit, returns (exit code, output)."""

    is_start = name == "start"
    started = time.monotonic()
    code, output = run(START_SECONDS if is_start else STEP_TIMEOUT)
    has_passed = code == 0 or (is_start and code is None)

    return Step(name, command, has_passed, code, output, round(time.monotonic() - started))

def run_in_container(container, name, command):
    step = run_step(name, command, lambda limit: run_docker("exec", container, "sh", "-c", command, timeout=limit))

    # When Docker itself broke, the command's exit code says nothing.
    if not step.passed and not is_running(container):
        raise CouldNotCheck(f"The container stopped during the {name} step. Check Docker, then try again.")

    return step

def find_shell():
    """sh, on every system, so that a project's commands are the same everywhere. Git for Windows brings its own."""

    if os.name != "nt":
        return "sh"

    # C:/Program Files/Git/mingw64/libexec/git-core
    git_folders = Path(read_git(None, "--exec-path")).parents
    own = git_folders[2] / "bin/sh.exe" if len(git_folders) > 2 else None
    shell = str(own) if own and own.is_file() else shutil.which("sh")

    if not shell:
        raise CouldNotCheck("A local run needs the sh that comes with Git for Windows, and it was not found.")

    return shell

def run_locally(name, command, folder):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(PRIVATE_VARIABLES)}
    program = [sys.executable, "-B", str(Path(__file__).with_name("local.py")), find_shell(), command]

    # Its input stays open for as long as this program runs.
    return run_step(name, command, lambda limit: run_program(
        program, limit, cwd=folder, env={**env, "CI": "true"}, stdin=subprocess.PIPE
    ))

def run_steps(settings, copy, names, finish=None, is_fresh=False):
    """
    Runs install and the named steps on a copy of the project, up to the
    first that fails. finish: called with the Container or Folder they
    ran in, while it still exists, when every step passed. is_fresh: the
    install really runs, also when Docker remembers the same one.
    """

    if settings.get("run") == "local":
        return run_steps_locally(settings, Path(copy), names, finish)

    return run_steps_in_container(settings, Path(copy), names, finish, is_fresh)

def run_steps_locally(settings, copy, names, finish):
    steps = [] if settings["install"] else [Step("install", "(nothing to install)", True, 0, "", 0)]

    for name in ("install", *names):
        if settings[name]:
            steps.append(run_locally(name, settings[name], copy))

            if not steps[-1].passed:
                return steps

    if finish:
        finish(Folder(copy))

    return steps

def run_steps_in_container(settings, copy, names, finish, is_fresh):
    ensure_docker()
    ensure_image(settings["image"])

    name = f"refinery-check-{uuid.uuid4().hex[:12]}"
    # Next to the copy, where a .dockerignore of the project has no effect.
    dockerfile = copy.parent / f"{copy.name}.Dockerfile"
    dockerfile.write_text(create_dockerfile(settings, copy.name), encoding="utf-8")

    try:
        install = run_step("install", settings["install"] or "(copy the files)", lambda limit: run_docker(
            "build", *(["--no-cache"] if is_fresh else []), "--label", LABEL, "--tag", name,
            "--file", str(dockerfile), str(copy.parent), timeout=limit
        ))

        if not install.passed:
            ensure_docker()

            return [install]

        steps = [install]

        with open_container(name):
            for step_name in names:
                if settings[step_name]:
                    steps.append(run_in_container(name, step_name, settings[step_name]))

                    if not steps[-1].passed:
                        return steps

            if finish:
                finish(Container(name))

        return steps
    finally:
        # It may not exist; that is no problem.
        run_docker("rmi", "--force", name)
        # Images of checks that were stopped halfway.
        run_docker("image", "prune", "--all", "--force", "--filter", f"label={LABEL}", "--filter", "until=2h")
