"""The check skill's scripts, with real Git repositories and a stand-in for Docker."""

import json
import shutil
import subprocess
import sys
from contextlib import contextmanager
import pytest
import check
import prepare
import run
from prepare import CouldNotCheck
from run import Step
from sonar import Gate

SETTINGS = {"image": "python:3.12", "install": "pip install x", "build": "make", "test": "pytest", "start": "serve"}

def git(folder, *arguments):
    return subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *arguments],
        cwd=folder, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()

def commit(folder, files):
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content.encode())

    git(folder, "add", "--all")
    git(folder, "commit", "--quiet", "-m", "change")

@pytest.fixture(scope="module")
def template(tmp_path_factory):
    # Made once and then copied: Git is slow to start on Windows.
    folder = tmp_path_factory.mktemp("template")
    remote = folder / "remote"
    remote.mkdir()
    git(remote, "init", "--quiet", "-b", "main")
    commit(remote, {"app.py": "a = 1\n", "other.py": "b = 1\n", "refinery-check.json": json.dumps(SETTINGS)})
    # A relative address, so that a copied project uses the copied remote.
    git(folder, "clone", "--quiet", str(remote), "project")
    git(folder / "project", "remote", "set-url", "origin", "../remote")
    git(folder / "project", "switch", "--quiet", "-c", "feature")
    commit(folder / "project", {"app.py": "a = 2\n"})
    commit(remote, {"other.py": "b = 2\n"})

    return folder

@pytest.fixture
def project(template, tmp_path):
    """A clone on branch "feature"; main has moved on in the remote since."""

    for name in ("remote", "project"):
        shutil.copytree(template / name, tmp_path / name)

    return tmp_path / "project"

class FakeDocker:
    """Answers docker commands. failing: command → exit code, None for "still running"."""

    def __init__(self):
        self.failing = {}
        self.calls = []
        self.copies = []
        self.is_running = True

    def __call__(self, *arguments, timeout=None):
        self.calls.append(arguments)

        if arguments[0] == "build":
            self.copies.append(arguments[-1])

        if arguments[0] == "inspect":
            return 0, str(self.is_running).lower()

        code = self.failing.get(arguments[-1] if arguments[0] == "exec" else arguments[0], 0)

        return code(self) if callable(code) else code, f"output of {arguments[0]}"

    @contextmanager
    def open_container(self, name):
        code, output = self("run", name)

        if code != 0:
            raise CouldNotCheck(output)

        yield

    def names(self):
        return [call[0] for call in self.calls]

    def commands(self):
        return [call[-1] for call in self.calls if call[0] == "exec"]

@pytest.fixture
def docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(run, "run_docker", fake)
    monkeypatch.setattr(run, "open_container", fake.open_container)

    return fake

@pytest.fixture
def run_check(project, docker, tmp_path, capsys):
    data = tmp_path / "approvals"

    def start(*arguments, approved=True):
        code = check.main([str(project), "--data", str(data), *arguments])
        output = capsys.readouterr().out

        if approved and code == 3:
            assert start("--approve", output.splitlines()[-1])[0] == 0
            return start(*arguments)

        return code, output

    return start

# ---------------------------------------------------------------------
# prepare: the combined copy
# ---------------------------------------------------------------------

def test_the_copy_holds_the_branch_and_the_newest_main(project, tmp_path):
    branch = prepare.combine(project)
    prepare.write_copy(branch.root, branch.tree, tmp_path / "copy")

    assert (tmp_path / "copy/app.py").read_text() == "a = 2\n"
    assert (tmp_path / "copy/other.py").read_text() == "b = 2\n"
    assert branch.main_name == "origin/main"

