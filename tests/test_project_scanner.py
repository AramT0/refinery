import pytest
from core.scan import ProjectTooLargeError, ScannedFile
from languages.python.files import is_test_file
from project.scanner import scan_files, why_file_is_out_of_scope
from project_files import find_python_files, scan_python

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

    project_files = find_python_files(tmp_path)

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
        "venv/pyvenv.cfg",
        ".git/hook.py",
        "__pycache__/main.py",
        "build/main.py",
        ".scannerwork/temp.py",
        # The engine no longer writes backups or reports into projects,
        # so folders with these names are ordinary project code.
        "backups/main.py",
        "reports/main.py"
    ])

    project_files = find_python_files(tmp_path)

    assert project_files.all_files == ["backups/main.py", "main.py", "reports/main.py"]

def test_non_python_files_ignored(tmp_path):
    create_files(tmp_path, ["main.py", "README.md", "script.js", "main.py.bak"])

    assert find_python_files(tmp_path).all_files == ["main.py"]

def test_project_file_limit(tmp_path):
    create_files(tmp_path, ["a.py", "b.py", "c.py"])

    with pytest.raises(ProjectTooLargeError, match="contains 3 Python files"):
        scan_python(tmp_path, max_files=2)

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


# ---------------------------------------------------------------------
# Exclude patterns
# ---------------------------------------------------------------------

def make_files(root, paths):
    for path in paths:
        file_path = root / path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text("x = 1\n", encoding="utf-8")

def test_exclude_patterns(tmp_path):
    make_files(tmp_path, [
        "src/lib/core.py",
        "typing_tests/mypy.py",
        "docs/conf.py",
        "docs/ext/helper.py",
        "app/migrations/0001.py",
        "tests/test_core.py",
        "typing_tests/test_types.py"
    ])

    files = find_python_files(
        tmp_path,
        exclude=["typing_tests/*", "docs", "*/migrations/*"]
    )

    assert files.source_files == ["src/lib/core.py"]
    assert files.excluded_files == [
        "app/migrations/0001.py",
        "docs/conf.py",
        "docs/ext/helper.py",
        "typing_tests/mypy.py"
    ]

    # Test files are never excluded, so they keep checking changes.
    assert files.test_files == ["tests/test_core.py", "typing_tests/test_types.py"]

    # Excluded files still reach the sandbox copy.
    assert "docs/conf.py" in files.all_files

def test_excluded_files_do_not_count_towards_limit(tmp_path):
    make_files(tmp_path, ["app.py"] + [f"vendor/m{i}.py" for i in range(5)])

    with pytest.raises(ProjectTooLargeError):
        scan_python(tmp_path, max_files=3)

    files, _ = scan_python(tmp_path, max_files=3, exclude=["vendor"])

    assert files.source_files == ["app.py"]

# ---------------------------------------------------------------------
# One scan for every language
# ---------------------------------------------------------------------

def test_scan_says_what_every_file_is(tmp_path):
    make_files(tmp_path, [
        "app.py", "test_app.py", "docs/conf.py", "docs/test_docs.py", "docs/a.ts", "web/a.ts", "web/a.test.ts",
        "web/types.d.ts", "README.md", "node_modules/pkg/index.js"
    ])
    exclude = "it matches the exclude setting"

    assert scan_files(tmp_path, ["docs"]).files == (
        ScannedFile("app.py", "python", "source"),
        ScannedFile("docs/a.ts", "typescript", "excluded", exclude),
        ScannedFile("docs/conf.py", "python", "excluded", exclude),
        ScannedFile("docs/test_docs.py", "python", "test"),
        ScannedFile("test_app.py", "python", "test"),
        ScannedFile("web/a.test.ts", "typescript", "test"),
        ScannedFile("web/a.ts", "typescript", "source"),
        ScannedFile("web/types.d.ts", "typescript", "skipped", "it is generated (minified code or type declarations)")
    )

def test_one_file_is_judged_like_in_the_scan(tmp_path):
    make_files(tmp_path, ["docs/conf.py", "docs/test_docs.py", "docs/test/a.ts", "web/types.d.ts", "web/a.ts"])

    for file in scan_files(tmp_path, ["docs"]).files:
        assert why_file_is_out_of_scope(tmp_path, tmp_path / file.path, ["docs"]) == file.reason

    make_files(tmp_path, ["build/a.py"])
    assert "never scanned" in why_file_is_out_of_scope(tmp_path, tmp_path / "build/a.py")
    assert "outside" in why_file_is_out_of_scope(tmp_path / "web", tmp_path / "docs/conf.py")

@pytest.mark.parametrize("name", ["env", "venv"])
def test_code_folder_named_like_an_environment_is_scanned(tmp_path, name):
    (tmp_path / name).mkdir()
    (tmp_path / name / "world.py").write_text("x = 1\n", encoding="utf-8")

    assert find_python_files(tmp_path).source_files == [f"{name}/world.py"]

@pytest.mark.parametrize("marker", ["pyvenv.cfg", "conda-meta/history"])
@pytest.mark.parametrize("name", ["env", "myenv", "py312"])
def test_real_environment_is_left_out(tmp_path, marker, name):
    for path in (f"{name}/Lib/module.py", f"{name}/{marker}"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("", encoding="utf-8")

    assert find_python_files(tmp_path).source_files == []
