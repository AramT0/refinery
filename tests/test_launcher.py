import json
import os
import queue
import sys
import threading
from pathlib import Path
import time

import pytest

import bootstrap
import launcher

FAKE_SERVER = '''
import json, sys
initialized = False
for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if method == "notifications/initialized":
        initialized = True
        continue
    if "id" not in message:
        continue
    if method == "initialize":
        if "{mode}" == "die":
            sys.exit(3)
        result = {{"protocolVersion": message["params"]["protocolVersion"], "capabilities": {{}}, "serverInfo": {{"name": "fake"}}}}
    elif method == "tools/list":
        result = {{"tools": [{{"name": "real_tool", "initialized": initialized}}]}}
    else:
        result = {{}}
    print(json.dumps({{"jsonrpc": "2.0", "id": message["id"], "result": result}}), flush=True)
'''

class Client:
    """Claude Code's side of the launcher's stdin and stdout."""

    def __init__(self, prepare, server_script, exits):
        in_read, self.in_write = os.pipe()
        self.out_read, out_write = os.pipe()

        self.launcher = launcher.Launcher(
            os.fdopen(in_read, "rb"),
            os.fdopen(out_write, "wb"),
            prepare,
            server_script=server_script,
            on_server_exit=exits.append
        )

        self.messages = queue.Queue()
        self.thread = threading.Thread(target=self.launcher.run, daemon=True)
        self.thread.start()
        threading.Thread(target=self.read_output, daemon=True).start()

    def read_output(self):
        with os.fdopen(self.out_read, "rb") as stream:
            for line in stream:
                self.messages.put(json.loads(line))

    def send(self, message):
        os.write(self.in_write, (json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode())

    def receive(self, timeout=20):
        return self.messages.get(timeout=timeout)

    def request(self, request_id, method, params=None):
        self.send({"id": request_id, "method": method, "params": params or {}})

        # Notifications may arrive in between.
        while True:
            message = self.receive()

            if message.get("id") == request_id:
                return message

    def close(self):
        os.close(self.in_write)
        self.thread.join(timeout=20)

def initialize(client):
    response = client.request(1, "initialize", {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"}
    })
    client.send({"method": "notifications/initialized"})
    return response

@pytest.fixture
def fake_server(tmp_path):
    def make(mode="normal"):
        path = tmp_path / f"fake_server_{mode}.py"
        path.write_text(FAKE_SERVER.format(mode=mode), encoding="utf-8")
        return path

    return make

def test_answers_at_once_while_the_environment_is_prepared(fake_server):
    release = threading.Event()

    def prepare():
        release.wait(20)
        return sys.executable

    client = Client(prepare, fake_server(), [])

    response = initialize(client)
    assert response["result"]["capabilities"]["tools"]["listChanged"] is True
    assert response["result"]["protocolVersion"] == "2025-06-18"

    tools = client.request(2, "tools/list")["result"]["tools"]
    assert [tool["name"] for tool in tools] == ["check_setup"]

    status = client.request(3, "tools/call", {"name": "check_setup", "arguments": {}})["result"]
    assert "preparing its Python environment" in status["content"][0]["text"]
    assert status["isError"] is False

    assert client.request(4, "ping")["result"] == {}
    assert client.request(5, "unknown/method")["error"]["code"] == launcher.METHOD_NOT_FOUND

    release.set()
    client.close()

def test_switches_to_the_real_server_and_announces_its_tools(fake_server):
    client = Client(lambda: sys.executable, fake_server(), [])
    initialize(client)

    deadline = time.monotonic() + 20

    while True:
        message = client.receive(timeout=deadline - time.monotonic())

        if message.get("method") == "notifications/tools/list_changed":
            break

    tools = client.request(10, "tools/list")["result"]["tools"]

    # Passed through to the real server, which was initialized first.
    assert tools == [{"name": "real_tool", "initialized": True}]

    client.close()

def test_setup_failure_is_explained_by_check_setup(fake_server):
    def prepare():
        raise bootstrap.SetupFailed("Python 3.12 or newer was not found")

    client = Client(prepare, fake_server(), [])
    initialize(client)

    deadline = time.monotonic() + 20

    while client.launcher.state != "failed" and time.monotonic() < deadline:
        time.sleep(0.05)

    status = client.request(2, "tools/call", {"name": "check_setup", "arguments": {}})["result"]
    assert status["isError"] is True
    assert "Python 3.12 or newer was not found" in status["content"][0]["text"]
    assert "/mcp" in status["content"][0]["text"]

    client.close()

def test_server_that_dies_while_starting_is_reported(fake_server):
    client = Client(lambda: sys.executable, fake_server("die"), [])
    initialize(client)

    deadline = time.monotonic() + 20

    while client.launcher.state != "failed" and time.monotonic() < deadline:
        time.sleep(0.05)

    assert client.launcher.state == "failed"
    assert "did not answer" in client.launcher.problem

    client.close()

def test_garbage_and_notifications_get_no_answer(fake_server):
    release = threading.Event()
    client = Client(lambda: release.wait(20) and sys.executable, fake_server(), [])

    os.write(client.in_write, b"not json\n")
    client.send({"method": "notifications/cancelled", "params": {}})
    initialize(client)

    with pytest.raises(queue.Empty):
        client.receive(timeout=0.3)

    release.set()
    client.close()

# ----- bootstrap -----

@pytest.fixture
def venv(tmp_path):
    """A venv whose files look able to start: made from the running Python."""

    path = tmp_path / "venv"

    for python in (bootstrap.server_python(path), bootstrap.venv_python(path)):
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_bytes(b"MZ not empty")

    home = Path(sys._base_executable).parent
    (path / "pyvenv.cfg").write_text(f"home = {home}\n", encoding="utf-8")
    return path

def write_stamp(venv, **values):
    (venv / bootstrap.STAMP_NAME).write_text(json.dumps(values), encoding="utf-8")

def test_ready_depends_only_on_the_requirements(venv):
    write_stamp(venv, requirements=bootstrap.get_requirements_hash(), executable="another python", python="3.13.0")
    assert bootstrap.is_ready(venv)

    write_stamp(venv, requirements="old")
    assert not bootstrap.is_ready(venv)

def test_ready_needs_the_server_python(venv):
    write_stamp(venv, requirements=bootstrap.get_requirements_hash())
    bootstrap.server_python(venv).unlink()

    assert not bootstrap.is_ready(venv)

@pytest.mark.parametrize("content", ["", str(os.getpid())])
def test_lock_file_left_by_an_ended_process_does_not_block(tmp_path, content):
    # Empty, or with the number of a process that runs (Windows reuses them).
    lock_path = tmp_path / "test.lock"
    lock_path.write_text(content, encoding="utf-8")

    with bootstrap.file_lock(lock_path, timeout=0):
        pass

    with bootstrap.file_lock(lock_path, timeout=0):
        pass

def test_held_lock_is_waited_for(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "INSTALL_TIMEOUT", 0)

    with bootstrap.file_lock(tmp_path / "test.lock"):
        with pytest.raises(bootstrap.SetupFailed, match="still running"), bootstrap.file_lock(tmp_path / "test.lock"):
            pass

def test_lock_is_free_after_an_error(tmp_path):
    with pytest.raises(KeyError), bootstrap.file_lock(tmp_path / "test.lock"):
        raise KeyError("boom")

    with bootstrap.file_lock(tmp_path / "test.lock", timeout=0):
        pass

def test_too_old_python_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "MINIMUM_PYTHON", (99, 0))

    with pytest.raises(bootstrap.SetupFailed, match="needs Python 99.0"):
        bootstrap.prepare(tmp_path)