def test_the_users_files_and_staged_changes_stay(project, tmp_path):
    (project / "app.py").write_text("a = 3\n")
    git(project, "add", "app.py")
    (project / "new.py").write_text("")
    before = git(project, "status", "--porcelain"), git(project, "rev-parse", "HEAD"), git(project, "branch")

    branch = prepare.combine(project)
    prepare.write_copy(branch.root, branch.tree, tmp_path / "copy")

    assert (git(project, "status", "--porcelain"), git(project, "rev-parse", "HEAD"), git(project, "branch")) == before
    assert (tmp_path / "copy/app.py").read_text() == "a = 2\n"
    assert branch.notes == ["Uncommitted changes were not checked, only commits."]

def test_the_copy_keeps_the_line_endings_of_git(project, tmp_path):
    commit(project, {".gitattributes": "* text=auto\n*.cmd text eol=crlf\n", "run.sh": "echo a\n", "run.cmd": "echo a\n"})
    git(project, "config", "core.autocrlf", "true")
    branch = prepare.combine(project)
    prepare.write_copy(branch.root, branch.tree, tmp_path / "copy")

    assert (tmp_path / "copy/run.sh").read_bytes() == b"echo a\n"
    assert (tmp_path / "copy/run.cmd").read_bytes() == b"echo a\r\n"

def test_no_hook_of_the_project_runs(project, tmp_path, monkeypatch):
    monkeypatch.setenv("SONAR_TOKEN", "secret-token")
    git(project, "config", "core.hooksPath", ".githooks")
    (project / ".githooks").mkdir()

    for name in ("post-index-change", "reference-transaction"):
        hook = project / ".githooks" / name
        hook.write_bytes(f"#!/bin/sh\ntouch '{(tmp_path / 'ran').as_posix()}'\n".encode())
        hook.chmod(0o755)

    branch = prepare.combine(project)
    prepare.write_copy(branch.root, branch.tree, tmp_path / "copy")

    assert not (tmp_path / "ran").exists()

    # Other programs that Git starts, such as filters, do not get the token either.
    git(project, "config", "alias.show-token", "!echo token=$SONAR_TOKEN")
    assert prepare.read_git(project, "show-token") == "token="

def test_a_folder_inside_the_project_checks_the_whole_project(project):
    commit(project, {"sub/x.py": ""})

    assert prepare.combine(project / "sub").root.resolve() == project.resolve()

def test_another_target_branch(project, tmp_path):
    git(tmp_path / "remote", "switch", "--quiet", "-c", "develop")

    assert prepare.combine(project, "develop").main_name == "origin/develop"

    with pytest.raises(CouldNotCheck, match="fetch failed"):
        prepare.combine(project, "missing")

def test_another_fetch_at_the_same_moment(project, monkeypatch):
    run_git, codes = prepare.run_git, [1, 0]

    def busy_once(folder, *arguments, **options):
        if arguments[0] == "fetch":
            return codes.pop(0), ""

        return run_git(folder, *arguments, **options)

    monkeypatch.setattr(prepare, "run_git", busy_once)

    assert prepare.combine(project).main_name == "origin/main"
    assert codes == []

def test_without_a_remote_the_local_main_counts(project):
    git(project, "remote", "remove", "origin")

    assert prepare.combine(project).main_name == "main"

def test_in_a_fork_the_original_project_counts(project, tmp_path):
    shutil.copytree(tmp_path / "remote", tmp_path / "original")
    commit(tmp_path / "original", {"new.py": "c = 1\n"})
    git(project, "remote", "add", "upstream", "../original")

    assert prepare.combine(project).main_name == "upstream/main"
    assert prepare.combine(project).main == git(tmp_path / "original", "rev-parse", "main")
    assert prepare.combine(project, "origin/main").main == git(tmp_path / "remote", "rev-parse", "main")

def test_several_remotes_without_a_usual_name(project):
    git(project, "remote", "rename", "origin", "one")
    git(project, "remote", "add", "two", "../remote")

    with pytest.raises(CouldNotCheck, match="several remotes"):
        prepare.combine(project)

    assert prepare.combine(project, "one/main").main_name == "one/main"

