import paths  # noqa: F401  (makes the engine importable; must come first)
import asyncio
import os
import sys
import json
import tempfile

from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Real integration check of the single-file tools:
# analyze_code and improve_code with the real LLM, Docker sandbox
# and SonarQube. The sample project is created in a temporary
# directory, so nothing in the repository is modified.
# Run manually: python integration_external_project.py

PROJECT_KEY = "single-file-sample"

# One LOW issue (unused variable) and one MEDIUM issue
# (float equality): score 93, below the threshold of 96.
CALCULATOR = (
    "def calculate_total(prices):\n"
    "    total = 0\n"
    "    unused_var = 90\n"
    "\n"
    "    for price in prices:\n"
    "        if price == 0.0:\n"
    "            continue\n"
    "        total += price\n"
    "\n"
    "    return total\n"
)

TEST_CALCULATOR = (
    "from calculator import calculate_total\n"
    "\n"
    "\n"
    "def test_calculate_total():\n"
    "    assert calculate_total([10, 20, 30]) == 60\n"
    "\n"
    "\n"
    "def test_empty_list():\n"
    "    assert calculate_total([]) == 0\n"
    "\n"
    "\n"
    "def test_negative_prices():\n"
    "    assert calculate_total([10, -5, 20]) == 25\n"
)

def create_sample_project(project_root):
    (project_root / "calculator.py").write_text(CALCULATOR, encoding="utf-8")
    (project_root / "test_calculator.py").write_text(TEST_CALCULATOR, encoding="utf-8")

def read_result(result):
    assert not result.is_error, result.content

    if result.structured_content is not None:
        return result.structured_content

    return json.loads(result.content[0].text)

async def test_single_file_tools(project_root):

    engine_root = paths.ENGINE_ROOT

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

            report = read_result(
                await session.call_tool(
                    "analyze_code",
                    arguments={
                        "source_file_path": str(source_file_path),
                        "project_key": PROJECT_KEY,
                        "project_root": str(project_root)
                    }
                )
            )

            print(json.dumps(report, indent=4))

            assert report["passed"] is False, report

            print("Single file analysis test passed.")

            improvement_result = read_result(
                await session.call_tool(
                    "improve_code",
                    arguments={
                        "source_file_path": str(source_file_path),
                        "project_key": PROJECT_KEY,
                        "project_root": str(project_root)
                    }
                )
            )

            print(json.dumps(improvement_result, indent=4))

            # test_calculator.py imports calculator, so the project's own
            # tests check the change and no review is needed.
            assert improvement_result["status"] == "completed", improvement_result
            assert improvement_result["passed"] is True, improvement_result

            print("\nImproved code:\n" + source_file_path.read_text(encoding="utf-8"))
            print("Single file improvement test passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp_dir:
        project_root = Path(temp_dir) / "single-file-sample"
        project_root.mkdir()
        create_sample_project(project_root)
        asyncio.run(test_single_file_tools(project_root))
