"""
Runs one command on this computer, without a container.

    python local.py <shell> <command>

Every program that the command started ends with it: on Windows through
a job, elsewhere run.py ends the group. The same happens when this
program's input ends, so nothing goes on when a check is stopped halfway.
"""

import os
import signal
import subprocess
import sys
import threading

# The command goes in a variable: quotes and stars in an argument can
# change on their way to the sh of Windows.
VARIABLE = "REFINERY_COMMAND"
SCRIPT = f'command=${VARIABLE}; unset {VARIABLE}; eval "$command"'

def end_with_this_program():
    """Windows: puts this program and everything it starts in a job, which Windows ends as a whole."""

    import ctypes
    from ctypes import wintypes

    class Limits(ctypes.Structure):
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION; only LimitFlags is used.
        _fields_ = [
            ("times", ctypes.c_int64 * 2), ("LimitFlags", wintypes.DWORD), ("sizes", ctypes.c_size_t * 2),
            ("processes", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("classes", wintypes.DWORD * 2),
            ("counters", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)
        ]

    kill_on_job_close, extended_limits = 0x2000, 9
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    # Never closed here: that happens when this program ends.
    job = kernel.CreateJobObjectW(None, None)
    limits = Limits(LimitFlags=kill_on_job_close)

    if not (
        job
        and kernel.SetInformationJobObject(job, extended_limits, ctypes.byref(limits), ctypes.sizeof(limits))
        and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())
    ):
        raise ctypes.WinError(ctypes.get_last_error())

def wait_for_the_end_of_the_input():
    sys.stdin.buffer.read()

    if os.name != "nt":
        # run.py started this program in a group of its own.
        os.killpg(0, signal.SIGKILL)

    os._exit(1)

def main(shell, command):
    if os.name == "nt":
        end_with_this_program()

    threading.Thread(target=wait_for_the_end_of_the_input, daemon=True).start()
    code = subprocess.Popen(
        [shell, "-c", SCRIPT], stdin=subprocess.DEVNULL, env={**os.environ, VARIABLE: command}
    ).wait()

    # Windows has codes that do not fit, and Unix negative ones for signals.
    os._exit(code if 0 <= code < 2 ** 31 else 1)

if __name__ == "__main__":
    main(*sys.argv[1:])
