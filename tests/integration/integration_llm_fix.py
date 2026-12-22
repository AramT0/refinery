import paths  # noqa: F401  (makes the engine importable; must come first)
import logging
from services.claude import call_llm
from services.prompts import create_project_fix_prompt, get_editor_prompt

logging.basicConfig(level=logging.INFO)

source_code = """
def add(a, b):
    unused = 10
    return a + b
"""

issues = [
    {
        "rule": "python:S1481",
        "message": "Remove the unused local variable 'unused'.",
        "line": 3
    }
]

prompt = create_project_fix_prompt("calculator.py", source_code, issues, "No project context.")

corrected_code = call_llm(prompt, 120, None, get_editor_prompt("Python"))

print("Original source code:")
print(source_code)

print("Corrected source code:")
print(corrected_code)