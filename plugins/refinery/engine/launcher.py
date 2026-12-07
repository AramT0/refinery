"""
Starts the plugin's MCP server (standard library only).

Claude Code starts a plugin's MCP server at the beginning of a session
and gives it 30 seconds to answer. On the first start the server's
Python environment does not exist yet, and creating it takes about as
long. A server that fails is not retried for 15 minutes.

So this launcher:
- environment ready: runs the server directly (every later start)
- otherwise: answers Claude Code itself at once, offering only a
  check_setup tool that tells what is happening, prepares the
  environment in the background, starts the real server, and then
  passes every message through. A tools/list_changed notification makes
  Claude Code load the real tools.

If the environment cannot be prepared, the launcher stays connected and
its check_setup tool explains why.

Started by bin/refinery-server(.cmd), which finds a Python 3.12+,
with the plugin's data folder as its argument.
Nothing but MCP messages may be written to stdout; logs go to stderr.
"""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bootstrap

SERVER_SCRIPT = Path(__file__).resolve().parent / "mcp_server.py"
SERVER_NAME = "Python Code Analyzer"
HANDSHAKE_ID = "refinery-launcher-initialize"
SERVER_START_TIMEOUT = 120

INSTALLING_TEXT = (
    "The refinery MCP server is preparing its Python environment "
    "(first start only, about half a minute). Its tools appear "
    "automatically when it is ready; there is nothing to do."
)

FAILED_TEXT = (
    "The refinery MCP server could not start: {problem}\n\n"
    "After fixing this, run /mcp and reconnect plugin:refinery:engine, "
    "or start a new session."
)

SETUP_TOOL = {
    "name": "check_setup",
    "description": "Reports the state of the refinery MCP server while it prepares its Python environment.",
    "inputSchema": {"type": "object", "properties": {}}
}

METHOD_NOT_FOUND = -32601

def log(message):
    sys.stderr.write(f"refinery launcher: {message}\n")
    sys.stderr.flush()

