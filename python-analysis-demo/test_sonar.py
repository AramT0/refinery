from unittest.mock import patch, MagicMock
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

def run_scan(sources, tests=None):
    with (
        patch("sonar.Path.is_file", return_value=True),
        patch("sonar.subprocess.run", return_value=MagicMock(returncode=0, stderr="")) as mock_run
    ):
        run_sonar_scan(sources, "shop", "C:/project", "http://localhost:9000", tests=tests)

    return mock_run.call_args.args[0]

def test_scan_with_sources_and_tests():
    command = run_scan(
        ["shop/cart.py", "shop/pricing.py"],
        tests=["tests/test_cart.py"]
    )

    assert command[command.index("--sonar-sources") + 1] == "shop/cart.py,shop/pricing.py"
    assert command[command.index("--sonar-tests") + 1] == "tests/test_cart.py"

def test_scan_single_file_unchanged():
    command = run_scan("C:/project/calculator.py")

    assert command[command.index("--sonar-sources") + 1] == "C:/project/calculator.py"
    assert "--sonar-tests" not in command
