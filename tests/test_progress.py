import threading
import time
import pytest
from core.parallel import run_parallel
from core.progress import progress_reporter, report_progress

def test_messages_sent_in_order():
    sent = []

    with progress_reporter(lambda step, message: sent.append((step, message)), heartbeat_seconds=60):
        report_progress("Scanning.")
        report_progress("Testing.")

    assert sent == [(1, "Scanning."), (2, "Testing.")]

def test_no_reporter_is_silent():
    report_progress("Nobody listens.")

def test_heartbeat_repeats_last_step():
    sent = []

    with progress_reporter(lambda step, message: sent.append(message), heartbeat_seconds=0.05):
        report_progress("Waiting for Claude.")
        time.sleep(0.2)

    assert sent[0] == "Waiting for Claude."
    assert any("still working" in message and message.startswith("Waiting for Claude.") for message in sent[1:])

def test_failing_send_never_stops_the_run():
    def broken(step, message):
        raise ConnectionError("client gone")

    with progress_reporter(broken, heartbeat_seconds=60):
        report_progress("Still fine.")

def test_parallel_results_keep_order():
    def slow_square(number):
        time.sleep(0.05 * (5 - number))
        return number * number

    assert run_parallel(slow_square, [1, 2, 3, 4], max_workers=4) == [1, 4, 9, 16]

def test_parallel_runs_at_the_same_time():
    active = []
    peak = []
    lock = threading.Lock()

    def work(item):
        with lock:
            active.append(item)
            peak.append(len(active))
        time.sleep(0.1)
        with lock:
            active.remove(item)

    run_parallel(work, range(6), max_workers=3)

    assert max(peak) == 3

def test_parallel_error_raised():
    def fail_on_two(number):
        if number == 2:
            raise ValueError("two")
        return number

    with pytest.raises(ValueError, match="two"):
        run_parallel(fail_on_two, [1, 2, 3], max_workers=3)

def test_heartbeat_never_checks_for_a_cancelled_call():
    # The check works only in the tool's own thread, not in the heartbeat's.
    threads = []

    with progress_reporter(
        lambda step, message: None, heartbeat_seconds=0.02, check_cancelled=lambda: threads.append(threading.current_thread())
    ):
        report_progress("Waiting for Claude.")
        time.sleep(0.1)

    assert threads == [threading.current_thread()]
