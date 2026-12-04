import asyncio
import os
import sys
import json

from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def test_external_analysis():

    engine_root = Path(__file__).resolve().parent

    project_root = engine_root.parent / "external-test-project"

    source_file_path = project_root / "calculator.py"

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
                "analyze_code",
                arguments={
                    "source_file_path": str(source_file_path),
                    "project_key": "external-test-project",
                    "project_root": str(project_root)
                }
            )

            assert not result.is_error, result.content

            report = result.structured_content

            if report is None:
                report = json.loads(result.content[0].text)

            print(json.dumps(report, indent=4))

            assert report["score"] == 98
            # One LOW issue (98) passes the threshold of 96.
            assert report["passed"] is (report["score"] >= report["threshold"])

            print("External project analysis test passed.")

async def test_external_improvement():

    engine_root = Path(__file__).resolve().parent

    project_root = engine_root.parent / "external-test-project"

    source_file_path = project_root / "calculator.py"

    test_file_path = project_root / "test_calculator.py"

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
                "improve_code",
                arguments={
                    "source_file_path": str(source_file_path),
                    "test_file_path": str(test_file_path),
                    "project_key": "external-test-project",
                    "project_root": str(project_root)
                }
            )

            assert not result.is_error, result.content

            improvement_result = result.structured_content

            if improvement_result is None:
                improvement_result = json.loads(
                    result.content[0].text
                )

            print(json.dumps(improvement_result, indent=4))

            # With a threshold of 96, a single LOW issue no longer
            # triggers an improvement.
            assert improvement_result["status"] in {"completed", "already_passed"}

            print("External project improvement test passed.")


if __name__ == "__main__":
    asyncio.run(test_external_improvement())