from unittest.mock import MagicMock, patch
import pytest
from core.config import SetupError
from languages.python.packages import clean_requirement, collect_project_requirements
from project.test_runs import prepare_sandbox
from services.docker import Docker
from services.sandbox import get_dependency_image_tag

CONFIG = {
    "target": "python",
    "install_project_dependencies": True,
    "sandbox": {"image": "python-test-sandbox", "build_timeout": 60}
}

def write(root, relative_path, content):
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")

@pytest.mark.parametrize("line, expected", [
    ("requests>=2.0", "requests>=2.0"),
    ("numpy==1.26 ; python_version >= '3.10'", "numpy==1.26 ; python_version >= '3.10'"),
    ("attrs[tests]", "attrs[tests]"),
    ("pytest  # test runner", "pytest"),
    ("# comment", None),
    ("", None),
    ("-e .", None),
    ("--index-url https://example.com/simple", None),
    ("./local-package", None),
    ("pkg @ https://example.com/pkg.whl", None),
    ("pkg @ file:///tmp/pkg", None),
    ("requests; python_version>'3'\r--extra-index-url https://example.com/simple", None),
    ("requests; python_version>'3'\x85--index-url https://example.com/simple", None),
])
def test_clean_requirement(line, expected):
    assert clean_requirement(line) == expected

def test_requirements_files_and_includes(tmp_path):
    write(tmp_path, "requirements.txt", "requests==2.31\n-r requirements/base.txt\n-e .\n")
    write(tmp_path, "requirements/base.txt", "attrs\n-r ../requirements.txt\n")
    write(tmp_path, "requirements-dev.txt", "pytest-mock\n")

    assert collect_project_requirements(tmp_path) == ["attrs", "pytest-mock", "requests==2.31"]

def test_include_outside_project_ignored(tmp_path):
    project = tmp_path / "project"
    write(tmp_path, "secret.txt", "should-not-install\n")
    write(project, "requirements.txt", "-r ../secret.txt\nrequests\n")

    assert collect_project_requirements(project) == ["requests"]

def test_pyproject_dependencies(tmp_path):
    write(tmp_path, "pyproject.toml", """
[project]
name = "shop"
dependencies = ["requests>=2", "pkg @ https://example.com/pkg.whl"]

[project.optional-dependencies]
test = ["pytest-mock"]
docs = ["sphinx"]

[dependency-groups]
dev = ["freezegun", {include-group = "test"}]
""")

    assert collect_project_requirements(tmp_path) == ["freezegun", "pytest-mock", "requests>=2"]

def test_invalid_pyproject_ignored(tmp_path):
    write(tmp_path, "pyproject.toml", "[project\n")

    assert collect_project_requirements(tmp_path) == []

def test_image_tag_depends_on_requirements():
    first = get_dependency_image_tag("python-test-sandbox", ["requests"])
    second = get_dependency_image_tag("python-test-sandbox", ["requests==2.31"])

    assert first.startswith("python-test-sandbox-deps:")
    assert first != second
    assert first == get_dependency_image_tag("python-test-sandbox", ["requests"])

def docker(existing_images, build_returncode=0):
    """Fake docker: 'image inspect' succeeds for existing_images, 'build' records the call."""
    builds = []

    def run(command, **kwargs):
        if command[:2] == ["docker", "version"]:
            return MagicMock(returncode=0, stdout="27.0.0", stderr="")

        if command[:3] == ["docker", "image", "inspect"]:
            return MagicMock(returncode=0 if command[3] in existing_images else 1)

        if command[:2] == ["docker", "build"]:
            context = command[-1]
            from pathlib import Path
            builds.append({
                "tag": command[command.index("-t") + 1],
                "dockerfile": (Path(context) / "Dockerfile").read_text(encoding="utf-8"),
                "requirements": (Path(context) / "requirements.txt").read_text(encoding="utf-8")
                if (Path(context) / "requirements.txt").exists() else None
            })
            return MagicMock(returncode=build_returncode, stdout="pip output", stderr="error: no such package")

        raise AssertionError(command)

    return run, builds

def test_no_requirements_uses_base_image(tmp_path):
    run, builds = docker({"python-test-sandbox"})

    with patch("services.docker.subprocess.run", side_effect=run):
        config = prepare_sandbox(tmp_path, CONFIG, Docker())

    assert config["sandbox"]["image"] == "python-test-sandbox"
    assert builds == []

