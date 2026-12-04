from unittest.mock import patch, MagicMock
from llm import strip_code_fences, call_llm, create_fix_prompt

def test_strip_python_code_fence():
    response = "```python\ndef add(a, b):\n    return a + b\n```\n"

    assert strip_code_fences(response) == "def add(a, b):\n    return a + b\n"

def test_plain_code_unchanged():
    response = "def add(a, b):\n    return a + b\n"

    assert strip_code_fences(response) == response

def test_prompt_sent_through_stdin():
    llm_result = MagicMock(stdout="def add(a, b):\n    return a + b\n")

    with patch("llm.subprocess.run", return_value=llm_result) as mock_run:
        call_llm("Fix this code", 120)

    command = mock_run.call_args.args[0]
    options = mock_run.call_args.kwargs

    assert "Fix this code" not in command
    assert options["input"] == "Fix this code"
    assert "--strict-mcp-config" in command

def test_fix_prompt_keeps_source_indentation():
    source_code = "def add(a, b):\n    return a + b\n"

    prompt = create_fix_prompt(source_code, {"issues": []})

    assert "<source_code>\ndef add(a, b):\n    return a + b\n" in prompt
