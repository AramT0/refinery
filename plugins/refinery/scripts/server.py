"""
The plugin's MCP server: three tools, which run check.py.

Claude Code gives the SonarQube token of the plugin's settings only to
this program, so neither Claude nor a file ever holds it. It speaks the
Model Context Protocol (JSON lines) itself, without any package.
"""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

# Claude Code stops a call that is silent for too long.
PROGRESS_SECONDS = 10

INPUT = {
    "type": "object",
    "properties": {
        "project": {"type": "string", "description": "Absolute path of the project folder."},
        "into": {
            "type": "string",
            "description": (
                "The branch to merge into, when it is not the main branch. With its remote in front, such as "
                "origin/main, when the project has several."
            )
        }
    },
    "required": ["project"]
}

TOOLS = [
    {
        "name": "check",
        "description": (
            "Check whether the current Git branch of a project is ready to merge: merges it with the newest main in a "
            "temporary copy, installs, builds, tests and starts it, and lets SonarQube judge the new code. The first "
            "line of the answer is READY, NOT READY, COULD NOT CHECK or NEEDS APPROVAL. Can take many minutes. "
            "Changes no file of the project."
        ),
        "inputSchema": INPUT
    },
    {
        "name": "scan",
        "description": (
            "Let SonarQube judge the new code of the current Git branch, like the check tool but without tests, "
            "coverage and start. The first line of the answer is PASSED, NOT PASSED, COULD NOT CHECK or NEEDS "
            "APPROVAL. PASSED does not mean ready to merge. Changes no file of the project."
        ),
        "inputSchema": INPUT
    },
    {
        "name": "approve",
        "description": (
            "Ask the user to approve the commands of a NEEDS APPROVAL answer. Claude Code shows them the settings and "
            "lets them decide. Runs nothing; call check or scan again afterwards."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": INPUT["properties"]["project"],
                "settings": {"type": "object", "description": "The settings of the answer, exactly as they are there."}
            },
            "required": ["project", "settings"]
        },
        # Claude Code asks the user every time, whatever they allowed before.
        "_meta": {"anthropic/requiresUserInteraction": True}
    }
]

# More options of check.py per tool.
OPTIONS = {"check": [], "scan": ["--scan"], "approve": []}

class Server:
    def __init__(self, data_folder, output):
        self.data_folder = data_folder
        self.output = output
        self.lock = threading.Lock()
        self.running = {}

    def send(self, **message):
        with self.lock:
            self.output.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            self.output.flush()

    def handle(self, message):
        method, request_id = message.get("method"), message.get("id")
        parameters = message.get("params") or {}

        if method == "initialize":
            self.send(id=request_id, result={
                "protocolVersion": parameters.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "refinery-check", "version": "1"}
            })
        elif method == "tools/list":
            self.send(id=request_id, result={"tools": TOOLS})
        elif method == "tools/call" and parameters.get("name") in OPTIONS:
            # In a thread: the server has to answer and to cancel meanwhile.
            threading.Thread(target=self.call, args=(request_id, parameters), daemon=True).start()
        elif method == "notifications/cancelled":
            self.cancel(parameters.get("requestId"))
        elif method == "ping":
            self.send(id=request_id, result={})
        elif request_id is not None:
            self.send(id=request_id, error={"code": -32601, "message": f"Unknown request: {method}"})

    def call(self, request_id, parameters):
        arguments = parameters.get("arguments") or {}
        project = arguments.get("project")

        if not isinstance(project, str) or not Path(project).is_absolute():
            self.answer(request_id, "project must be the absolute path of a folder.", True)
            return

        # Only the tool that asks the user can approve. In one piece, so that no value can become an option.
        if parameters["name"] == "approve":
            options = [f"--approve={json.dumps(arguments.get('settings'))}"]
        else:
            options = [f"--into={arguments['into']}"] if arguments.get("into") else []

        command = [
            sys.executable, "-B", "-X", "utf8", str(Path(__file__).with_name("check.py")), project,
            f"--data={self.data_folder}", *OPTIONS[parameters["name"]], *options
        ]
        # A program of its own, which a cancelled call can stop. Its input is
        # closed: the server's own is the protocol.
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace"
        )
        self.running[request_id] = process
        text = self.wait(process, (parameters.get("_meta") or {}).get("progressToken"))

        # A cancelled call gets no answer.
        if self.running.pop(request_id, None):
            self.answer(request_id, text, False)

    def wait(self, process, progress_token):
        seconds = 0

        while True:
            try:
                return process.communicate(timeout=PROGRESS_SECONDS)[0]
            except subprocess.TimeoutExpired:
                seconds += PROGRESS_SECONDS

                if progress_token is not None:
                    self.send(method="notifications/progress", params={
                        "progressToken": progress_token, "progress": seconds,
                        "message": f"Checking the branch ({seconds} s)"
                    })

    def answer(self, request_id, text, is_error):
        self.send(id=request_id, result={"content": [{"type": "text", "text": text}], "isError": is_error})

    def cancel(self, request_id):
        process = self.running.pop(request_id, None)

        if process and os.name == "nt":
            # With the programs it started, such as docker.
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)], stdin=subprocess.DEVNULL, capture_output=True
            )
        elif process:
            # check.py then stops them and cleans up.
            process.terminate()

    def stop(self):
        for request_id in list(self.running):
            self.cancel(request_id)

def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    server = Server(sys.argv[1], sys.stdout)

    try:
        for line in sys.stdin:
            if line.strip():
                server.handle(json.loads(line))
    finally:
        server.stop()

if __name__ == "__main__":
    main()
