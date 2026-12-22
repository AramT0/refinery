"""Which Python files are tests."""

from pathlib import Path

TEST_DIRECTORIES = {"tests", "test"}

def is_test_file(relative_path):
    path = Path(relative_path)
    file_name = path.name

    if file_name == "conftest.py":
        return True

    if file_name.startswith("test_") or file_name.endswith("_test.py"):
        return True

    for directory_name in path.parent.parts:
        if directory_name in TEST_DIRECTORIES:
            return True

    return False
