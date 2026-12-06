import paths  # noqa: F401  (makes the engine importable; must come first)
import asyncio
import json
import os
import sys

from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Real integration check: starts the MCP server, analyzes the sample
# multi-file project with SonarQube and prints a summary.
# Run manually: python integration_project_analysis.py

async def test_project_analysis():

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

            tools = await session.list_tools()
            tool_names = [tool.name for tool in tools.tools]

            assert "analyze_project" in tool_names, tool_names

            result = await session.call_tool(
                "analyze_project",
                arguments={
                    "project_root": str(project_root),
                    "project_key": paths.SAMPLE_PROJECT_KEY
                }
            )

            assert not result.is_error, result.content

            report = result.structured_content

            if report is None:
                report = json.loads(result.content[0].text)

            print("Project score:", report["project_score"])
            print("Passed:", report["passed"])
            print("Failed files:", report["failed_files"])

            for path, file_report in report["files"].items():
                rules = [issue["rule"] for issue in file_report["issues"]]

                print(
                    f"  {path:22} score={file_report['score']:3} "
                    f"imports={file_report['imports']} "
                    f"imported_by={file_report['imported_by']} "
                    f"tests={file_report['tests']} rules={rules}"
                )

            print("Dependency graph:", report["dependency_graph"])
            print("Report:", report["report_path"])

            assert report["file_count"] == 6

            # The empty shop/__init__.py is not listed as untested.
            assert report["dependency_graph"]["untested_files"] == ["shop/receipt.py"]

            print("\nProject analysis integration test passed.")

if __name__ == "__main__":
    asyncio.run(test_project_analysis())
