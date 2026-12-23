from unittest.mock import ANY, patch
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from core.services import Services
from mcp_server import analyze_code, create_services, improve_code
from stand_ins import fake_services

SERVICES = fake_services()


def test_analyze_code_success(tmp_path):
    source_file = tmp_path / "example.py"

    source_file.write_text(
        "def add(a, b):\n    return a + b\n",
        encoding="utf-8"
    )

    project_key = "mcp-analysis-test"
    project_root = str(tmp_path.resolve())

    config = {}

    report = {
        "score": 100,
        "passed": True
    }

    with (
        patch(
            "mcp_server.get_config",
            return_value=config
        ),
        patch("mcp_server.create_services", return_value=SERVICES),
        patch(
            "mcp_server.run_analysis",
            return_value=report
        ) as mock_analysis
    ):
        result = analyze_code(
            source_file_path=str(source_file),
            project_key=project_key,
            project_root=project_root
        )

        assert result == report

        mock_analysis.assert_called_once_with(
            str(source_file.resolve()),
            project_key,
            project_root,
            SERVICES.analyzer,
            config
        )

def test_analyze_code_invalid_project_key(tmp_path):
    source_file = tmp_path / "example.py"

    source_file.write_text(
        "def add(a, b):\n    return a + b\n",
        encoding="utf-8"
    )

    project_key = "invalid project key"
    project_root = str(tmp_path.resolve())

    with patch("mcp_server.run_analysis") as mock_analysis:

        with pytest.raises(
            ToolError,
            match="Invalid project key format."
        ):
            analyze_code(
                source_file_path=str(source_file),
                project_key=project_key,
                project_root=project_root
            )

        mock_analysis.assert_not_called()

def test_analyze_code_outside_project(tmp_path):
    project_root = tmp_path / "project"
    project_root.mkdir()

    source_file = tmp_path / "example.py"

    source_file.write_text(
        "def add(a, b):\n    return a + b\n",
        encoding="utf-8"
    )

    with patch("mcp_server.run_analysis") as mock_analysis:

        with pytest.raises(
            ToolError,
            match="File is outside the project directory"
        ):
            analyze_code(
                source_file_path=str(source_file),
                project_key="mcp-analysis-test",
                project_root=str(project_root)
            )

        mock_analysis.assert_not_called()

def test_improve_code_runs_the_project_workflow_on_one_file(tmp_path):
    source_file = tmp_path / "shop" / "cart.py"
    source_file.parent.mkdir()
    source_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    project_root = str(tmp_path.resolve())
    expected_result = {"status": "review_required", "review_id": "rid"}

    with patch("mcp_server.run_project_improvement", return_value=expected_result) as mock_improvement:
        result = improve_code(
            source_file_path=str(source_file),
            project_key="mcp-improvement-test",
            project_root=project_root
        )

    assert result == expected_result
    mock_improvement.assert_called_once_with(project_root, "mcp-improvement-test", ANY, only=["shop/cart.py"])
    assert isinstance(mock_improvement.call_args.args[2], Services)