def test_ready_environment_is_returned_without_installing(venv, monkeypatch):
    write_stamp(venv, requirements=bootstrap.get_requirements_hash())
    monkeypatch.setattr(bootstrap, "install", lambda path: pytest.fail("installed again"))

    assert bootstrap.prepare(venv.parent) == bootstrap.server_python(venv)

@pytest.mark.parametrize("value", ["", "${CLAUDE_PLUGIN_DATA}"])
def test_unset_data_folder_is_reported(monkeypatch, value):
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", value)

    with pytest.raises(bootstrap.SetupFailed, match="CLAUDE_PLUGIN_DATA"):
        bootstrap.get_data_dir(value)

def test_data_folder_argument_wins_over_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", "${CLAUDE_PLUGIN_DATA}")
    assert bootstrap.get_data_dir(str(tmp_path)) == tmp_path

    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path))
    assert bootstrap.get_data_dir("${CLAUDE_PLUGIN_DATA}") == tmp_path


# BUG-12: a venv that cannot start is not taken for ready.
@pytest.mark.parametrize("break_it", [
    lambda venv: bootstrap.server_python(venv).write_bytes(b""),
    lambda venv: bootstrap.venv_python(venv).unlink(),
    lambda venv: (venv / "pyvenv.cfg").unlink(),
    lambda venv: (venv / "pyvenv.cfg").write_text("home = " + str(venv / "uninstalled") + "\n", encoding="utf-8"),
])
def test_broken_venv_is_not_ready(venv, break_it):
    write_stamp(venv, requirements=bootstrap.get_requirements_hash())
    assert bootstrap.is_ready(venv)

    break_it(venv)

    assert not bootstrap.is_ready(venv)
    assert bootstrap.find_venv_problem(venv)

def test_broken_venv_is_repaired_not_run(venv, monkeypatch):
    write_stamp(venv, requirements=bootstrap.get_requirements_hash())
    bootstrap.server_python(venv).write_bytes(b"")
    installed = []
    monkeypatch.setattr(bootstrap, "install", lambda path: installed.append(path))

    bootstrap.prepare(venv.parent)

    assert installed == [venv]
