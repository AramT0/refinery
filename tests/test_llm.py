import json
import os
import subprocess
import sys
import time
from unittest.mock import patch, MagicMock
from services.claude import strip_code_fences, call_llm
from services.prompts import create_project_fix_prompt

def test_strip_python_code_fence():
    response = "```python\ndef add(a, b):\n    return a + b\n```\n"

    assert strip_code_fences(response) == "def add(a, b):\n    return a + b\n"

def test_plain_code_unchanged():
    response = "def add(a, b):\n    return a + b\n"

    assert strip_code_fences(response) == response

def test_prompt_sent_through_stdin():
    llm_result = MagicMock(stdout="def add(a, b):\n    return a + b\n")

    with patch("services.claude.run_claude", return_value=llm_result) as mock_run:
        call_llm("Fix this code", 120)

    command = mock_run.call_args.args[0]
    options = mock_run.call_args.kwargs

    assert "Fix this code" not in command
    assert options["input"] == "Fix this code"
    assert "--strict-mcp-config" in command

def test_fix_prompt_keeps_source_indentation():
    source_code = "def add(a, b):\n    return a + b\n"

    prompt = create_project_fix_prompt("calc.py", source_code, [], "none")

    assert "<source_code>\ndef add(a, b):\n    return a + b\n" in prompt

import subprocess
import pytest
from services import claude, prompts
from services.claude import Claude
from core.services import AssistantError
from core.config import SetupError

def test_find_claude_uses_which(monkeypatch):
    monkeypatch.undo()
    monkeypatch.delenv("CLAUDE_PATH", raising=False)
    monkeypatch.setattr("services.claude.shutil.which", lambda name: r"C:\npm\claude.cmd")

    assert claude.find_claude() == r"C:\npm\claude.cmd"

def test_find_claude_missing(monkeypatch):
    monkeypatch.undo()
    monkeypatch.delenv("CLAUDE_PATH", raising=False)
    monkeypatch.setattr("services.claude.shutil.which", lambda name: None)

    with pytest.raises(SetupError, match="not found on PATH"):
        claude.find_claude()

