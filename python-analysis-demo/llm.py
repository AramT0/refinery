import json
import subprocess
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

def create_fix_prompt(source_code, report):
    issues = report["issues"]
    issues_json = json.dumps(issues, indent=4)
    prompt = f"""
            Project source code:
             {source_code}

            Code quality report: 
             {issues_json}

            Fix the source code's issues without changing its functionality.
            Do not apply any unnecessary changes to the source code.
            Return only the corrected source code.
            Do not include explanations or Markdown code fences."""
    return prompt

def create_test_prompt(source_code, source_file_path):
    module_name = Path(source_file_path).stem

    prompt = f"""
    Original Python source code:
    {source_code}

    Generate functional tests using pytest.

    Import the functions under test from the {module_name} module.
    Preserve the observable behavior of the original source code.
    Include normal cases and relevant edge cases.
    Use meaningful assertions.
    Do not modify the original source code.
    Do not use external services or network access.
    Return only the Python test code.
    Do not include explanations or Markdown code fences.
    """

    return prompt

def call_llm(prompt, llm_timeout): 
    logger.info("Sending request to LLM.")   
    try:
        result = subprocess.run(
            ["claude", "-p", prompt],
            capture_output=True,
            text=True,
            check=True,
            timeout=llm_timeout
            )
    except subprocess.CalledProcessError as error:
        logger.error(
            "LLM request failed. Return code: %s",
            error.returncode
        )
        raise
    except subprocess.TimeoutExpired:
        logger.error(
            "LLM request timed out after %s seconds.",
            llm_timeout
        )
        raise
    logger.info("LLM response received successfully.")
    return result.stdout

def generate_tests(source_code, source_file_path, llm_timeout):
    logger.info("Generating functional tests.")

    prompt = create_test_prompt(
        source_code,
        source_file_path
    )

    test_code = call_llm(prompt, llm_timeout)

    return test_code