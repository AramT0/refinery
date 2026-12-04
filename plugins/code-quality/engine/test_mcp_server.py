from unittest.mock import patch
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp_server import analyze_code, improve_code, apply_approved_code


def test_analyze_code_success(tmp_path):
    source_file = tmp_path / "example.py"

    source_file.write_text(
        "def add(a, b):\n    return a + b\n",
        encoding="utf-8"
    )

    project_key = "mcp-analysis-test"
    project_root = str(tmp_path.resolve())

    properties = {}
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
        patch(
            "mcp_server.get_sonar_properties",
            return_value=properties
        ),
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
            properties,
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

def test_improve_code_existing_tests(tmp_path):
    source_file = tmp_path / "example.py"
    test_file = tmp_path / "test_example.py"

    source_file.write_text(
        "def add(a, b):\n    return a + b\n",
        encoding="utf-8"
    )

    test_file.write_text(
        "from example import add\n\n"
        "def test_add():\n"
        "    assert add(2, 3) == 5\n",
        encoding="utf-8"
    )

    project_key = "mcp-improvement-test"
    project_root = str(tmp_path.resolve())

    expected_result = {
        "status": "completed",
        "initial_score": 98,
        "final_score": 100,
        "passed": True
    }

    with patch(
        "mcp_server.improve_file",
        return_value=expected_result
    ) as mock_main:

        result = improve_code(
            source_file_path=str(source_file),
            project_key=project_key,
            project_root=project_root,
            test_file_path=str(test_file)
        )

        assert result == expected_result

        mock_main.assert_called_once_with(
            source_file_path=str(source_file.resolve()),
            project_key=project_key,
            project_root=project_root,
            test_file_path=str(test_file.resolve())
        )

def test_improve_code_generated_tests(tmp_path):
    source_file = tmp_path / "example.py"

    source_file.write_text(
        "def add(a, b):\n    return a + b\n",
        encoding="utf-8"
    )

    project_key = "mcp-generated-tests"
    project_root = str(tmp_path.resolve())

    expected_result = {
        "status": "review_required",
        "test_origin": "generated"
    }

    with patch(
        "mcp_server.improve_file",
        return_value=expected_result
    ) as mock_main:

        result = improve_code(
            source_file_path=str(source_file),
            project_key=project_key,
            project_root=project_root
        )

        assert result == expected_result

        mock_main.assert_called_once_with(
            source_file_path=str(source_file.resolve()),
            project_key=project_key,
            project_root=project_root,
            test_file_path=None
        )

def test_apply_approved_code_success(tmp_path):
    original_code = (
        "def add(a, b):\n"
        "    unused = 10\n"
        "    return a + b\n"
    )

    proposed_code = (
        "def add(a, b):\n"
        "    return a + b\n"
    )

    generated_tests = (
        "from example import add\n\n"
        "def test_add():\n"
        "    assert add(2, 3) == 5\n"
    )

    source_file = tmp_path / "example.py"
    source_file.write_text(original_code, encoding="utf-8")

    original_code_hash = "mock-original-hash"

    project_key = "mcp-approval-test"
    project_root = str(tmp_path.resolve())

    expected_result = {
        "status": "completed",
        "applied": True,
        "initial_score": 98,
        "final_score": 100,
        "passed": True
    }

    with patch(
        "mcp_server.apply_code",
        return_value=expected_result
    ) as mock_apply:

        result = apply_approved_code(
            proposed_code=proposed_code,
            generated_tests=generated_tests,
            original_code_hash=original_code_hash,
            source_file_path=str(source_file),
            project_key=project_key,
            project_root=project_root,
            review_id="rid"
        )

        assert result == expected_result

        mock_apply.assert_called_once_with(
            proposed_code=proposed_code,
            generated_tests=generated_tests,
            original_code_hash=original_code_hash,
            source_file_path=str(source_file.resolve()),
            project_key=project_key,
            project_root=project_root,
            review_id="rid"
        )

def test_analyze_project_success(tmp_path):
    from mcp_server import analyze_project

    project_root = str(tmp_path.resolve())
    expected_report = {"project_score": 100, "passed": True}

    with (
        patch("mcp_server.get_config", return_value={}),
        patch("mcp_server.get_sonar_properties", return_value={}),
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
        {},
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
        "mcp-project-improvement"
    )

def test_apply_approved_changes_tool(tmp_path):
    from mcp_server import apply_approved_changes

    changes = [{"path": "shop/cart.py", "proposed_code": "x = 1\n", "original_hash": "abc"}]
    generated_tests = [{"path": "tests_generated/test_shop_cart.py", "code": "def test_x():\n    pass\n"}]

    with patch(
        "mcp_server.apply_changes",
        return_value={"status": "completed"}
    ) as mock_apply:
        result = apply_approved_changes(
            changes=changes,
            generated_tests=generated_tests,
            project_key="mcp-project-approval",
            project_root=str(tmp_path.resolve()),
            review_id="rid"
        )

    assert result == {"status": "completed"}

    mock_apply.assert_called_once_with(
        changes=changes,
        generated_tests=generated_tests,
        project_key="mcp-project-approval",
        project_root=str(tmp_path.resolve()),
        review_id="rid"
    )

def test_apply_approved_changes_invalid_key(tmp_path):
    from mcp_server import apply_approved_changes

    with (
        patch("mcp_server.apply_changes") as mock_apply,
        pytest.raises(ToolError)
    ):
        apply_approved_changes(
            changes=[],
            generated_tests=[],
            project_key="bad key!",
            project_root=str(tmp_path.resolve()),
            review_id="rid"
        )

    mock_apply.assert_not_called()

def test_check_setup_tool():
    from mcp_server import check_setup

    with patch("mcp_server.run_setup_check", return_value={"ready": True}) as mock_check:
        assert check_setup(include_claude_sign_in=False) == {"ready": True}

    mock_check.assert_called_once_with(False)

def test_tools_report_missing_token(tmp_path, monkeypatch):
    from mcp_server import analyze_project
    from config import SetupError

    monkeypatch.delenv("SONAR_TOKEN", raising=False)
    monkeypatch.setattr("config.get_env_files", lambda: [])

    with pytest.raises(ToolError, match="SONAR_TOKEN is not configured"):
        analyze_project(project_root=str(tmp_path.resolve()), project_key="shop")

def test_backup_tools(tmp_path):
    from mcp_server import list_backups, restore_backup

    with patch("mcp_server.find_backups", return_value=[]) as mock_list:
        assert list_backups(project_key="shop") == {"project_key": "shop", "backups": []}

    mock_list.assert_called_once_with("shop")

    with patch("mcp_server.restore_from_backup", return_value={"status": "restored"}) as mock_restore:
        assert restore_backup(project_root=str(tmp_path.resolve()), project_key="shop", backup_id="score_80.x") == {"status": "restored"}

    mock_restore.assert_called_once_with(str(tmp_path.resolve()), "shop", "score_80.x")


def test_unexpected_errors_stay_generic(tmp_path):
    # Only errors meant for the user keep their message; a crash does not
    # pass internal details on to the client.
    from mcp_server import analyze_project

    with (
        patch("mcp_server.run_project_analysis", side_effect=KeyError("internal detail")),
        pytest.raises(KeyError)
    ):
        analyze_project(project_root=str(tmp_path.resolve()), project_key="shop")