def test_claude_path_setting(monkeypatch, tmp_path):
    monkeypatch.undo()
    executable = tmp_path / "claude.exe"
    executable.write_text("", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PATH", str(executable))

    assert claude.find_claude() == str(executable)

    monkeypatch.setenv("CLAUDE_PATH", str(tmp_path / "missing.exe"))

    with pytest.raises(SetupError, match="CLAUDE_PATH"):
        claude.find_claude()

def test_not_signed_in_explained():
    error = subprocess.CalledProcessError(1, ["claude"], output="Invalid API key · Please run /login", stderr="")

    with (
        patch("services.claude.run_claude", side_effect=error),
        pytest.raises(SetupError, match="not signed in")
    ):
        call_llm("prompt", 10)

def test_other_llm_errors_unchanged():
    error = subprocess.CalledProcessError(1, ["claude"], output="overloaded", stderr="")

    with (
        patch("services.claude.run_claude", side_effect=error),
        pytest.raises(subprocess.CalledProcessError)
    ):
        call_llm("prompt", 10)

import pytest

@pytest.mark.parametrize("response, expected", [
    ("```\nx = 1\n```", "x = 1\n"),
    ("  ```py  \n\n   \n    x = 1\n\n  ```  \n", "    x = 1\n"),
    ("```python\r\nx = 1\r\n```\r\n", "x = 1\r\n"),
    ("```\n\n```", "\n"),
    ("```\n```", "```\n```"),
    ("``` python\nx = 1\n```", "``` python\nx = 1\n```"),
    ("```python\nx = 1\n```\ntrailing text", "```python\nx = 1\n```\ntrailing text"),
    ("text\n```python\nx = 1\n```", "text\n```python\nx = 1\n```"),
])
def test_code_fence_edge_cases(response, expected):
    assert strip_code_fences(response) == expected

def test_long_response_without_closing_fence():
    response = "```python\n" + "\n" * 100_000 + "x"

    assert strip_code_fences(response) == response

def test_model_passed_to_claude():
    with patch("services.claude.run_claude", return_value=MagicMock(stdout="x = 1\n")) as mock_run:
        call_llm("prompt", 10, "haiku")

    command = mock_run.call_args.args[0]
    assert command[command.index("--model") + 1] == "haiku"

def test_no_model_uses_claude_default():
    with patch("services.claude.run_claude", return_value=MagicMock(stdout="x = 1\n")) as mock_run:
        call_llm("prompt", 10)

    assert "--model" not in mock_run.call_args.args[0]

def test_fix_prompt_tells_why_the_previous_answer_was_rejected():
    prompt = create_project_fix_prompt("calc.py", "x = 1\n", [], "none", "The answer was not valid Python.")

    assert "<previous_attempt>\nThe answer was not valid Python.\n</previous_attempt>" in prompt
    assert "previous_attempt" not in create_project_fix_prompt("calc.py", "x = 1\n", [], "none")

def test_fix_prompt_prefers_unfixed_issue_over_behavior_change():
    prompt = create_project_fix_prompt("calc.py", "x = 1\n", [], "none")

    assert "every possible input" in prompt
    assert "leave that issue unfixed" in prompt

@pytest.mark.parametrize("path", ["calc.py", "calc.ts"])
def test_fix_prompt_keeps_likely_bugs_visible(path):
    prompt = create_project_fix_prompt(path, "x = 1\n", [], "none")

    assert "likely bug" in prompt
    assert "that hides the bug" in prompt

def test_fix_prompt_asks_for_edits():
    prompt = create_project_fix_prompt("calc.py", "x = 1\n", [], "none")

    assert "<search>" in prompt and "<replace>" in prompt
    assert "answer only NO_CHANGES" in prompt
    assert "complete corrected source code" not in prompt

def test_system_prompt_chosen_per_call():
    with patch("services.claude.run_claude", return_value=MagicMock(stdout="x = 1\n")) as mock_run:
        call_llm("prompt", 10)
        call_llm("prompt", 10, None, prompts.get_editor_prompt("Python"))

    first, second = (call.args[0] for call in mock_run.call_args_list)

    assert first[first.index("--system-prompt") + 1] == claude.SYSTEM_PROMPT
    assert second[second.index("--system-prompt") + 1] == prompts.get_editor_prompt("Python")

@pytest.mark.parametrize("error", [
    subprocess.TimeoutExpired(cmd="claude", timeout=120),
    subprocess.CalledProcessError(1, "claude", stderr="overloaded")
])
def test_one_failed_request_is_an_assistant_error(error):
    with patch("services.claude.run_claude", side_effect=error), pytest.raises(AssistantError):
        Claude(120).ask("prompt", "system prompt")

def test_missing_sign_in_stays_a_setup_error():
    error = subprocess.CalledProcessError(1, "claude", stderr="Please run /login")

    with patch("services.claude.run_claude", side_effect=error), pytest.raises(SetupError):
        Claude(120).ask("prompt", "system prompt")

def test_claude_uses_its_own_settings():
    with patch("services.claude.run_claude", return_value=MagicMock(stdout="fixed\n")) as mock_run:
        assert Claude(7, "opus").ask("prompt", "system prompt") == "fixed\n"

    assert mock_run.call_args.kwargs["timeout"] == 7
    assert mock_run.call_args.kwargs["input"] == "prompt"
    assert mock_run.call_args.args[0][-4:] == ["--system-prompt", "system prompt", "--model", "opus"]

@pytest.mark.skipif(os.name != "nt", reason="only Windows starts Claude through a .cmd wrapper")
def test_time_limit_also_ends_what_a_cmd_wrapper_started(tmp_path):
    # npm installs Claude as claude.cmd, which starts the real program.
    marker = tmp_path / "finished"
    (tmp_path / "slow.py").write_text(
        f"import time, pathlib\ntime.sleep(6)\npathlib.Path({str(marker)!r}).touch()\n", encoding="utf-8"
    )
    wrapper = tmp_path / "claude.cmd"
    wrapper.write_text(f'@echo off\n"{sys.executable}" "{tmp_path / "slow.py"}"\n', encoding="utf-8")
    started = time.monotonic()

    with patch("services.claude.find_claude", return_value=str(wrapper)), pytest.raises(subprocess.TimeoutExpired):
        call_llm("prompt", 1)

    assert time.monotonic() - started < 5
    time.sleep(max(0, 7 - (time.monotonic() - started)))
    assert not marker.exists()

def test_failed_command_keeps_its_output(tmp_path):
    from services.claude import run_claude

    with pytest.raises(subprocess.CalledProcessError) as raised:
        run_claude([sys.executable, "-c", "import sys; print(input()); sys.exit('bad')"], "çok", 30, tmp_path)

    assert raised.value.returncode == 1
    assert "bad" in raised.value.stderr

def test_the_users_hooks_and_output_style_stay_out(tmp_path):
    # Hooks of the user's plugins would add their own text to every request.
    # Through a real program, because the setting holds quotes.
    (tmp_path / "show.py").write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")

    if os.name == "nt":
        program = tmp_path / "claude.cmd"
        program.write_text(f'@echo off\n"{sys.executable}" "%~dp0show.py" %*\n', encoding="utf-8")
    else:
        program = tmp_path / "claude"
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/show.py" "$@"\n', encoding="utf-8")
        program.chmod(0o755)

    with patch("services.claude.find_claude", return_value=str(program)):
        arguments = json.loads(call_llm("prompt", 30))

    assert json.loads(arguments[arguments.index("--settings") + 1]) == {"disableAllHooks": True, "outputStyle": "default"}

def test_issues_are_listed_briefly():
    issues = [
        {"rule": "python:S1481", "message": "Remove\n  this variable.", "line": 5, "status": "OPEN",
         "impacts": [{"severity": "LOW"}], "url": "http://x", "effort_minutes": 5},
        {"rule": "python:S104", "message": "Too many lines.", "line": None}
    ]
    prompt = create_project_fix_prompt("calc.py", "x = 1\n", issues, "none")

    assert (
        "<quality_report>\n"
        "- line 5, python:S1481: Remove this variable.\n"
        "- whole file, python:S104: Too many lines.\n"
        "</quality_report>"
    ) in prompt