def test_improve_code_outside_project(tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    project_root = tmp_path / "project"
    project_root.mkdir()

    with (
        patch("mcp_server.run_project_improvement") as mock_improvement,
        pytest.raises(ToolError, match="outside the project")
    ):
        improve_code(
            source_file_path=str(outside),
            project_key="shop",
            project_root=str(project_root.resolve())
        )

    mock_improvement.assert_not_called()

def test_analyze_project_success(tmp_path):
    from mcp_server import analyze_project

    project_root = str(tmp_path.resolve())
    expected_report = {"project_score": 100, "passed": True, "files": {}, "clean_files_left_out": 0}

    with (
        patch("mcp_server.get_config", return_value={}),
        patch("mcp_server.create_services", return_value=SERVICES),
        patch(
            "mcp_server.run_project_analysis",
            return_value=expected_report
        ) as mock_analysis
    ):
        result = analyze_project(
            project_root=project_root,
            project_key="mcp-project-test"
        )

    assert result == expected_report

    mock_analysis.assert_called_once_with(
        project_root,
        "mcp-project-test",
        SERVICES.analyzer,
        {}
    )


def test_analyze_project_invalid_key(tmp_path):
    from mcp_server import analyze_project

    with patch("mcp_server.run_project_analysis") as mock_analysis:

        with pytest.raises(ToolError, match="Invalid project key format."):
            analyze_project(
                project_root=str(tmp_path.resolve()),
                project_key="invalid key"
            )

        mock_analysis.assert_not_called()


def test_improve_project_tool(tmp_path):
    from mcp_server import improve_project

    expected_result = {"status": "completed"}

    with patch(
        "mcp_server.run_project_improvement",
        return_value=expected_result
    ) as mock_improvement:
        result = improve_project(
            project_root=str(tmp_path.resolve()),
            project_key="mcp-project-improvement"
        )

    assert result == expected_result

    mock_improvement.assert_called_once_with(
        str(tmp_path.resolve()),
        "mcp-project-improvement",
        ANY,
        only=None,
            language=None
    )

def test_apply_approved_changes_tool(tmp_path):
    from mcp_server import apply_approved_changes

    with patch(
        "mcp_server.apply_changes",
        return_value={"status": "completed"}
    ) as mock_apply:
        result = apply_approved_changes(project_root=str(tmp_path.resolve()), review_id="rid")

    assert result == {"status": "completed"}
    mock_apply.assert_called_once_with(str(tmp_path.resolve()), "rid", ANY, None)

def test_apply_approved_changes_relative_root():
    from mcp_server import apply_approved_changes

    with (
        patch("mcp_server.apply_changes") as mock_apply,
        pytest.raises(ToolError)
    ):
        apply_approved_changes(project_root="relative/path", review_id="rid")

    mock_apply.assert_not_called()

def test_relative_root_refused_before_the_lock(tmp_path, monkeypatch):
    # The lock would create .refinery in the engine's working folder.
    from mcp_server import improve_project

    monkeypatch.chdir(tmp_path)

    with pytest.raises(ToolError, match="absolute"):
        improve_project(project_root=".", project_key="shop")

    assert not (tmp_path / ".refinery").exists()

def test_check_setup_tool():
    from mcp_server import check_setup

    with patch("mcp_server.run_setup_check", return_value={"ready": True}) as mock_check:
        assert check_setup(include_claude_sign_in=False) == {"ready": True}

    mock_check.assert_called_once_with(False)

def test_tools_report_missing_token(tmp_path, monkeypatch):
    from mcp_server import analyze_project
    from core.config import SetupError

    monkeypatch.delenv("SONAR_TOKEN", raising=False)

    with pytest.raises(ToolError, match="SONAR_TOKEN is not configured"):
        analyze_project(project_root=str(tmp_path.resolve()), project_key="shop")

def test_backup_tools(tmp_path):
    from mcp_server import list_backups, restore_backup

    root = str(tmp_path.resolve())

    with patch("mcp_server.find_backups", return_value=[]) as mock_list:
        assert list_backups(project_root=root) == {"project_root": root, "backups": []}

    mock_list.assert_called_once_with(root)

    with patch("mcp_server.restore_from_backup", return_value={"status": "restored"}) as mock_restore:
        assert restore_backup(project_root=root, backup_id="score_80.x") == {"status": "restored"}

    mock_restore.assert_called_once_with(root, "score_80.x")


def test_unexpected_errors_stay_generic(tmp_path):
    # Only errors meant for the user keep their message; a crash does not
    # pass internal details on to the client.
    from mcp_server import analyze_project

    with (
        patch("mcp_server.run_project_analysis", side_effect=KeyError("internal detail")),
        pytest.raises(KeyError)
    ):
        analyze_project(project_root=str(tmp_path.resolve()), project_key="shop")

def test_runtime_errors_reach_the_user(tmp_path):
    # Docker stopping or a failed analysis must not end as a bare "Error executing tool".
    from mcp_server import analyze_project

    with (
        patch("mcp_server.run_project_analysis", side_effect=RuntimeError("Unexpected sandbox return code: 125")),
        pytest.raises(ToolError, match="sandbox return code")
    ):
        analyze_project(project_root=str(tmp_path.resolve()), project_key="shop")

def test_server_hands_in_the_real_services_with_the_projects_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("SONAR_HOST_URL", "http://sonar.test:9000")
    services = create_services(tmp_path)

    assert services.analyzer.url == "http://sonar.test:9000"
    assert services.analyzer.max_wait_time > 0 and services.assistant.timeout > 0
    assert [type(service).__name__ for service in (services.analyzer, services.assistant, services.containers)] == [
        "SonarQube", "Claude", "Docker"
    ]

# ---------------------------------------------------------------------
# Cancelling a tool call (Esc in Claude Code)
# ---------------------------------------------------------------------

def test_cancelled_call_stops_before_it_changes_files(tmp_path):
    import threading
    from unittest.mock import AsyncMock, MagicMock
    import anyio
    from core.progress import report_progress
    from mcp_server import improve_project

    source_file = tmp_path / "cart.py"
    source_file.write_text("original", encoding="utf-8")
    started = threading.Event()
    cancelled = threading.Event()

    def workflow(*args, **kwargs):
        started.set()
        assert cancelled.wait(10)
        report_progress("Applying 1 change(s).")
        source_file.write_text("changed", encoding="utf-8")

    async def call_and_cancel():
        # The same way the MCP library runs a tool that is not async.
        async with anyio.create_task_group() as group:
            group.start_soon(anyio.to_thread.run_sync, lambda: improve_project(
                project_root=str(tmp_path), project_key="shop", ctx=MagicMock(report_progress=AsyncMock())
            ))
            assert await anyio.to_thread.run_sync(started.wait, 10)
            group.cancel_scope.cancel()
            cancelled.set()

    with patch("mcp_server.run_project_improvement", side_effect=workflow):
        anyio.run(call_and_cancel)

    assert source_file.read_text(encoding="utf-8") == "original"

def test_improve_project_with_chosen_files(tmp_path):
    from mcp_server import improve_project

    for name in ("a.py", "b.py"):
        (tmp_path / name).write_text("x = 1\n", encoding="utf-8")

    def improve(files):
        with (
            patch("mcp_server.create_services", return_value=SERVICES),
            patch("mcp_server.run_project_improvement", return_value={}) as run
        ):
            improve_project(project_root=str(tmp_path), project_key="shop", files=files)

        return run.call_args.kwargs["only"]

    # As the user or a report names them: relative or absolute, once each.
    assert improve(["b.py", str(tmp_path / "a.py"), "b.py"]) == ["b.py", "a.py"]
    assert improve(None) is None

    with pytest.raises(ToolError, match="No files"):
        improve([])
    with pytest.raises(ToolError, match="outside the project"):
        improve(["../other.py"])
    with pytest.raises(ToolError, match="not found"):
        improve(["c.py"])
