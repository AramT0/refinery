"""Finding and removing the Docker images Refinery made."""

import json
from unittest.mock import MagicMock, patch
import pytest
from services import project_image
from services.docker import Docker
from services.project_image import describe_outdated_images
from stand_ins import fake_docker
from workflows.docker_cleanup import clean_up_images

MB = 1024 * 1024

def image(name, version="0.50.0", path=None, size=200 * MB):
    labels = {"refinery.sandbox": "1"}

    if version is not None:
        labels |= {"refinery.version": version, "refinery.path": str(path)}

    return {"name": name, "size": size, "created": "2026-12-22T08:18:23.46Z", "labels": labels}

@pytest.fixture
def docker(tmp_path, monkeypatch):
    monkeypatch.setattr(project_image, "get_engine_version", lambda: "0.50.0")
    docker = fake_docker()
    docker.list_images.return_value = [
        image("refinery-python-sandbox:current", path=tmp_path),
        image("refinery-python-sandbox:earlier", "0.47.9", tmp_path),
        image("refinery-python-sandbox:gone", path=tmp_path / "deleted"),
        # Before 0.50.0 an image had neither a version nor a project.
        image("python-test-sandbox-deps:1", None, size=300 * MB)
    ]
    docker.remove_image.return_value = None

    return docker

def test_images_are_only_listed_at_first(docker, tmp_path):
    result = clean_up_images(docker)
    images = {item["name"]: item for item in result["images"]}

    assert result["status"] == "listed"
    assert result["outdated_count"] == 3
    assert result["outdated_size_mb"] == 700
    assert {name: item["outdated_reason"] for name, item in images.items()} == {
        "refinery-python-sandbox:current": None,
        "refinery-python-sandbox:earlier": "made by another Refinery version (0.47.9)",
        "refinery-python-sandbox:gone": "its project folder no longer exists",
        "python-test-sandbox-deps:1": "made by a Refinery version before 0.50.0"
    }
    assert images["refinery-python-sandbox:current"]["project"] == str(tmp_path)
    assert images["python-test-sandbox-deps:1"] | {"created": "2026-12-22", "size_mb": 300} == images["python-test-sandbox-deps:1"]
    docker.remove_image.assert_not_called()

def test_named_images_are_removed(docker):
    docker.remove_image.side_effect = lambda name: "in use" if name.endswith(":gone") else None
    result = clean_up_images(docker, ["python-test-sandbox-deps:1", "refinery-python-sandbox:gone"])

    assert result == {
        "status": "removed",
        "removed": ["python-test-sandbox-deps:1"],
        "removed_size_mb": 300,
        "not_removed": {"refinery-python-sandbox:gone": "in use"}
    }

@pytest.mark.parametrize("names", [["sonarqube:community"], ["python-test-sandbox-deps:1", "python:3.12-slim"], ["--force"]])
def test_other_images_are_never_removed(docker, names):
    with pytest.raises(ValueError, match="not images made by Refinery"):
        clean_up_images(docker, names)

    docker.remove_image.assert_not_called()

def test_notice_about_outdated_images(docker):
    assert describe_outdated_images(docker) == (
        "3 outdated Docker images of Refinery are on this computer (up to 700 MB). clean_up_docker can remove them."
    )
    docker.list_images.return_value = docker.list_images.return_value[:1]
    assert describe_outdated_images(docker) is None

def test_docker_lists_its_images():
    details = [
        {"RepoTags": ["a:1", "a:2"], "Size": 5, "Created": "2026-12-22T08:00:00Z", "Config": {"Labels": {"refinery.sandbox": "1"}}},
        # It lost its name to a newer image.
        {"RepoTags": [], "Size": 1, "Created": "2026-12-22T08:00:00Z", "Config": {"Labels": {"refinery.sandbox": "1"}}}
    ]
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return MagicMock(returncode=0, stdout="id1\nid2\n" if command[1] == "images" else json.dumps(details), stderr="")

    with patch("services.docker.subprocess.run", side_effect=run):
        images = Docker().list_images()

    assert [(item["name"], item["size"], item["labels"]) for item in images] == [
        ("a:1", 5, {"refinery.sandbox": "1"}), ("a:2", 5, {"refinery.sandbox": "1"})
    ]
    # Only images with Refinery's label are asked for.
    assert [command[-1] for command in commands if command[1] == "images"] == ["label=refinery.sandbox=1"]

def test_no_images():
    with patch("services.docker.subprocess.run", return_value=MagicMock(returncode=0, stdout="", stderr="")):
        assert Docker().list_images() == []

def test_tool_passes_the_names_on(docker):
    import mcp_server

    with patch("mcp_server.Docker", return_value=docker):
        assert mcp_server.clean_up_docker()["status"] == "listed"
        assert mcp_server.clean_up_docker(images=["python-test-sandbox-deps:1"])["status"] == "removed"
