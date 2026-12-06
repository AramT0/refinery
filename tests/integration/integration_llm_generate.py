import paths  # noqa: F401  (makes the engine importable; must come first)
import logging
from llm import generate_tests, create_fix_prompt, call_llm
import ast
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from sandbox import run_sandbox_tests

logging.basicConfig(level=logging.INFO)

source_code = """
def add(a, b):
    unused = 10
    return a + b
"""

test_code = generate_tests(
    source_code=source_code,
    source_file_path="calculator.py",
    llm_timeout=120
)

print("Generated test code:")
print(test_code)

try:
    ast.parse(test_code)
    print("Generated test code syntax is valid.")

except SyntaxError as error:
    print(f"Syntax validation failed: {error}")
    raise

with open("config.json", "r", encoding="utf-8") as file:
    config = json.load(file)

with TemporaryDirectory() as temp_dir:
    test_file_path = Path(temp_dir) / "test_calculator.py"

    test_file_path.write_text(test_code, encoding="utf-8")

    baseline_passed = run_sandbox_tests(
        source_code=source_code,
        source_file_path="calculator.py",
        test_file_path=str(test_file_path),
        test_timeout=config["test_timeout"],
        sandbox_config=config["sandbox"]
    )

    assert baseline_passed is True

    report = {
        "issues": [
            {
                "rule": "python:S1481",
                "message": "Remove the unused local variable 'unused'.",
                "line": 3
            }
        ]
    }

    prompt = create_fix_prompt(source_code, report)

    corrected_code = call_llm(prompt, llm_timeout=120)

    ast.parse(corrected_code)

    print("Corrected source code:")
    print(corrected_code)

    regression_passed = run_sandbox_tests(
        source_code=corrected_code,
        source_file_path="calculator.py",
        test_file_path=str(test_file_path),
        test_timeout=config["test_timeout"],
        sandbox_config=config["sandbox"]
    )

print("Baseline test result:", baseline_passed)
print("Regression test result:", regression_passed)

assert baseline_passed is True
assert regression_passed is True

print("End-to-end LLM integration test passed.")