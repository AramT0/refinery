import paths  # noqa: F401  (makes the engine importable; must come first)
import asyncio
import json
import os
import sys

from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Real integration check: starts the MCP server and improves the sample
# multi-file project with the real LLM, Docker sandbox and SonarQube.
# The sample project files are modified. Restore them afterwards with:
#     git checkout -- examples/shop-project
# Run manually: python integration_project_improvement.py

async def test_project_improvement():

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

            result = await session.call_tool(
                "improve_project",
                arguments={
                    "project_root": str(project_root),
                    "project_key": paths.SAMPLE_PROJECT_KEY
                }
            )

            assert not result.is_error, result.content

            improvement = result.structured_content

            if improvement is None:
                improvement = json.loads(result.content[0].text)

            print("Status:", improvement["status"])
            print(
                "Project score:",
                improvement["initial_project_score"],
                "->",
                improvement["final_project_score"],
                "| Passed:", improvement["passed"],
                "| Attempts:", f"{improvement['attempts']}/{improvement['max_attempts']}",
                "| Rollbacks:", improvement["rollbacks"]
            )

            for file in improvement["files"]:
                print(
                    f"  {file['path']:20} {file['initial_score']:3} -> {file['final_score']:3} "
                    f"changed={file['changed']} skipped={file['skipped_reason']}"
                )

            print("Rejected candidates:", improvement["rejected_candidates"])
            print("Backups:", improvement["backup_paths"])
            print("Report:", improvement["report_path"])

            # review_required: shop/receipt.py has no tests, so a fix of it waits for approval.
            assert improvement["status"] in {
                "completed", "review_required", "max_attempts_reached", "no_eligible_files"
            }

            print("\nProject improvement integration test finished.")

if __name__ == "__main__":
    asyncio.run(test_project_improvement())