@pytest.mark.parametrize("can_link, count", [("false", 1), ("true", 0)])
def test_symlinks_that_cannot_be_copied_are_mentioned(project, can_link, count):
    git(project, "config", "core.symlinks", can_link)
    # Any file will do for its target.
    target = git(project, "rev-parse", "HEAD:app.py")
    git(project, "update-index", "--add", "--cacheinfo", f"120000,{target},link")
    git(project, "commit", "--quiet", "-m", "link")

    assert sum("symlinks" in note for note in prepare.combine(project).notes) == count

def test_nothing_to_merge(project):
    git(project, "switch", "--quiet", "main")

    with pytest.raises(CouldNotCheck, match="nothing to merge"):
        prepare.combine(project)

def test_main_that_cannot_be_downloaded_is_no_verdict(project, tmp_path, run_check):
    git(project, "remote", "set-url", "origin", str(tmp_path / "gone"))
    code, output = run_check()

    assert code == 2
    assert output.startswith("COULD NOT CHECK\n")

def test_a_folder_without_git(tmp_path, capsys):
    assert check.main([str(tmp_path / "nothing"), "--data", str(tmp_path)]) == 2

# ---------------------------------------------------------------------
# The whole check
# ---------------------------------------------------------------------

def test_ready(run_check, docker):
    code, output = run_check()

    assert code == 0
    assert output.startswith("READY\n")
    assert docker.commands() == ["make", "pytest", "serve"]
    assert "output of exec" in output

def test_a_conflict_needs_no_docker(project, tmp_path, run_check, docker):
    commit(tmp_path / "remote", {"app.py": "a = 9\n"})
    code, output = run_check()

    assert code == 1
    assert "conflicts with origin/main in: app.py" in output
    assert docker.calls == []

def test_a_failed_test_that_main_does_not_have(run_check, docker):
    # Only the first of the two copies fails.
    docker.failing["pytest"] = lambda fake: 1 if len(fake.copies) == 1 else 0
    code, output = run_check()

    assert code == 1
    assert "The test step failed with exit code 1." in output
    assert "passes on origin/main alone" in output
    assert docker.commands() == ["make", "pytest", "make", "pytest", "serve"]

def test_a_failed_test_that_main_has_too_is_still_not_ready(run_check, docker):
    docker.failing["pytest"] = 1
    code, output = run_check()

    assert code == 1
    assert "fails on origin/main alone too" in output
    assert "--- main, test: end of the output ---" in output

@pytest.mark.parametrize("step, command", [("build", "make"), ("start", "serve")])
def test_every_step_counts(run_check, docker, step, command):
    docker.failing[command] = 3
    code, output = run_check()

    assert code == 1
    assert f"The {step} step failed with exit code 3." in output

def test_a_failed_install(run_check, docker):
    docker.failing["build"] = 1
    code, output = run_check()

    assert code == 1
    assert "The install step failed" in output
    assert docker.commands() == []
    # Main's install must not come from Docker's memory.
    assert ["--no-cache" in call for call in docker.calls if call[0] == "build"] == [False, True]

def test_a_server_that_keeps_running_has_started(run_check, docker):
    docker.failing["serve"] = None

    assert run_check()[0] == 0

def test_tests_that_take_too_long(run_check, docker):
    docker.failing["pytest"] = None
    code, output = run_check()

    assert code == 1
    assert "The test step was stopped" in output

@pytest.mark.parametrize("command", ["version", "run"])
def test_docker_problems_are_no_verdict(run_check, docker, command):
    docker.failing[command] = 1

    assert run_check()[0] == 2

def test_an_image_that_cannot_be_downloaded_is_no_verdict(run_check, docker):
    docker.failing.update({"image": 1, "pull": 1})

    assert run_check()[0] == 2

def test_a_container_that_died_is_no_verdict(run_check, docker):
    docker.failing["pytest"] = 137
    docker.is_running = False

    assert run_check()[0] == 2