def test_missing_base_image_built(tmp_path):
    run, builds = docker(set())

    with patch("services.docker.subprocess.run", side_effect=run):
        prepare_sandbox(tmp_path, CONFIG, Docker())

    assert builds[0]["tag"] == "python-test-sandbox"
    assert "pytest" in builds[0]["dockerfile"]

def test_dependency_image_built_once(tmp_path):
    write(tmp_path, "requirements.txt", "requests==2.31\n")
    run, builds = docker({"python-test-sandbox"})

    with patch("services.docker.subprocess.run", side_effect=run):
        config = prepare_sandbox(tmp_path, CONFIG, Docker())

    tag = config["sandbox"]["image"]
    assert tag.startswith("python-test-sandbox-deps:")
    assert builds[0]["requirements"] == "requests==2.31\n"
    assert "FROM python-test-sandbox" in builds[0]["dockerfile"]
    assert builds[0]["dockerfile"].rstrip().endswith("USER 10001:10001")
    # The caller's config is not changed.
    assert CONFIG["sandbox"]["image"] == "python-test-sandbox"

    run, builds = docker({"python-test-sandbox", tag})

    with patch("services.docker.subprocess.run", side_effect=run):
        assert prepare_sandbox(tmp_path, CONFIG, Docker())["sandbox"]["image"] == tag

    assert builds == []

def test_dependency_install_can_be_turned_off(tmp_path):
    write(tmp_path, "requirements.txt", "requests\n")
    run, builds = docker({"python-test-sandbox"})

    with patch("services.docker.subprocess.run", side_effect=run):
        config = prepare_sandbox(tmp_path, {**CONFIG, "install_project_dependencies": False}, Docker())

    assert config["sandbox"]["image"] == "python-test-sandbox"
    assert builds == []

def test_failed_build_explains_error(tmp_path):
    write(tmp_path, "requirements.txt", "no-such-package\n")
    run, _ = docker({"python-test-sandbox"}, build_returncode=1)

    with (
        patch("services.docker.subprocess.run", side_effect=run),
        pytest.raises(SetupError, match="no such package")
    ):
        prepare_sandbox(tmp_path, CONFIG, Docker())

def test_docker_not_installed(tmp_path):
    with (
        patch("services.docker.subprocess.run", side_effect=FileNotFoundError("docker")),
        pytest.raises(SetupError, match="Docker was not found")
    ):
        prepare_sandbox(tmp_path, CONFIG, Docker())

def test_docker_not_running(tmp_path):
    not_running = MagicMock(returncode=1, stdout="", stderr="Cannot connect to the Docker daemon")

    with (
        patch("services.docker.subprocess.run", return_value=not_running),
        pytest.raises(SetupError, match="not running")
    ):
        prepare_sandbox(tmp_path, CONFIG, Docker())

@pytest.mark.parametrize("line, expected", [
    ("Django >= 4.2", "Django >= 4.2"),
    ("attrs [tests] ~= 23.1", "attrs [tests] ~= 23.1"),
    ("pkg not-a-specifier", None),
    ("pkg[unclosed", None),
])
def test_clean_requirement_specifiers(line, expected):
    assert clean_requirement(line) == expected

def test_clean_requirement_long_line():
    assert clean_requirement("a" * 50_000 + "[" + " " * 50_000) is None

# What "pip-compile --generate-hashes" and "poetry export" write.
HASHED = (
    "# This file is generated \\\n"
    "certifi==2024.8.30 \\\n"
    "    --hash=sha256:aaa \\\n"
    "    --hash=sha256:bbb\n"
    "    # via requests\n"
    "idna==3.10 ; python_version >= '3.12' \\\n"
    "    --hash=sha256:ccc\n"
    "six==1.16.0 --hash=sha256:ddd\n"
)

def test_requirements_with_hashes(tmp_path):
    write(tmp_path, "requirements.txt", HASHED)

    assert collect_project_requirements(tmp_path) == [
        "certifi==2024.8.30", "idna==3.10 ; python_version >= '3.12'", "six==1.16.0"
    ]

def test_joined_line_cannot_hide_an_option(tmp_path):
    write(tmp_path, "requirements.txt", "six \\\n--index-url https://example.com/simple\n--extra-index-url \\\nhttps://example.com\n")

    assert collect_project_requirements(tmp_path) == ["six"]

# PowerShell 5.1 writes UTF-16 with ">" and a UTF-8 BOM with "-Encoding utf8".
@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_requirements_in_the_encodings_of_windows(tmp_path, encoding):
    (tmp_path / "requirements.txt").write_bytes("requests==2.34.2\r\nsix\r\n".encode(encoding))

    assert collect_project_requirements(tmp_path) == ["requests==2.34.2", "six"]

