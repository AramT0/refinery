import paths
import getpass
import os
import shutil
import tempfile
from pathlib import Path
from workflows.analyze import run_project_analysis
from core.config import get_config
from mcp_server import create_services

# Real integration check: analyzes a project with Python, JavaScript and
# TypeScript files on the real SonarQube server, first complete, then
# with files SonarQube cannot analyze. Works on a temporary copy.
# Run manually: python tests/integration/integration_languages.py

PROJECT_KEY = "refinery-language-check"

def analyze(root):
    return run_project_analysis(str(root), PROJECT_KEY, create_services(root).analyzer, get_config(str(root)))

def show(title, report):
    print(f"\n=== {title}")
    print("Project score:", report["project_score"], "| status:", report["status"], "| ratings:", report["sonar_ratings"])
    print("Coverage problem:", report["coverage_problem"])

    for path, item in report["files"].items():
        rules = [issue["rule"] for issue in item["issues"]]
        print(f"  {path:26} score={item['score']:3} lines={(item['measures'] or {}).get('lines_of_code')} rules={rules}")

    for language in report["languages"].values():
        print(" ", language["display_name"], language["score"], language["status"], language["not_analyzed"])

def main():
    if not os.getenv("SONAR_TOKEN"):
        os.environ["SONAR_TOKEN"] = getpass.getpass("SonarQube User Token (not shown while you type or paste): ").strip()

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "project"
        shutil.copytree(paths.SAMPLE_PROJECT, root, ignore=shutil.ignore_patterns(".refinery", "__pycache__"))
        shutil.copytree(paths.REPO_ROOT / "examples" / "shop-project-js", root / "web", ignore=shutil.ignore_patterns(".refinery"))
        (root / "web/src/empty.js").write_text("", encoding="utf-8")
        (root / "web/src/comment.js").write_text("// Only a comment.\n", encoding="utf-8")

        report = analyze(root)
        show("Every file can be analyzed", report)
        assert report["complete"], report["languages"]
        assert set(report["languages"]) == {"python", "javascript", "typescript"}
        assert report["files"]["web/src/pricing.ts"]["issues"], "no TypeScript issues found"
        assert report["files"]["web/src/receipt.js"]["issues"], "no JavaScript issues found"

        (root / "web/src/broken.ts").write_text("export function broken( {\n", encoding="utf-8")

        report = analyze(root)
        show("One file has a syntax error", report)
        assert report["project_score"] is None
        assert [group["files"] for group in report["languages"]["typescript"]["not_analyzed"]] == [["web/src/broken.ts"]]

    print("\nLanguage integration test passed.")

if __name__ == "__main__":
    main()