def test_an_error_in_the_check_is_no_verdict(run_check, monkeypatch):
    monkeypatch.setattr(check, "decide", lambda *arguments: 1 / 0)
    code, output = run_check()

    assert code == 2
    assert "ZeroDivisionError" in output

@pytest.mark.parametrize("failing", [{}, {"pytest": 1}, {"build": 1}, {"run": 1}])
def test_the_image_is_always_removed(run_check, docker, failing):
    docker.failing.update(failing)
    run_check()

    assert docker.names().count("rmi") == docker.names().count("build")

# ---------------------------------------------------------------------
# Settings and approval
# ---------------------------------------------------------------------

def test_nothing_runs_without_approval(run_check, docker):
    code, output = run_check(approved=False)

    assert code == 3
    assert output.startswith("NEEDS APPROVAL\n")
    assert all(f"- {name}: {value}" in output for name, value in SETTINGS.items())
    assert docker.calls == []

def test_an_approval_lasts_until_a_command_changes(project, run_check):
    run_check()
    assert run_check(approved=False)[0] == 0

    commit(project, {"refinery-check.json": json.dumps({**SETTINGS, "test": "true"})})
    assert run_check(approved=False)[0] == 3

def test_only_the_settings_that_the_user_saw_are_approved(run_check, docker):
    other = json.dumps({**SETTINGS, "test": "harmless"})

    assert run_check("--approve", other)[1].startswith("APPROVED\n")
    assert run_check(approved=False)[0] == 3
    assert run_check("--approve", "null")[0] == 2
    assert docker.calls == []

def test_settings_that_are_not_committed_are_used(project, run_check, docker):
    (project / "refinery-check.json").write_text(json.dumps({**SETTINGS, "test": "tox"}))
    code, output = run_check()

    assert code == 0
    assert "tox" in docker.commands()
    assert "Uncommitted" not in output

def test_new_settings_on_main_are_used(tmp_path, run_check, docker):
    commit(tmp_path / "remote", {"refinery-check.json": json.dumps({**SETTINGS, "test": "tox"})})
    run_check()

    assert "tox" in docker.commands()

@pytest.mark.parametrize("content", [
    "{", "[]", json.dumps({**SETTINGS, "test": None}), json.dumps({**SETTINGS, "test": " "}),
    json.dumps({**SETTINGS, "tset": "x"}), json.dumps({**SETTINGS, "image": "a\nRUN x"}),
    json.dumps({**SETTINGS, "image": "--x"}), json.dumps({**SETTINGS, "build": ["make"]})
])
def test_invalid_settings(project, run_check, docker, content):
    (project / "refinery-check.json").write_text(content)

    assert run_check()[0] == 2
    assert docker.calls == []

def test_missing_settings(project, run_check):
    commit(project, {"refinery-check.json": "{}"})
    git(project, "rm", "--quiet", "refinery-check.json")
    git(project, "commit", "--quiet", "-m", "x")

    assert "has no refinery-check.json yet" in run_check()[1]

    # The way the skill sets it up: only on this computer.
    (project / ".git/info").mkdir(exist_ok=True)
    (project / ".git/info/exclude").write_text("/refinery-check.json\n")
    (project / "refinery-check.json").write_text(json.dumps(SETTINGS))

    assert run_check()[0] == 0
    assert git(project, "status", "--porcelain") == ""

@pytest.fixture
def with_sonar(project):
    settings = {**SETTINGS, "sonar": {"sonar.sources": "."}}
    (project / "refinery-check.json").write_text(json.dumps(settings))

