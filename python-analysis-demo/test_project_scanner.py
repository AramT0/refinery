import pytest
from project_scanner import (
    discover_project_files,
    is_test_file,
    ProjectTooLargeError
)

def create_files(root, relative_paths):
    for relative_path in relative_paths:
        file_path = root / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text("x = 1\n", encoding="utf-8")

def test_sources_and_tests_separated(tmp_path):
    create_files(tmp_path, [
        "main.py",
        "shop/__init__.py",
        "shop/cart.py",
        "test_main.py",
        "shop/cart_test.py",
        "tests/helpers.py",
        "conftest.py"
    ])

    project_files = discover_project_files(tmp_path)

    assert project_files.source_files == [
        "main.py",
        "shop/__init__.py",
        "shop/cart.py"
    ]
    assert project_files.test_files == [
        "conftest.py",
        "shop/cart_test.py",
        "test_main.py",
        "tests/helpers.py"
    ]

def test_excluded_directories_skipped(tmp_path):
    create_files(tmp_path, [
        "main.py",
        ".venv/lib/module.py",
        "venv/module.py",
        ".git/hook.py",
        "__pycache__/main.py",
        "build/main.py",
        ".scannerwork/temp.py",
        # The engine no longer writes backups or reports into projects,
        # so folders with these names are ordinary project code.
        "backups/main.py",
        "reports/main.py"
    ])

    project_files = discover_project_files(tmp_path)

    assert project_files.all_files == ["backups/main.py", "main.py", "reports/main.py"]

def test_non_python_files_ignored(tmp_path):
    create_files(tmp_path, ["main.py", "README.md", "script.js", "main.py.bak"])

    assert discover_project_files(tmp_path).all_files == ["main.py"]

def test_project_file_limit(tmp_path):
    create_files(tmp_path, ["a.py", "b.py", "c.py"])

    with pytest.raises(ProjectTooLargeError, match="contains 3 Python files"):
        discover_project_files(tmp_path, max_project_files=2)

@pytest.mark.parametrize("relative_path, expected", [
    ("test_cart.py", True),
    ("cart_test.py", True),
    ("conftest.py", True),
    ("tests/helpers.py", True),
    ("shop/test/fixtures.py", True),
    ("cart.py", False),
    ("contest.py", False),
    ("latest_results.py", False)
])
def test_is_test_file(relative_path, expected):
    assert is_test_file(relative_path) is expected
