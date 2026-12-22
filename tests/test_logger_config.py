import logging
import pytest
from core.logger_config import setup_logging

@pytest.fixture(autouse=True)
def restore_root_logger():
    # setup_logging replaces the root logger's handlers (force=True),
    # including pytest's own, so they are put back after each test.
    root = logging.getLogger()
    handlers = root.handlers[:]
    level = root.level

    yield

    for handler in root.handlers[:]:
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()

    root.handlers[:] = handlers
    root.setLevel(level)

def test_logs_go_to_stderr_never_stdout(capsys):
    # stdout carries the MCP protocol to Claude Code; one log line there
    # would break the connection.
    setup_logging({"log_level": "DEBUG"})

    logging.getLogger("sandbox").info("Starting sandbox tests.")

    captured = capsys.readouterr()

    assert captured.out == ""
    assert " - sandbox - INFO - Starting sandbox tests." in captured.err

def test_level_from_config(capsys):
    setup_logging({"log_level": "WARNING"})

    logger = logging.getLogger("analysis")
    logger.info("hidden")
    logger.warning("shown")

    captured = capsys.readouterr()

    assert "hidden" not in captured.err
    assert "shown" in captured.err

def test_setting_up_again_does_not_repeat_lines(capsys):
    setup_logging({"log_level": "INFO"})
    setup_logging({"log_level": "INFO"})

    logging.getLogger("config").info("once")

    assert capsys.readouterr().err.count("once") == 1

def test_unknown_level_is_rejected():
    with pytest.raises(ValueError):
        setup_logging({"log_level": "LOUD"})
