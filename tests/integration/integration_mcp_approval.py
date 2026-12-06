import paths  # noqa: F401  (makes the engine importable; must come first)
import asyncio
import sys
import json
import os

from pathlib import Path
from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from config import get_config, get_sonar_properties
from logger_config import setup_logging
from analysis import run_analysis

from review_token import create_file_review_id
from file_manager import (
    read_source_code,
    calculate_code_hash,
    create_backup_file,
    restore_backup
)


async def test_real_approval():

    project_root = Path(__file__).resolve().parent

    load_dotenv(
        paths.REPO_ROOT / ".env",
        override=True
    )

    if not os.getenv("SONAR_TOKEN"):
        raise RuntimeError("SONAR_TOKEN is not configured.")

    config = get_config()
    properties = get_sonar_properties()

    setup_logging(config)

    project_key = "mcp-real-approval-test"

    source_file_path = str(project_root / "example.py")
    test_file_path = str(project_root / "test_example.py")

    original_code = read_source_code(source_file_path)
    original_hash = calculate_code_hash(original_code)

    # The checkout may use LF or CRLF line endings (git autocrlf).
    line_ending = "\r\n" if "\r\n" in original_code else "\n"

    proposed_code = original_code.replace(
        "    unused_var = 90" + line_ending,
        ""
    )

    assert proposed_code != original_code

    generated_tests = read_source_code(test_file_path)

    initial_report = run_analysis(
        source_file_path,
        project_key,
        str(project_root),
        properties,
        config
    )

    assert initial_report["score"] == 98

    backup_path = create_backup_file(
        source_file_path,
        str(project_root),
        initial_report["score"]
    )

    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(project_root / "mcp_server.py")],
        cwd=str(project_root),
        env=os.environ.copy()
    )

    try:
        async with stdio_client(server_params) as (read, write):

            async with ClientSession(read, write) as session:

                await session.initialize()

                arguments = {
                    "proposed_code": proposed_code,
                    "generated_tests": generated_tests,
                    "original_code_hash": original_hash,
                    "source_file_path": source_file_path,
                    "project_key": project_key,
                    "project_root": str(project_root)
                }

                # This script builds the proposal itself, so it signs it
                # the way improve_code would (same data folder and key).
                review_id = create_file_review_id(
                    proposed_code,
                    generated_tests,
                    original_hash,
                    source_file_path,
                    project_key,
                    str(project_root)
                )

                # A payload that differs from the reviewed one is refused.
                tampered = await session.call_tool(
                    "apply_approved_code",
                    arguments={**arguments, "proposed_code": proposed_code + "\n# extra\n", "review_id": review_id}
                )

                assert '"review_mismatch"' in tampered.content[0].text, tampered.content
                assert read_source_code(source_file_path) == original_code
                print("Tampered payload refused: review_mismatch")

                result = await session.call_tool(
                    "apply_approved_code",
                    arguments={**arguments, "review_id": review_id}
                )

                assert not result.is_error, result.content

                if result.structured_content is not None:
                    report = result.structured_content
                else:
                    report = json.loads(result.content[0].text)

                assert report["status"] == "completed"
                assert report["applied"] is True
                assert report["initial_score"] == 98
                assert report["final_score"] == 100
                assert report["passed"] is True

                assert read_source_code(
                    source_file_path
                ) == proposed_code

                print("\nMCP approval tool executed successfully.")
                print("Initial score:", report["initial_score"])
                print("Final score:", report["final_score"])

    finally:
        restore_backup(backup_path, source_file_path)

        assert read_source_code(
            source_file_path
        ) == original_code

        restored_report = run_analysis(
            source_file_path,
            project_key,
            str(project_root),
            properties,
            config
        )

        print("Restored score:", restored_report["score"])

    assert restored_report["score"] == 98

    print("\nReal MCP approval integration test passed.")

if __name__ == "__main__":
    asyncio.run(test_real_approval())