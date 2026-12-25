"""Checks that run on this computer instead of in a container, with real programs."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
import pytest
import check
import run
from run import Folder
from sonar import Gate
from test_branch_check import git, project, template  # noqa: F401

LOCAL = Path(run.__file__).with_name("local.py")

def python(code):
    """A command. code must not hold double quotes."""

    return f'"{sys.executable}" -c "{code}"'

@pytest.fixture
def checks(tmp_path, monkeypatch):
    folder = tmp_path / "checks"
    monkeypatch.setattr(check, "LOCAL_FOLDER", folder)

    def fail(*arguments, **options):
        raise AssertionError("Docker was used")

    monkeypatch.setattr(run, "run_docker", fail)

    return folder

@pytest.fixture
def run_local(project, checks, tmp_path, capsys):  # noqa: F811
    def start(*arguments, approved=True, **settings):
        if settings:
            settings = {"run": "local", "test": python("pass"), **settings}
            (project / "refinery-check.json").write_text(json.dumps(settings))

        code = check.main([str(project), "--data", str(tmp_path / "data"), *arguments])
        output = capsys.readouterr().out

        if approved and code == 3:
            assert start("--approve", output.splitlines()[-1])[0] == 0
            return start(*arguments)

        return code, output

    return start

def test_ready_without_docker(run_local, checks):
    code, output = run_local(
        install=python("open('installed', 'w')"), test=python("open('installed'); print(open('app.py').read())")
    )

    assert code == 0
    assert "a = 2" in output
    assert "ran on this computer" in output
    assert not checks.exists()

def test_a_failed_test(run_local, checks):
    code, output = run_local(test=python("import sys; sys.exit(3)"))

    assert code == 1
    assert "The test step failed with exit code 3." in output and "fails on origin/main alone too" in output
    assert not checks.exists()

def test_the_commands_mean_the_same_on_every_system(run_local):
    code, output = run_local(test=(
        """export A='a  "b" *'; test -f app.py && (exit 3) || echo "$A" 'c\\d' "$REFINERY_COMMAND"; """
        'for i in 1 2; do echo "line $i" | sed s/line/row/; done; echo *.json'
    ))

    assert code == 0
    assert 'a  "b" * c\\d \n' in output and "row 1\n" in output and "row 2\n" in output
    assert "\nrefinery-check.json" in output

@pytest.mark.skipif(os.name == "nt", reason="Windows has no such rights")
def test_the_scanner_may_read_the_copy(run_local):
    before = os.umask(0o077)

    try:
        output = run_local(test="touch new && ls -l app.py new && ls -ld ..")[1]
    finally:
        os.umask(before)

    assert output.count("-rw-r--r--") == 2 and "drwx------" in output

@pytest.mark.skipif(os.name != "nt", reason="every other system has sh")
def test_windows_without_sh(monkeypatch):
    monkeypatch.setattr(run, "read_git", lambda *arguments: "/nowhere/mingw64/libexec/git-core")
    monkeypatch.setattr(run.shutil, "which", lambda name: None)

    with pytest.raises(run.CouldNotCheck, match="Git for Windows"):
        run.find_shell()

def test_the_users_project_is_not_the_place_where_it_runs(run_local, project):  # noqa: F811
    run_local(test=python("open('app.py', 'w'); open('new', 'w')"))

    assert git(project, "status", "--porcelain") == "M refinery-check.json"

def test_a_program_that_keeps_running_has_started(run_local, monkeypatch):
    monkeypatch.setattr(run, "START_SECONDS", 2)

    assert run_local(start=python("import time; time.sleep(60)"))[0] == 0

def test_the_commands_do_not_get_the_token(run_local):
    output = run_local(test=python("import os; print(os.environ.get('SONAR_TOKEN'), os.environ['CI'])"))[1]

    assert "None true" in output

# Writes its number every moment, for as long as it lives.
HELPER = "import time\nwhile True:\n    open('alive', 'a').write('x')\n    time.sleep(0.05)\n"

def is_alive(folder):
    size = (folder / "alive").stat().st_size
    time.sleep(0.6)

    return (folder / "alive").stat().st_size > size

def wait_for(path):
    deadline = time.monotonic() + 20

    while not path.exists():
        assert time.monotonic() < deadline
        time.sleep(0.05)

@pytest.mark.parametrize("ending", ["pass", "time.sleep(60)"])
def test_helpers_end_with_the_step(tmp_path, monkeypatch, ending):
    monkeypatch.setattr(run, "STEP_TIMEOUT", 3)
    (tmp_path / "helper.py").write_text(HELPER)
    step = run.run_locally("test", python(
        "import os, subprocess, sys, time; subprocess.Popen([sys.executable, 'helper.py']); "
        f"[time.sleep(0.1) for i in range(100) if not os.path.exists('alive')]; {ending}"
    ), tmp_path)

    assert step.passed == (ending == "pass")
    assert not is_alive(tmp_path)

def test_a_check_that_is_stopped_halfway_leaves_nothing_running(tmp_path):
    (tmp_path / "helper.py").write_text(HELPER)
    process = subprocess.Popen(
        [sys.executable, str(LOCAL), run.find_shell(), f'"{sys.executable}" helper.py'], cwd=tmp_path, stdin=subprocess.PIPE,
        start_new_session=os.name != "nt"
    )
    wait_for(tmp_path / "alive")
    assert is_alive(tmp_path)

    # What happens when the check's own program is gone.
    process.stdin.close()
    process.wait(10)
    assert not is_alive(tmp_path)

def test_the_approval_warns(run_local):
    code, output = run_local(approved=False, install="x")

    assert code == 3
    assert "WARNING" in output and "- run: local" in output

def test_docker_never_becomes_local_quietly(run_local, project):  # noqa: F811
    settings = {"image": "python:3.12", "test": python("pass")}
    codes = []

    for changed in (settings, {**settings, "run": "docker"}, {"test": settings["test"], "run": "local"}):
        (project / "refinery-check.json").write_text(json.dumps(changed))
        output = run_local(approved=False)[1]
        assert output.startswith("NEEDS APPROVAL")
        codes.append(output.splitlines()[-1])

    # Naming the default is no change.
    assert codes[0] == codes[1] != codes[2]

@pytest.mark.parametrize("changes", [{"image": "python:3.12"}, {"run": "here"}, {"run": None}, {"test": None}])
def test_invalid_local_settings(run_local, changes):
    assert run_local(**{"install": None, **changes})[0] == 2

def test_only_old_copies_are_removed(run_local, checks):
    for name in ("check-old", "check-new", "mine"):
        (checks / name).mkdir(parents=True)

    for name in ("check-old", "mine"):
        os.utime(checks / name, (1, 1))

    run_local(install=None)

    assert sorted(path.name for path in checks.iterdir()) == ["check-new", "mine"]

def test_old_copies_of_docker_runs_are_removed_too(tmp_path, monkeypatch):
    monkeypatch.setattr(check.tempfile, "gettempdir", lambda: str(tmp_path))
    (tmp_path / "refinery-check-old").mkdir()
    os.utime(tmp_path / "refinery-check-old", (1, 1))

    with check.open_folder(False, []) as folder:
        assert [path.name for path in tmp_path.iterdir()] == [folder.name]

def test_long_paths_are_deleted_too(tmp_path, monkeypatch):
    monkeypatch.setattr(check.tempfile, "gettempdir", lambda: str(tmp_path))
    notes = []

    with check.open_folder(False, notes) as folder:
        prefix = "\\\\?\\" if os.name == "nt" else ""
        os.makedirs(prefix + os.path.join(folder, *["a_long_folder_name"] * 15))

    assert not folder.exists()
    assert notes == []

def test_an_analysis_that_has_nothing_to_run(run_local, monkeypatch):
    monkeypatch.setattr(check, "connect", lambda: "server")
    monkeypatch.setattr(check, "ensure_docker", lambda: None)
    monkeypatch.setattr(check, "judge", lambda server, settings, place, main: Gate(isinstance(place, Folder)))
    run_local(sonar={"sonar.sources": "."})

    assert run_local("--scan")[1].startswith("PASSED\n")

def test_the_scanner_sees_the_folder(tmp_path):
    folder = Folder(tmp_path)
    (tmp_path / "coverage.xml").write_text("")

    assert folder.mount == ("--volume", f"{tmp_path}:/app:ro")
    assert folder.has_file("coverage.xml") and not folder.has_file("other.xml")

@pytest.mark.parametrize("before, after", [
    ("<source>{path}{s}shop</source>", "<source>/app/shop</source>"),
    ("SF:{path}{s}a b{s}c.ts\nDA:1,1", "SF:/app/a b/c.ts\nDA:1,1"),
    ('"{path}{s}a.py": 1', '"/app/a.py": 1'), ("<source>{path}</source>", "<source>/app</source>"),
    ("SF:src/a.ts", "SF:src/a.ts"), ("shop/a.go:3.2,4.5 1 1", "shop/a.go:3.2,4.5 1 1")
])
def test_full_paths_in_coverage_files(tmp_path, before, after):
    folder = tmp_path.resolve() / "copy"
    (folder / "out").mkdir(parents=True)
    file = folder / "out/coverage"
    file.write_text(before.format(path=folder, s=os.sep), newline="\n")
    Folder(folder).adapt("out/*")

    assert file.read_text() == after

@pytest.mark.skipif(os.name != "nt", reason="elsewhere a backslash is a part of a name")
@pytest.mark.parametrize("before, after", [
    ("SF:src\\a b.ts\nDA:1,1", "SF:src/a b.ts\nDA:1,1"), ('filename="src\\a b.ts"', 'filename="src/a b.ts"'),
    ('"src\\\\a b.ts": 1', '"src/a b.ts": 1'), ("SF:src/a b.ts", "SF:src/a b.ts"),
    ("FN:1,a\\d", "FN:1,a\\d"), ('"{path}\\\\src\\\\a b.ts"', '"/app/src/a b.ts"')
])
def test_backslashes_in_coverage_files(tmp_path, before, after):
    folder = tmp_path.resolve() / "copy"
    (folder / "src").mkdir(parents=True)
    (folder / "src/a b.ts").write_text("")
    file = folder / "coverage"
    file.write_text(before.replace("{path}", str(folder).replace("\\", "\\\\")), newline="\n")
    Folder(folder).adapt("coverage")

    assert file.read_text() == after

def test_files_outside_of_the_copy_stay(tmp_path):
    folder = tmp_path.resolve() / "copy"
    folder.mkdir()
    (tmp_path / "mine").write_text(str(folder))
    Folder(folder).adapt("../mine")

    assert (tmp_path / "mine").read_text() == str(folder)