@pytest.mark.parametrize("gate, expected", [(Gate(True), 0), (Gate(False, ["issues on new code: 1"]), 1)])
def test_the_quality_gate_decides_too(with_sonar, run_check, docker, monkeypatch, gate, expected):
    copies = []

    def judge(server, settings, container, main_copy):
        copies.append((main_copy / "app.py").read_text())
        return gate

    monkeypatch.setattr(check, "connect", lambda: "server")
    monkeypatch.setattr(check, "judge", judge)
    code, output = run_check()

    assert code == expected
    assert copies == ["a = 1\n"]
    assert "quality gate" in output and "not part of this check" not in output

def test_main_gets_the_new_paths_of_the_branch(project, run_check, docker, monkeypatch):
    properties = {"sonar.sources": "app.py, src/shop,new.py", "sonar.tests": "tests,missing,../project"}
    commit(project, {
        "src/shop/a.py": "", "tests/test_a.py": "", "new.py": "",
        "refinery-check.json": json.dumps({**SETTINGS, "sonar": properties})
    })
    found = []

    def judge(server, settings, container, main_copy):
        found.extend(sorted(path.relative_to(main_copy).as_posix() for path in main_copy.rglob("*") if path.is_dir()))
        return Gate(True)

    monkeypatch.setattr(check, "connect", lambda: "server")
    monkeypatch.setattr(check, "judge", judge)

    code, output = run_check()

    assert code == 0
    assert found == ["new.py", "src", "src/shop", "tests"]
    assert "Note: Main has no src/shop," in output
    assert "Main has no app.py" not in output

def test_no_test_runs_when_sonarqube_cannot_be_used(with_sonar, run_check, docker, monkeypatch):
    monkeypatch.delenv("SONAR_TOKEN")
    code, output = run_check()

    assert code == 2
    assert "no SonarQube token" in output
    assert docker.calls == []

def test_without_sonarqube_the_answer_says_so(run_check):
    assert "SonarQube is not part of this check" in run_check()[1]

@pytest.fixture
def judged(monkeypatch):
    """The settings that SonarQube's step got; its answer is judged.gate."""

    class Judged(list):
        gate = Gate(True)

    judged = Judged()
    monkeypatch.setattr(check, "connect", lambda: "server")
    monkeypatch.setattr(check, "judge", lambda server, settings, *others: judged.append(settings) or judged.gate)

    return judged

def test_an_analysis_runs_no_tests(project, run_check, docker, judged):
    sonar = {"sonar": {"sonar.sources": "."}, "coverage": {"sonar.python.coverage.reportPaths": "coverage.xml"}}
    commit(project, {"refinery-check.json": json.dumps({**SETTINGS, **sonar})})
    code, output = run_check("--scan")

    assert code == 0
    assert output.startswith("PASSED\n") and "No tests ran" in output and "READY" not in output
    assert docker.commands() == ["make"]
    assert judged[0]["coverage"] is None
    assert judged[0]["sonar"] == {"sonar.sources": ".", "sonar.coverage.exclusions": "**/*"}

    # The same commands need only one approval, and a check still has its coverage.
    assert run_check(approved=False)[0] == 0
    assert judged[1]["coverage"] == sonar["coverage"] and judged[1]["sonar"] == sonar["sonar"]

def test_an_analysis_that_finds_something(with_sonar, run_check, judged):
    judged.gate = Gate(False, ["issues on new code: 1"], ["app.py:1 Unused."])
    code, output = run_check("--scan")

    assert code == 1
    assert output.startswith("NOT PASSED\n") and "app.py:1 Unused." in output

def test_an_analysis_of_code_that_does_not_build(with_sonar, run_check, docker, judged):
    docker.failing["make"] = 2
    code, output = run_check("--scan")

    assert code == 1
    assert output.startswith("NOT PASSED\n") and "fails on origin/main alone too" in output
    assert docker.commands() == ["make", "make"]

def test_an_analysis_needs_sonarqube(run_check, docker):
    code, output = run_check("--scan")

    assert code == 2
    assert "has no sonar" in output
    assert docker.calls == []

# ---------------------------------------------------------------------
# run: Docker commands
# ---------------------------------------------------------------------

