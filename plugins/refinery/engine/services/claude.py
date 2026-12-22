import os
import re
import shutil
import subprocess
import tempfile
import logging
from pathlib import Path
from core.config import SetupError
from core.services import Assistant, AssistantError
from services.prompts import DATA_RULE

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = f"You are used by an automated pipeline. {DATA_RULE}Return only what the request asks for."

# The inner Claude CLI call is isolated from the user's environment:
# no built-in tools, no MCP servers, no skills or slash commands,
# no hooks and no output style (the user's own would add their text to every
# request and ask for explanations), no saved session and a minimal system
# prompt.
CLAUDE_ARGUMENTS = [
    "-p",
    "--tools", "",
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-session-persistence",
    "--settings", '{"disableAllHooks":true,"outputStyle":"default"}'
]

# The opening line of a Markdown code fence: ``` and an optional language.
OPENING_FENCE = re.compile(r"```[A-Za-z0-9_-]*")

def strip_code_fences(response):
    """
    Returns the code inside a response that is one Markdown code fence,
    without blank lines around it. Other responses are returned unchanged.
    The response is parsed line by line, so its length does not matter.
    """

    lines = response.strip().split("\n")

    if len(lines) < 3:
        return response

    if not OPENING_FENCE.fullmatch(lines[0].rstrip()) or lines[-1].strip() != "```":
        return response

    body = lines[1:-1]

    while body and not body[0].strip():
        body.pop(0)

    while body and not body[-1].strip():
        body.pop()

    logger.debug("Markdown code fences removed from LLM response.")
    return "\n".join(body) + "\n"

# Phrases in the CLI output that mean the user is not signed in.
SIGN_IN_HINTS = ("/login", "not logged in", "invalid api key", "authentication", "please log in")

def find_claude():
    """
    Returns the path of the Claude Code CLI. shutil.which also finds the
    claude.cmd wrapper of an npm install on Windows, which a plain
    "claude" in subprocess would not.
    """

    configured = os.getenv("CLAUDE_PATH")

    if configured:
        if not Path(configured).is_file():
            raise SetupError(f"CLAUDE_PATH does not point to a file: {configured}")

        return configured

    path = shutil.which("claude")

    if path is None:
        raise SetupError(
            "The Claude Code CLI ('claude') was not found on PATH. Install Claude Code "
            "and sign in, or set CLAUDE_PATH to the claude executable."
        )

    return path

def get_claude_command(model=None, system_prompt=SYSTEM_PROMPT):
    # No model: Claude Code's own default model is used.
    command = [find_claude(), *CLAUDE_ARGUMENTS, "--system-prompt", system_prompt]

    if model:
        command += ["--model", model]

    return command

def run_claude(command, input, timeout, cwd):
    """
    Like subprocess.run with check=True, but the time limit also ends the
    programs the command started. On Windows an npm install starts Claude
    through claude.cmd: subprocess.run would end only that wrapper and
    then wait for Claude itself, without any limit.
    """

    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=cwd
    )

    try:
        stdout, stderr = process.communicate(input, timeout=timeout)
    except BaseException:
        end_process_tree(process)
        raise

    if process.returncode != 0:
        raise subprocess.CalledProcessError(process.returncode, command, stdout, stderr)

    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)

def end_process_tree(process):
    if os.name == "nt":
        try:
            # Before the wrapper is gone: its children are found through it.
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as error:
            logger.warning("Claude's processes could not be ended: %s", error)

    process.kill()

    try:
        # Collects the ended process and closes its pipes.
        process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        logger.warning("Claude did not end after its time limit (process %s).", process.pid)

def call_llm(prompt, llm_timeout, model=None, system_prompt=SYSTEM_PROMPT):
    logger.info("Sending request to LLM. Model: %s", model or "Claude Code default")

    command = get_claude_command(model, system_prompt)

    # The prompt is sent through stdin because the Windows command line
    # is limited to about 32,000 characters.
    # An empty working directory keeps project CLAUDE.md files out of
    # the inner session.
    with tempfile.TemporaryDirectory() as empty_dir:
        try:
            result = run_claude(command, input=prompt, timeout=llm_timeout, cwd=empty_dir)
        except subprocess.CalledProcessError as error:
            logger.error(
                "LLM request failed. Return code: %s",
                error.returncode
            )
            logger.debug("LLM stderr:\n%s", error.stderr)

            output = f"{error.stdout or ''}\n{error.stderr or ''}".lower()

            if any(hint in output for hint in SIGN_IN_HINTS):
                raise SetupError(
                    "Claude Code is not signed in. Run 'claude' in a terminal and sign in, "
                    "then try again."
                ) from error

            raise
        except subprocess.TimeoutExpired:
            logger.error(
                "LLM request timed out after %s seconds.",
                llm_timeout
            )
            raise

    logger.info("LLM response received successfully.")
    return strip_code_fences(result.stdout)

class Claude(Assistant):
    """The Claude Code CLI. No model: Claude Code's own default model is used."""

    def __init__(self, timeout, model=None):
        self.timeout = timeout
        self.model = model

    def check_available(self):
        find_claude()

    def ask(self, prompt, system_prompt):
        try:
            return call_llm(prompt, self.timeout, self.model, system_prompt)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise AssistantError(str(error)) from error
