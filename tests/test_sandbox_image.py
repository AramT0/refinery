from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from core.config import SetupError
from languages.python.packages import (
    choose_python_version,
    clean_requirement,
    collect_project_requirements,
    explain_missing_modules
)
from project.test_runs import prepare_sandbox
from services.docker import Docker
from services import project_image

CONFIG = {
    "target": "python",
    "install_project_dependencies": True,
    "sandbox": {"image": None, "build_timeout": 60}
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

class FakeDocker:
    """Docker's images: name → labels. offline: nothing can be pulled or built."""

    def __init__(self, offline=False):
        self.images = {}
        self.builds = []
        self.pulled = []
        self.offline = offline
        self.outdated = ""

    def __call__(self, command, **kwargs):
        answer = MagicMock(returncode=0, stdout="", stderr="")

        if command[:3] == ["docker", "image", "inspect"]:
            answer.returncode = 0 if command[3] in self.images else 1
        elif command[:2] == ["docker", "pull"]:
            self.pulled.append(command[-1])
            answer.returncode = int(self.offline)
        elif command[:3] == ["docker", "images", "--quiet"]:
            answer.stdout = self.outdated
        elif command[:2] == ["docker", "images"]:
            wanted = {value.removeprefix("label=") for value in command if value.startswith("label=")}
            answer.stdout = "\n".join(name for name, labels in self.images.items() if wanted <= labels)
        elif command[:2] == ["docker", "rmi"]:
            self.images.pop(command[-1])
        elif command[:2] == ["docker", "build"]:
            context = Path(command[-1])
            tag = command[command.index("-t") + 1]
            requirements = context / "requirements.txt"
            self.builds.append({
                "tag": tag,
                "dockerfile": (context / "Dockerfile").read_text(encoding="utf-8"),
                "requirements": requirements.read_text(encoding="utf-8") if requirements.exists() else None
            })

            if self.offline:
                answer.returncode, answer.stdout, answer.stderr = 1, "pip output", "error: no such package"
            else:
                self.images[tag] = {command[i + 1] for i, part in enumerate(command) if part == "--label"}
        else:
            assert command[:2] == ["docker", "version"], command

        return answer

@pytest.fixture
def docker():
    fake = FakeDocker()

    with patch("services.docker.subprocess.run", side_effect=lambda command, **kwargs: fake(command, **kwargs)):
        yield fake

def prepare(root, **config):
    return prepare_sandbox(root, {**CONFIG, **config}, Docker())["sandbox"]

def test_image_of_a_project(tmp_path, docker):
    write(tmp_path, "requirements.txt", "requests==2.31\n")
    sandbox = prepare(tmp_path)
    [build] = docker.builds

    assert sandbox["image"] == build["tag"]
    assert build["tag"].startswith("refinery-python-sandbox:")
    assert build["requirements"] == "requests==2.31\n"
    assert build["dockerfile"].startswith("FROM python:3.12-slim\n")
    assert "pytest" in build["dockerfile"]
    assert build["dockerfile"].rstrip().endswith("USER 10001:10001")
    assert docker.pulled == ["python:3.12-slim"]
    # The caller's config is not changed, and the next run builds nothing.
    assert CONFIG["sandbox"]["image"] is None
    assert prepare(tmp_path)["image"] == build["tag"]
    assert len(docker.builds) == 1

def test_claude_hears_about_outdated_images_only_after_a_build(tmp_path, docker, monkeypatch):
    notice = "2 outdated Docker images of Refinery."
    monkeypatch.setattr("services.project_image.describe_outdated_images", lambda containers: notice)

    assert prepare(tmp_path)["notes"] == [notice]
    # Once per project and version is enough.
    assert prepare(tmp_path)["notes"] == []

def test_new_packages_replace_the_projects_old_image(tmp_path, docker):
    write(tmp_path / "a", "requirements.txt", "requests\n")
    write(tmp_path / "b", "requirements.txt", "requests\n")
    first, other = prepare(tmp_path / "a")["image"], prepare(tmp_path / "b")["image"]
    write(tmp_path / "a", "requirements.txt", "attrs\n")
    second = prepare(tmp_path / "a")["image"]

    # The same packages in another project are that project's image.
    assert first != other
    assert set(docker.images) == {second, other}

def test_every_release_builds_a_fresh_image(tmp_path, docker, monkeypatch):
    first = prepare(tmp_path)["image"]
    monkeypatch.setattr(project_image, "get_engine_version", lambda: "99.0.0")
    second = prepare(tmp_path)["image"]

    assert first != second
    assert set(docker.images) == {second}
    # Before the packages: Docker would else take them from its cache.
    assert docker.builds[1]["dockerfile"].index("ARG REFINERY_VERSION=99.0.0") < docker.builds[1]["dockerfile"].index("RUN pip")
    assert docker.pulled == ["python:3.12-slim"] * 2

def test_old_image_is_used_when_a_new_one_cannot_be_built(tmp_path, docker, monkeypatch):
    first = prepare(tmp_path)["image"]
    monkeypatch.setattr(project_image, "get_engine_version", lambda: "99.0.0")
    docker.offline = True
    sandbox = prepare(tmp_path)

    assert sandbox["image"] == first
    assert "could not be rebuilt" in sandbox["notes"][0]

    # With other packages, the old image would test something else.
    write(tmp_path, "requirements.txt", "attrs\n")

    with pytest.raises(SetupError, match="no such package"):
        prepare(tmp_path)

@pytest.mark.parametrize("image, base", [
    ("python:3.14-slim", "python:3.14-slim"),
    # The default name of older versions in a settings file.
    ("python-test-sandbox", "python:3.12-slim"),
])
def test_image_setting_is_only_the_base(tmp_path, docker, image, base):
    sandbox = prepare(tmp_path, sandbox={"image": image})

    assert docker.builds[0]["dockerfile"].startswith(f"FROM {base}\n")
    assert sandbox["image"].startswith("refinery-python-sandbox:")
    assert image not in docker.images

def test_dependency_install_can_be_turned_off(tmp_path, docker):
    write(tmp_path, "requirements.txt", "requests\n")
    prepare(tmp_path, install_project_dependencies=False)

    assert docker.builds[0]["requirements"] is None
    assert "pytest" in docker.builds[0]["dockerfile"]

def test_failed_build_explains_error(tmp_path, docker):
    docker.offline = True

    with pytest.raises(SetupError, match="no such package"):
        prepare(tmp_path)

@pytest.mark.parametrize("requires, version", [
    (">=3.13", "3.13"), (">=3.8", "3.12"), (">=3.12.4", "3.12"), ("", "3.12"), (">3.12", "3.13"), ("==3.11.*", "3.11"),
    ("<3.12", "3.11"), (">=3.8, <3.11", "3.10"), ("~=3.10", "3.12"), ("~=3.10.2", "3.10"), ("==3.14", "3.14"),
    ("!=3.12.*,>=3.9", "3.13"), (">=3.9,!=3.9.7", "3.12"), ("^3.13", "3.13"), ("<=3.11", "3.11"),
    # Nothing fits, or it cannot be read: the usual version, and the tests decide.
    (">=4", "3.12"), ("three", "3.12"),
])
def test_python_version_of_a_project(tmp_path, requires, version):
    write(tmp_path, "pyproject.toml", f'[project]\nname = "a"\nrequires-python = "{requires}"\n')

    assert choose_python_version(tmp_path) == version

@pytest.mark.parametrize("path, content", [
    ("pyproject.toml", "[tool.poetry.dependencies]\npython = '^3.13'\n"),
    ("setup.cfg", "[options]\npython_requires = >=3.13\n"),
])
def test_python_version_in_other_places(tmp_path, path, content):
    write(tmp_path, path, content)

    assert choose_python_version(tmp_path) == "3.13"

def test_windows_packages_are_left_out(tmp_path, docker):
    write(tmp_path, "requirements.txt", "requests\npywin32==312\nPyWinPTY\n")
    sandbox = prepare(tmp_path)

    assert docker.builds[0]["requirements"] == "requests\n"
    assert sandbox["notes"] == [
        "Left out of the test sandbox, because they only exist for Windows: PyWinPTY, pywin32==312."
    ]

MISSING = "E   ModuleNotFoundError: No module named 'yaml.loader'\nE   ModuleNotFoundError: No module named 'shop'\n"

def test_missing_modules_are_explained(tmp_path):
    write(tmp_path, "shop/__init__.py", "")
    write(tmp_path, "setup.py", "from setuptools import setup\nsetup(install_requires=['PyYAML'])\n")
    hint = explain_missing_modules(tmp_path, MISSING)

    assert "yaml" in hint and "'shop'" not in hint
    assert "setup.py" in hint and "requirements.txt" in hint
    assert explain_missing_modules(tmp_path, "E   assert 1 == 2\n") is None
    assert explain_missing_modules(tmp_path, "No module named 'shop'") is None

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
def test_poetry_packages_are_named_when_a_module_is_missing(tmp_path, content):
    write(tmp_path, "pyproject.toml", content)

    # Nothing is stopped before the tests ran: they may not need them.
    assert collect_project_requirements(tmp_path) == []
    assert "Poetry" in explain_missing_modules(tmp_path, MISSING)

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

    assert collect_project_requirements(tmp_path) == []
    assert place in explain_missing_modules(tmp_path, MISSING)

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