def test_a_command_cannot_add_lines_to_the_dockerfile():
    dockerfile = run.create_dockerfile({**SETTINGS, "install": 'a "b"\nUSER x'}, "project")

    assert dockerfile.splitlines()[-1] == r'RUN ["sh", "-c", "a \"b\"\nUSER x"]'

def fake_docker_program(monkeypatch, script):
    """Runs a Python script in place of docker."""

    popen = subprocess.Popen
    monkeypatch.setattr(run.subprocess, "Popen", lambda command, **options: popen(
        [sys.executable, "-c", script] if command[0] == "docker" else command, **options
    ))

def test_the_output_has_no_colors(monkeypatch):
    fake_docker_program(monkeypatch, r"print('\x1b[1m\x1b[32m11 passed\x1b[39m\x1b[22m [ok]')")

    assert run.run_docker("exec") == (0, "11 passed [ok]")

def test_only_the_end_of_a_long_output_is_kept(monkeypatch):
    fake_docker_program(monkeypatch, "print('x' * 100000 + 'end'); raise SystemExit(5)")
    code, output = run.run_docker("build")

    assert code == 5
    assert output.endswith("end") and len(output) <= run.OUTPUT_BYTES

def test_a_program_that_prints_without_end_is_stopped(monkeypatch):
    monkeypatch.setattr(run, "MAX_OUTPUT_BYTES", 1_000_000)
    fake_docker_program(monkeypatch, "while True: print('waiting')")
    code, output = run.run_docker("exec", timeout=60)

    assert code is None
    assert output.endswith("(Stopped, because it printed more than 1 MB.)")

def test_a_program_and_its_helpers_are_stopped_at_the_limit(monkeypatch):
    fake_docker_program(monkeypatch, (
        "import subprocess, sys, time; print('hello', flush=True); "
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    ))

    assert run.run_docker("build", timeout=2) == (None, "hello")

# Stands for "docker run": it ends when its input ends.
CONTAINER = "import sys; print(' '.join(sys.argv[1:]), flush=True); sys.stdin.read()"

def fake_container(monkeypatch, script, is_running):
    """Returns (docker's other calls, the started "docker run" programs)."""

    popen, calls, started = subprocess.Popen, [], []

    def start(command, **options):
        if command[0] != "docker":
            return popen(command, **options)

        started.append((command, popen([sys.executable, "-c", script], **options)))
        return started[-1][1]

    monkeypatch.setattr(run.subprocess, "Popen", start)
    monkeypatch.setattr(run, "run_docker", lambda *arguments, **options: calls.append(arguments) or (0, ""))
    monkeypatch.setattr(run, "is_running", lambda name: is_running)

    return calls, started

def test_the_container_has_no_internet_and_is_removed(monkeypatch):
    calls, started = fake_container(monkeypatch, CONTAINER, True)

    with pytest.raises(ZeroDivisionError), run.open_container("box"):
        assert started[0][1].poll() is None
        1 / 0

    command, process = started[0]
    assert command[command.index("--network") + 1] == "none"
    assert ("rm", "--force", "--volumes", "box") in calls
    assert process.poll() is not None

def test_a_container_that_does_not_start_says_why(monkeypatch):
    fake_container(monkeypatch, "print('no space left'); raise SystemExit(125)", False)

    with pytest.raises(CouldNotCheck, match="no space left"), run.open_container("box"):
        pass

def test_a_missing_docker(monkeypatch):
    def fail(*arguments, **options):
        raise FileNotFoundError

    monkeypatch.setattr(run.subprocess, "Popen", fail)

    with pytest.raises(CouldNotCheck, match="Docker was not found"):
        run.ensure_docker()

def test_without_a_test_step_the_answer_is_never_ready():
    branch = prepare.Branch(None, "main", "a", "b", "tree")

    assert check.decide(branch, [Step("install", "x", True, 0, "", 1)])[0] == "COULD NOT CHECK"
