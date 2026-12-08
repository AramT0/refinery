import json
import os
import pytest
from run_lock import ProjectBusyError, get_lock_path, is_process_running, project_lock

def test_lock_released_after_run(tmp_path):
    with project_lock(tmp_path, "analysis"):
        assert get_lock_path(tmp_path).exists()

    assert not get_lock_path(tmp_path).exists()

def test_lock_released_after_error(tmp_path):
    with pytest.raises(KeyError), project_lock(tmp_path, "analysis"):
        raise KeyError("boom")

    assert not get_lock_path(tmp_path).exists()

def test_second_run_refused(tmp_path):
    with project_lock(tmp_path, "improvement"):
        with pytest.raises(ProjectBusyError, match="Another improvement is already working") as raised:
            with project_lock(tmp_path, "analysis"):
                pass

    # A lock left by a crash can look active, so the message says how to clear it.
    assert str(get_lock_path(tmp_path)) in str(raised.value)

def test_other_projects_not_blocked(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()

    with project_lock(tmp_path / "a", "improvement"), project_lock(tmp_path / "b", "improvement"):
        pass

def test_stale_lock_taken_over(tmp_path):
    lock_path = get_lock_path(tmp_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    # A process id that is not running.
    lock_path.write_text(json.dumps({"pid": 2**22 + 12345, "operation": "improvement"}), encoding="utf-8")

    with project_lock(tmp_path, "analysis"):
        assert json.loads(lock_path.read_text(encoding="utf-8"))["pid"] == os.getpid()

def test_unreadable_lock_taken_over(tmp_path):
    lock_path = get_lock_path(tmp_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text("not json", encoding="utf-8")

    with project_lock(tmp_path, "analysis"):
        pass

def test_process_check():
    assert is_process_running(os.getpid())
    assert not is_process_running(2**22 + 12345)

def test_tool_refused_while_project_busy(tmp_path):
    from unittest.mock import patch
    from mcp_server import analyze_project

    from mcp.server.mcpserver.exceptions import ToolError

    with patch("mcp_server.run_project_analysis") as mock_analysis, project_lock(str(tmp_path.resolve()), "improvement"):
        with pytest.raises(ToolError, match="already working on this project"):
            analyze_project(project_root=str(tmp_path.resolve()), project_key="shop")

    mock_analysis.assert_not_called()