def test_requirements_with_a_comment_in_an_old_encoding(tmp_path):
    (tmp_path / "requirements.txt").write_bytes("# für Tests\nrequests==2.34.2\n".encode("cp1252"))

    assert collect_project_requirements(tmp_path) == ["requests==2.34.2"]

POETRY = """
[tool.poetry.dependencies]
python = "^3.12"
requests = "^2.3"
"""

@pytest.mark.parametrize("content", [
    POETRY,
    "[tool.poetry.group.dev.dependencies]\npytest-mock = '*'\n",
    "[tool.poetry.dev-dependencies]\npytest-mock = '*'\n",
])
def test_poetry_packages_are_not_left_out_silently(tmp_path, content):
    write(tmp_path, "pyproject.toml", content)

    with pytest.raises(SetupError, match="Poetry"):
        collect_project_requirements(tmp_path)

def test_poetry_project_with_a_requirements_file(tmp_path):
    write(tmp_path, "pyproject.toml", POETRY)
    write(tmp_path, "requirements.txt", "requests==2.34.2\n")

    assert collect_project_requirements(tmp_path) == ["requests==2.34.2"]

@pytest.mark.parametrize("content", ["[tool.poetry.dependencies]\npython = '^3.12'\n", "[tool]\npoetry = 1\n"])
def test_poetry_project_without_packages(tmp_path, content):
    write(tmp_path, "pyproject.toml", content)

    assert collect_project_requirements(tmp_path) == []

def test_comment_and_tab_end_a_requirement(tmp_path):
    write(tmp_path, "requirements.txt", "attrs==1 \\\n# note\nsix==1.16.0\t--index-url https://example.com/simple\n")

    assert collect_project_requirements(tmp_path) == ["attrs==1", "six==1.16.0"]

@pytest.mark.parametrize("line", [
    "-r base.txt", "-r base.txt  # shared", "-rbase.txt", "--requirement base.txt", "--requirement=base.txt", "-r\tbase.txt"
])
def test_every_way_to_include_a_requirements_file(tmp_path, line):
    write(tmp_path, "requirements.txt", f"{line}\nsix\n")
    write(tmp_path, "base.txt", "attrs\n")

    assert collect_project_requirements(tmp_path) == ["attrs", "six"]

# A list that Refinery cannot read: file, content, what the message names.
UNREAD_LISTS = [
    ("setup.cfg", "[options]\ninstall_requires =\n    requests\n", "setup.cfg"),
    ("setup.cfg", "[options.extras_require]\ntest = pytest-mock\n", "setup.cfg"),
    ("setup.py", "from setuptools import setup\nsetup(install_requires=['requests'])\n", "setup.py"),
    ("setup.py", "import setuptools\nsetuptools.setup(tests_require=read('x'))\n", "setup.py"),
    ("requirements/dev.txt", "requests\n", "requirements/dev.txt"),
    ("pyproject.toml", "[tool.uv]\ndev-dependencies = ['requests']\n", "[tool.uv]"),
    ("pyproject.toml", "[tool.pdm.dev-dependencies]\ntest = ['requests']\n", "[tool.pdm]"),
    ("pyproject.toml", "[project]\nname = 'a'\ndynamic = ['version', 'dependencies']\n", "dynamic"),
]

@pytest.mark.parametrize("path, content, place", UNREAD_LISTS)
def test_unread_package_list_is_named(tmp_path, path, content, place):
    write(tmp_path, path, content)

    with pytest.raises(SetupError, match="requirements.txt") as raised:
        collect_project_requirements(tmp_path)

    assert place in str(raised.value)

    # With a list that can be read, the project has said what it needs.
    write(tmp_path, "requirements.txt", "requests\n")
    assert collect_project_requirements(tmp_path) == ["requests"]

@pytest.mark.parametrize("path, content", [
    ("setup.cfg", "[options]\npackages = find:\n[options.extras_require]\ndocs = sphinx\n"),
    ("setup.cfg", "no section\n"),
    ("setup.py", "from setuptools import setup\nsetup(name='a', install_requires=[])\n"),
    ("setup.py", "not python\n"),
    ("requirements/dev.txt", "# nothing yet\n"),
    ("pyproject.toml", "[project]\nname = 'a'\ndynamic = ['version']\n"),
    ("pyproject.toml", "project = 1\n"),
    ("pyproject.toml", "[project]\ndependencies = 'requests'\n"),
])
def test_project_that_lists_no_packages(tmp_path, path, content):
    write(tmp_path, path, content)

    assert collect_project_requirements(tmp_path) == []
