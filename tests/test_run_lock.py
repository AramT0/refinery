import json
import os
import pytest
import subprocess
import sys
import threading
from services.run_lock import ProjectBusyError, get_lock_path, get_holder_path, is_process_running, project_lock

def test_lock_released_after_run(tmp_path):
    with project_lock(tmp_path, "analysis"):
        assert json.loads(get_holder_path(tmp_path).read_text(encoding="utf-8"))["operation"] == "analysis"

    assert not get_holder_path(tmp_path).exists()

    with project_lock(tmp_path, "analysis"):
        pass

def test_lock_released_after_error(tmp_path):
    with pytest.raises(KeyError), project_lock(tmp_path, "analysis"):
        raise KeyError("boom")

    with project_lock(tmp_path, "analysis"):
        pass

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

def test_files_left_by_a_crash_do_not_block(tmp_path):
    # An old lock file (also one of the earlier format) and a holder
    # file of a process that is gone are not locks.
    lock_path = get_lock_path(tmp_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(json.dumps({"pid": 2**22 + 12345, "operation": "improvement"}), encoding="utf-8")
    get_holder_path(tmp_path).write_text("not json", encoding="utf-8")

    with project_lock(tmp_path, "analysis"):
        assert json.loads(get_holder_path(tmp_path).read_text(encoding="utf-8"))["pid"] == os.getpid()

def test_only_one_of_many_threads_holds_the_lock(tmp_path):
    # TX-01: no two runs ever hold the lock together.
    start = threading.Barrier(8)
    inside = []
    most_inside = []
    lock = threading.Lock()

    def run():
        start.wait()
        try:
            with project_lock(tmp_path, "analysis"):
                with lock:
                    inside.append(1)
                    most_inside.append(len(inside))
                threading.Event().wait(0.05)
                with lock:
                    inside.pop()
        except ProjectBusyError:
            pass

    threads = [threading.Thread(target=run) for _ in range(8)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert most_inside and max(most_inside) == 1

HOLD_LOCK = """
import sys, time
sys.path.insert(0, sys.argv[1])
from services.run_lock import project_lock
with project_lock(sys.argv[2], "improvement"):
    print("locked", flush=True)
    time.sleep(60)
"""

def test_lock_of_a_killed_process_is_free(tmp_path):
    engine = os.path.dirname(os.path.dirname(sys.modules["services.run_lock"].__file__))
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD_LOCK, engine, str(tmp_path)],
        stdout=subprocess.PIPE, text=True
    )

    try:
        assert holder.stdout.readline().strip() == "locked"

        with pytest.raises(ProjectBusyError, match="already working"):
            with project_lock(tmp_path, "analysis"):
                pass
    finally:
        holder.kill()
        holder.wait()
        holder.stdout.close()

    # The holder file stays behind after a kill, but the lock is gone.
    # Windows releases a killed process's locks shortly after it ends.
    for _ in range(50):
        try:
            with project_lock(tmp_path, "analysis"):
                return
        except ProjectBusyError:
            threading.Event().wait(0.1)

    pytest.fail("The lock of the killed process was not released within 5 seconds.")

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
