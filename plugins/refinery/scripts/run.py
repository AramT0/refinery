"""
Runs a project's own commands in a container. Knows nothing about any
language: a command that ends with 0 passed, anything else failed.
"""

import json
import os
import signal
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from prepare import CouldNotCheck

STEP_TIMEOUT = 15 * 60
DOCKER_TIMEOUT = 60
# A program that still runs after this many seconds has started.
START_SECONDS = 10
MEMORY = "4g"
LABEL = "refinery.check=1"
OUTPUT_BYTES = 6000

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

def stop(process):
    # Docker starts helper programs, which must end with it.
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGKILL)

    process.wait()

def run_docker(*arguments, timeout=DOCKER_TIMEOUT, env=None):
    """
    Returns (exit code, end of the output); the exit code is None after
    the time limit. env: more variables for docker itself.
    """

    # A file, not a pipe: it cannot fill up, and a helper program that is
    # still running does not keep us waiting for its end.
    with tempfile.TemporaryFile() as output:
        try:
            process = subprocess.Popen(
                ["docker", *arguments], stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                env={**os.environ, "BUILDKIT_PROGRESS": "plain", "DOCKER_CLI_HINTS": "false", **(env or {})},
                start_new_session=os.name != "nt"
            )
        except FileNotFoundError as error:
            raise CouldNotCheck("Docker was not found. Install Docker Desktop first.") from error

        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            if process.poll() is None:
                stop(process)

        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - OUTPUT_BYTES))

        return code, output.read().decode("utf-8", errors="replace").strip()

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

def run_step(name, command, *arguments, timeout=STEP_TIMEOUT):
    started = time.monotonic()
    code, output = run_docker(*arguments, timeout=timeout)

    return Step(name, command, code == 0, code, output, round(time.monotonic() - started))

def run_in_container(container, name, command):
    is_start = name == "start"
    step = run_step(
        name, command, "exec", container, "sh", "-c", command, timeout=START_SECONDS if is_start else STEP_TIMEOUT
    )

    if is_start and step.exit_code is None:
        step.passed = True

    # When Docker itself broke, the command's exit code says nothing.
    if not step.passed and not is_running(container):
        raise CouldNotCheck(f"The container stopped during the {name} step. Check Docker, then try again.")

    return step

def run_steps(settings, copy, names=("build", "test", "start"), finish=None):
    """
    Runs install and the named steps on a copy of the project, up to the
    first that fails. The copy is only read. finish: called with the name
    of the container, still running, when every step passed.
    """

    ensure_docker()
    ensure_image(settings["image"])

    copy = Path(copy)
    name = f"refinery-check-{uuid.uuid4().hex[:12]}"
    # Next to the copy, where a .dockerignore of the project has no effect.
    dockerfile = copy.parent / f"{copy.name}.Dockerfile"
    dockerfile.write_text(create_dockerfile(settings, copy.name), encoding="utf-8")

    try:
        install = run_step(
            "install", settings["install"] or "(copy the files)",
            "build", "--label", LABEL, "--tag", name, "--file", str(dockerfile), str(copy.parent)
        )

        if not install.passed:
            ensure_docker()

            return [install]

        steps = [install]

        with open_container(name):
            # The start comes last, so a server never takes a port the tests need.
            for step_name in names:
                if settings[step_name]:
                    steps.append(run_in_container(name, step_name, settings[step_name]))

                    if not steps[-1].passed:
                        return steps

            if finish:
                finish(name)

        return steps
    finally:
        # It may not exist; that is no problem.
        run_docker("rmi", "--force", name)
        # Images of checks that were stopped halfway.
        run_docker("image", "prune", "--all", "--force", "--filter", f"label={LABEL}", "--filter", "until=2h")
