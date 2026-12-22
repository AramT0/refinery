"""
Progress messages for long tool calls.

Claude Code aborts an MCP tool call after 30 minutes without any answer
or progress notification. A project run can take longer, so the
workflows report their steps, and a heartbeat repeats the last step
every few minutes while a long step (an LLM call, a SonarQube scan)
is still running.

Workflows call report_progress(message); it does nothing when no
reporter is active, e.g. in unit tests.
"""

import contextvars
import logging
import threading
import time
from contextlib import contextmanager

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 300

_reporter = contextvars.ContextVar("progress_reporter", default=None)

def report_progress(message):
    logger.info("Progress: %s", message)

    reporter = _reporter.get()

    if reporter is not None:
        # Between two steps is a safe moment to stop: a step that writes
        # files undoes them when it is interrupted.
        reporter.check_cancelled()
        reporter.send(message)

class ProgressReporter:
    def __init__(self, send_function, check_cancelled):
        self.send_function = send_function
        self.check_cancelled = check_cancelled
        self.lock = threading.Lock()
        self.step = 0
        self.last_message = "Started."
        self.started = time.monotonic()

    def send(self, message):
        with self.lock:
            self.step += 1
            self.last_message = message
            step = self.step

        try:
            self.send_function(step, message)
        except Exception:
            # Progress is best effort; it must never stop the run.
            logger.debug("Progress notification could not be sent.", exc_info=True)

    def heartbeat(self):
        minutes = int((time.monotonic() - self.started) // 60)
        self.send(f"{self.last_message} (still working, {minutes} min elapsed)")

@contextmanager
def progress_reporter(send_function, heartbeat_seconds=HEARTBEAT_SECONDS, check_cancelled=lambda: None):
    """
    send_function(step, message) delivers one progress notification.
    check_cancelled raises when the user stopped the tool call; it is
    called at every step, in the thread that reports it.
    """

    reporter = ProgressReporter(send_function, check_cancelled)
    token = _reporter.set(reporter)
    stopped = threading.Event()

    def beat():
        while not stopped.wait(heartbeat_seconds):
            reporter.heartbeat()

    heartbeat_thread = threading.Thread(target=beat, name="progress-heartbeat", daemon=True)
    heartbeat_thread.start()

    try:
        yield reporter
    finally:
        stopped.set()
        heartbeat_thread.join(timeout=5)
        _reporter.reset(token)
