import paths  # noqa: F401  (makes the engine importable; must come first)
import asyncio
import json
import os
import sys

from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Real integration check of the review flow (v2.0):
#   improve_project -> review_required -> apply_approved_changes
# The sample project has an untested module (shop/receipt.py), so
# improve_project generates tests for it and asks for a review.
# This script plays the user and approves the change set as returned.
# The sample project files are modified. Restore them afterwards with:
#     git checkout -- examples/shop-project
# Run manually: python integration_project_review.py

def read_result(result):
    assert not result.is_error, result.content

    if result.structured_content is not None:
        return result.structured_content

    return json.loads(result.content[0].text)

async def test_project_review():

    engine_root = paths.ENGINE_ROOT

    project_root = paths.SAMPLE_PROJECT

    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(engine_root / "mcp_server.py")],
        cwd=str(engine_root),
        env=os.environ.copy()
    )

    async with stdio_client(server_params) as (read, write):

        async with ClientSession(read, write) as session:

            await session.initialize()

            improvement = read_result(
                await session.call_tool(
                    "improve_project",
                    arguments={
                        "project_root": str(project_root),
                        "project_key": paths.SAMPLE_PROJECT_KEY
                    }
                )
            )

            print("Improve status:", improvement["status"])

            for file in improvement.get("files", []):
                print(
                    f"  {file['path']:20} {file['initial_score']:3} -> {file['final_score']:3} "
                    f"origin={file.get('test_origin')} skipped={file['skipped_reason']}"
                )

            assert improvement["status"] == "review_required", improvement

            print("\nProposed files:", [change["path"] for change in improvement["changes"]])
            print("Generated tests:", [test["path"] for test in improvement["generated_tests"]])

            for test in improvement["generated_tests"]:
                print(f"\n--- {test['path']} ---\n{test['code']}")

            # The user approves everything as proposed.
            approval = read_result(
                await session.call_tool(
                    "apply_approved_changes",
                    arguments={
                        "changes": improvement["changes"],
                        "generated_tests": improvement["generated_tests"],
                        "project_key": improvement["project_key"],
                        "project_root": improvement["project_root"],
                        "review_id": improvement["review_id"]
                    }
                )
            )

            print("\nApproval status:", approval["status"])
            print(
                "Project score:",
                approval.get("initial_project_score"),
                "->",
                approval.get("final_project_score"),
                "| Passed:", approval.get("passed"),
                "| Changed:", approval.get("changed_files"),
                "| Failed:", approval.get("failed_files")
            )
            print("Backup:", approval.get("backup_path"))
            print("Report:", approval.get("report_path"))

            assert approval["status"] == "completed", approval
            assert not (project_root / "tests_generated").exists()

            print("\nProject review integration test finished.")

if __name__ == "__main__":
    asyncio.run(test_project_review())
