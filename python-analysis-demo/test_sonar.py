from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest
from sonar import run_sonar_scan, get_sonar_issues, get_issue_file_path

def create_response(issues, total):
    response = MagicMock()
    response.json.return_value = {
        "issues": issues,
        "paging": {"total": total}
    }
    return response

def test_issues_collected_from_all_pages():
    first_page = [{"key": str(number)} for number in range(500)]
    second_page = [{"key": "500"}, {"key": "501"}]

    with patch(
        "sonar.requests.get",
        side_effect=[
            create_response(first_page, 502),
            create_response(second_page, 502)
        ]
    ) as mock_get:
        issues = get_sonar_issues("http://localhost:9000", "shop", 10)

    assert len(issues) == 502
    assert mock_get.call_count == 2
    assert mock_get.call_args_list[1].kwargs["params"]["p"] == 2

def test_single_page_request():
    with patch(
        "sonar.requests.get",
        return_value=create_response([{"key": "1"}], 1)
    ) as mock_get:
        issues = get_sonar_issues("http://localhost:9000", "shop", 10)

    assert len(issues) == 1
    assert mock_get.call_count == 1

def test_issue_file_path():
    assert get_issue_file_path(
        {"component": "shop:shop/cart.py"}, "shop"
    ) == "shop/cart.py"

    # A project key may contain ":" itself.
    assert get_issue_file_path(
        {"component": "org:shop:shop/cart.py"}, "org:shop"
    ) == "shop/cart.py"

    assert get_issue_file_path({"component": "other:cart.py"}, "shop") is None

def fake_scanner(task_url="http://localhost:9000/api/ce/task?id=1"):
    # Writes the task file where the command tells the scanner to.
    def run(command, **kwargs):
        metadata_path = Path(command[command.index("--sonar-scanner-metadata-filepath") + 1])
        metadata_path.write_text(f"projectKey=shop\nceTaskUrl={task_url}\n", encoding="utf-8")
        return MagicMock(returncode=0, stderr="")

    return run

def run_scan(sources, tests=None, task_url="http://localhost:9000/api/ce/task?id=1"):
    with (
        patch("sonar.Path.is_file", return_value=True),
        patch("sonar.subprocess.run", side_effect=fake_scanner(task_url)) as mock_run
    ):
        result = run_sonar_scan(sources, "shop", "C:/project", "http://localhost:9000", tests=tests)

    return mock_run.call_args.args[0], result

def test_scan_with_sources_and_tests():
    command, task_url = run_scan(
        ["shop/cart.py", "shop/pricing.py"],
        tests=["tests/test_cart.py"]
    )

    assert task_url == "http://localhost:9000/api/ce/task?id=1"

    assert command[command.index("--sonar-sources") + 1] == "shop/cart.py,shop/pricing.py"
    assert command[command.index("--sonar-tests") + 1] == "tests/test_cart.py"

def test_scan_single_file_unchanged():
    command, _ = run_scan("C:/project/calculator.py")

    assert command[command.index("--sonar-sources") + 1] == "C:/project/calculator.py"
    assert "--sonar-tests" not in command

def test_scanner_files_kept_in_data_folder(data_dir):
    command, _ = run_scan(["shop/cart.py"])

    work_dir = Path(command[command.index("--sonar-working-directory") + 1])

    assert work_dir.is_relative_to(data_dir)
    assert Path(command[command.index("--sonar-scanner-metadata-filepath") + 1]).is_relative_to(data_dir)

@pytest.mark.parametrize("task_url", [
    "http://attacker.example/api/ce/task?id=1",
    "https://localhost:9000/api/ce/task?id=1",
    "http://localhost:9001/api/ce/task?id=1",
])
def test_task_url_on_other_server_rejected(task_url):
    # The token is sent to the task URL, so it must be the configured server.
    with pytest.raises(ValueError, match="does not belong"):
        run_scan(["shop/cart.py"], task_url=task_url)

def test_stale_task_file_not_reused(data_dir):
    stale = data_dir / "scannerwork" / "shop" / "report-task.txt"
    stale.parent.mkdir(parents=True)
    stale.write_text("ceTaskUrl=http://localhost:9000/api/ce/task?id=old\n", encoding="utf-8")

    def scanner_writes_nothing(command, **kwargs):
        return MagicMock(returncode=0, stderr="")

    with (
        patch("sonar.Path.is_file", return_value=True),
        patch("sonar.subprocess.run", side_effect=scanner_writes_nothing),
        pytest.raises(FileNotFoundError)
    ):
        run_sonar_scan(["shop/cart.py"], "shop", "C:/project", "http://localhost:9000")