class Launcher:
    """
    Speaks MCP for the server until the real server is running, then
    passes messages through in both directions.

    client_in / client_out: binary streams to Claude Code.
    prepare: returns the server's Python path, raises SetupFailed.
    on_server_exit: called with the exit code when the real server stops.
    """

    def __init__(self, client_in, client_out, prepare, server_script=SERVER_SCRIPT, on_server_exit=None):
        self.client_in = client_in
        self.client_out = client_out
        self.prepare = prepare
        self.server_script = server_script
        self.on_server_exit = on_server_exit or (lambda code: os._exit(code))

        # state: installing -> ready, or installing -> failed
        self.state = "installing"
        self.problem = None
        self.server = None

        # Guards state changes and every message the launcher itself
        # writes, so a local answer never comes after the switch.
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()

        self.initialize_params = None
        self.initialize_received = threading.Event()
        self.client_closed = False

    # ----- writing to Claude Code -----

    def write_client(self, data):
        with self.write_lock:
            self.client_out.write(data)
            self.client_out.flush()

    def send_client(self, message):
        self.write_client((json.dumps(message) + "\n").encode("utf-8"))

    def reply(self, request_id, result):
        self.send_client({"jsonrpc": "2.0", "id": request_id, "result": result})

    def reply_error(self, request_id, code, message):
        self.send_client({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})

    # ----- messages from Claude Code -----

    def on_client_line(self, line):
        with self.lock:
            if self.state == "ready":
                try:
                    self.server.stdin.write(line)
                    self.server.stdin.flush()
                except OSError:
                    pass
                return

            self.answer_locally(line)

    def answer_locally(self, line):
        try:
            message = json.loads(line)
        except ValueError:
            return

        if not isinstance(message, dict):
            return

        method = message.get("method")
        request_id = message.get("id")

        if method == "initialize":
            self.initialize_params = message.get("params") or {}
            self.initialize_received.set()

        # Notifications and responses need no answer before the switch.
        if request_id is None or method is None:
            return

        if method == "initialize":
            self.reply(request_id, {
                "protocolVersion": self.initialize_params.get("protocolVersion", "2025-06-18"),
                "capabilities": {
                    "tools": {"listChanged": True},
                    "prompts": {"listChanged": False},
                    "resources": {"listChanged": False, "subscribe": False}
                },
                "serverInfo": {"name": SERVER_NAME, "version": ""}
            })
        elif method == "ping":
            self.reply(request_id, {})
        elif method == "tools/list":
            self.reply(request_id, {"tools": [SETUP_TOOL]})
        elif method == "tools/call":
            self.reply(request_id, {
                "content": [{"type": "text", "text": self.status_text()}],
                "isError": self.state == "failed"
            })
        elif method == "prompts/list":
            self.reply(request_id, {"prompts": []})
        elif method == "resources/list":
            self.reply(request_id, {"resources": []})
        elif method == "resources/templates/list":
            self.reply(request_id, {"resourceTemplates": []})
        else:
            self.reply_error(request_id, METHOD_NOT_FOUND, f"{method} is not available while the server starts.")

    def status_text(self):
        if self.state == "failed":
            return FAILED_TEXT.format(problem=self.problem)

        return INSTALLING_TEXT

    # ----- starting the real server -----

    def fail(self, problem):
        log(f"setup failed: {problem}")

        with self.lock:
            self.state = "failed"
            self.problem = problem

    def start_server(self):
        try:
            python = self.prepare()
        except bootstrap.SetupFailed as error:
            self.fail(str(error))
            return
        except Exception as error:
            self.fail(f"unexpected error while preparing the environment: {error!r}")
            return

        # The server is started with Claude Code's own initialize request.
        self.initialize_received.wait()

        if self.client_closed:
            return

        try:
            server = subprocess.Popen(
                [str(python), str(self.server_script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                bufsize=0
            )
        except OSError as error:
            self.fail(f"the server could not be started with {python}: {error}")
            return

        if not self.handshake(server):
            server.kill()
            self.fail("the server exited or did not answer while starting. Its log is in the MCP server output (/mcp).")
            return

        with self.lock:
            self.server = server
            self.state = "ready"
            self.send_client({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})

        log("server ready")
        self.forward_server_output(server)

    def handshake(self, server):
        """
        Initializes the real server with the client's parameters and
        reads its answer. Claude Code already got the launcher's answer.
        """

        timer = threading.Timer(SERVER_START_TIMEOUT, server.kill)
        timer.start()

        try:
            request = {
                "jsonrpc": "2.0",
                "id": HANDSHAKE_ID,
                "method": "initialize",
                "params": self.initialize_params
            }
            server.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            server.stdin.flush()

            while True:
                line = server.stdout.readline()

                if not line:
                    return False

                try:
                    message = json.loads(line)
                except ValueError:
                    continue

                if isinstance(message, dict) and message.get("id") == HANDSHAKE_ID:
                    break

            if "error" in message:
                log(f"server refused initialize: {message['error']}")
                return False

            initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
            server.stdin.write((json.dumps(initialized) + "\n").encode("utf-8"))
            server.stdin.flush()
            return True
        except OSError:
            return False
        finally:
            timer.cancel()

    def forward_server_output(self, server):
        for line in iter(server.stdout.readline, b""):
            self.write_client(line)

        code = server.wait()

        if not self.client_closed:
            log(f"server exited with code {code}")
            self.on_server_exit(code)

    # ----- main loop -----

    def run(self):
        threading.Thread(target=self.start_server, daemon=True).start()

        for line in iter(self.client_in.readline, b""):
            self.on_client_line(line)

        # Claude Code closed the connection.
        with self.lock:
            self.client_closed = True
            server = self.server

        self.initialize_received.set()

        if server is not None:
            try:
                server.stdin.close()
                server.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                server.kill()

        return 0

def run_directly(python):
    command = [str(python), str(SERVER_SCRIPT)]

    if os.name != "nt":
        os.execv(command[0], command)

    # Windows has no real exec: the server runs as a child with this
    # process's stdin and stdout.
    return subprocess.call(command)

def main():
    try:
        data_dir = bootstrap.get_data_dir(sys.argv[1] if len(sys.argv) > 1 else None)
    except bootstrap.SetupFailed as error:
        data_dir = None
        problem = str(error)

    if data_dir is not None:
        # The engine keeps its own data next to the venv.
        os.environ["CLAUDE_PLUGIN_DATA"] = str(data_dir)

    if data_dir is not None and bootstrap.is_ready(data_dir / "venv"):
        return run_directly(bootstrap.server_python(data_dir / "venv"))

    def prepare():
        if data_dir is None:
            raise bootstrap.SetupFailed(problem)

        log("preparing the Python environment")
        return bootstrap.prepare(data_dir)

    launcher = Launcher(sys.stdin.buffer, sys.stdout.buffer, prepare)
    return launcher.run()

if __name__ == "__main__":
    sys.exit(main())
