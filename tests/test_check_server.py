"""The plugin's own MCP server, started as a real program, with a stand-in for check.py."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
import pytest
from server import Server
from test_local_run import is_alive, wait_for

PLUGIN = Path(__file__).parent.parent / "plugins/refinery"

CHECK = """
import os, sys, time
if "slow" in sys.argv[1]:
    open(os.path.join(os.path.dirname(__file__), "started"), "w").close()
    time.sleep(60)
if "helper" in sys.argv[1]:
    # The real program, with a helper that writes every moment in place of docker.
    sys.path.insert(0, os.environ["SCRIPTS"])
    import check, run
    helper = "import time\\nwhile True: open('alive', 'a').write('x'); time.sleep(0.05)"
    check.check = lambda project, *_: run.run_program([sys.executable, "-c", helper], 60, cwd=project)
    sys.exit(check.main())
print("READY\\n\\u00e7", sys.argv[2:], os.environ.get("SONAR_TOKEN"))
"""

class Client:
    def __init__(self, folder):
        shutil.copy(PLUGIN / "scripts/server.py", folder)
        (folder / "check.py").write_text(CHECK, encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, str(folder / "server.py"), "the data"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            encoding="utf-8", env={**os.environ, "SONAR_TOKEN": "secret", "SCRIPTS": str(PLUGIN / "scripts")}
        )

    def send(self, method, request_id=None, **parameters):
        message = {"jsonrpc": "2.0", "method": method, "params": parameters}
        self.process.stdin.write(json.dumps(message if request_id is None else {**message, "id": request_id}) + "\n")
        self.process.stdin.flush()

    def ask(self, method, **parameters):
        self.send(method, 1, **parameters)

        return json.loads(self.process.stdout.readline())

    def check(self, name="check", **arguments):
        result = self.ask("tools/call", name=name, arguments=arguments)["result"]

        return result["isError"], result["content"][0]["text"]

@pytest.fixture
def client(tmp_path):
    client = Client(tmp_path)
    yield client
    client.process.kill()
    # Closes the pipes too; a test may have closed one already.
    client.process.__exit__(None, None, None)

def test_the_start_of_a_session(client):
    assert client.ask("initialize", protocolVersion="2025-06-18")["result"]["protocolVersion"] == "2025-06-18"
    client.send("notifications/initialized")
    assert [tool["name"] for tool in client.ask("tools/list")["result"]["tools"]] == [
        "check", "scan", "approve"
    ]
    assert client.ask("ping")["result"] == {}
    assert client.ask("resources/list")["error"]["code"] == -32601

def test_a_check(client, tmp_path):
    is_error, text = client.check(project=str(tmp_path), into="--data=x", approve="abc", settings={"test": "x"})

    assert not is_error
    assert text.startswith("READY\n\u00e7")
    # Only the tool that asks the user can approve.
    assert "['--data=the data', '--into=--data=x'] secret" in text

def test_claude_code_asks_the_user_before_an_approval(client, tmp_path):
    tools = {tool["name"]: tool.get("_meta") for tool in client.ask("tools/list")["result"]["tools"]}

    assert tools["approve"] == {"anthropic/requiresUserInteraction": True}
    assert '--approve={"test": "x"}' in client.check("approve", project=str(tmp_path), settings={"test": "x"})[1]

def test_an_analysis(client, tmp_path):
    assert "['--data=the data', '--scan']" in client.check("scan", project=str(tmp_path))[1]

@pytest.mark.parametrize("project", [None, "shop", "--data=x", 5])
def test_a_project_without_a_full_path(client, project):
    assert client.check(project=project)[0]

def test_the_server_answers_during_a_check_and_ends_with_its_input(client, tmp_path):
    slow = str(tmp_path / "slow")
    client.send("tools/call", 7, name="check", arguments={"project": slow})
    deadline = time.monotonic() + 20

    while not (tmp_path / "started").exists():
        assert time.monotonic() < deadline
        time.sleep(0.05)

    assert client.ask("ping")["id"] == 1
    client.send("notifications/cancelled", requestId=7)
    # The cancelled call has no answer.
    assert client.ask("ping")["id"] == 1
    client.process.stdin.close()
    assert client.process.wait(10) == 0

def test_a_cancelled_check_leaves_nothing_running(client, tmp_path):
    project = tmp_path / "helper"
    project.mkdir()
    client.send("tools/call", 7, name="check", arguments={"project": str(project)})
    wait_for(project / "alive")
    assert is_alive(project)

    client.send("notifications/cancelled", requestId=7)
    assert client.ask("ping")["id"] == 1
    time.sleep(1)
    assert not is_alive(project)

def test_cancel_ends_the_program():
    # In this program, unlike the test above, so that the coverage counts it.
    server = Server("the data", None)
    server.running[7] = process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    server.cancel(7)

    assert process.wait(10) != 0
    assert not server.running

@pytest.mark.skipif(os.name != "nt", reason="only Windows looks in the current folder")
def test_the_start_script_runs_no_program_of_the_project(tmp_path):
    for name in ("py", "python"):
        (tmp_path / f"{name}.cmd").write_text("@echo x > ran\n")

    env = {key: value for key, value in os.environ.items() if key.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
    subprocess.run(
        [str(PLUGIN / "bin/refinery-server.cmd"), "the data"], stdin=subprocess.DEVNULL, capture_output=True,
        env={**env, "REFINERY_PYTHON": ""}, cwd=tmp_path, timeout=60
    )

    assert not (tmp_path / "ran").exists()

def test_the_bar_uses_the_names_of_the_tools_and_skills(client):
    bar = (PLUGIN / "hooks/register.tsx").read_text(encoding="utf-8")
    tools = {tool["name"] for tool in client.ask("tools/list")["result"]["tools"]}

    # With another name, the bar would stay hidden without any error.
    assert set(re.findall(r"mcp__plugin_refinery_check__(\w+)", bar)) == tools - {"approve"}
    assert set(re.findall(r"'refinery:([\w-]+)'", bar)) == {folder.name for folder in (PLUGIN / "skills").iterdir()}

def test_the_plugin_gives_it_the_token():
    server = json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["check"]

    assert server["env"]["SONAR_TOKEN"] == "${user_config.sonar_token}"
    assert server["command"] == "${CLAUDE_PLUGIN_ROOT}/bin/refinery-server"

@pytest.mark.parametrize("python", [sys.executable, ""])
def test_the_start_script(python):
    script = PLUGIN / "bin" / ("refinery-server.cmd" if os.name == "nt" else "refinery-server")
    result = subprocess.run(
        [str(script), "the data"], input='{"jsonrpc": "2.0", "id": 1, "method": "ping"}\n', capture_output=True,
        encoding="utf-8", env={**os.environ, "REFINERY_PYTHON": python}, timeout=60
    )

    assert json.loads(result.stdout) == {"jsonrpc": "2.0", "id": 1, "result": {}}
