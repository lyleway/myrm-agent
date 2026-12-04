"""Commands that are or leave a marked program running, and a read-only lookup of live processes by that marker.

Used by tests that start a process through the product and then check, without signalling anything, whether it is
still there.
"""

from __future__ import annotations

import time

import psutil

# A refused read of a process's command line is tried once more before the process is skipped.
_READ_ATTEMPTS = 2
_READ_RETRY_SECONDS = 0.05


def leave_one_child_command(marker: str, *, lifetime_seconds: int) -> str:
    """A shell command that starts one child carrying ``marker`` in its command line and ends at once.

    Background jobs run on a pseudo-terminal whose hang-up reaches a child started a moment before the job ended, so
    the child ignores SIGHUP the way a daemon started with ``nohup`` does; the ignore is inherited through exec.
    """
    child = f"import time; time.sleep({lifetime_seconds})"
    return (
        'python3 -c "import signal, subprocess; signal.signal(signal.SIGHUP, signal.SIG_IGN); '
        f"subprocess.Popen(['python3', '-c', '{child}', '{marker}'], "
        'stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)"'
    )


def run_for_a_while_command(marker: str, *, lifetime_seconds: int) -> str:
    """A shell command that is itself the marked program: it runs for ``lifetime_seconds`` unless something stops it."""
    return f'python3 -c "import time; time.sleep({lifetime_seconds})" {marker}'


def _live_command_line(proc: psutil.Process) -> list[str]:
    """The command line of a live process; empty for one that has exited, is a zombie or cannot be read.

    On macOS psutil raises a ``SystemError`` (wrapping a refused ``sysctl(KERN_PROCARGS2)`` read) for some processes instead of
    ``AccessDenied``; the read is tried once more, so a process of ours is not missed by a single refusal, and then skipped.
    """
    for _ in range(_READ_ATTEMPTS):
        try:
            if proc.status() == psutil.STATUS_ZOMBIE:
                return []
            return list(proc.cmdline())
        except SystemError:
            time.sleep(_READ_RETRY_SECONDS)
        except (psutil.Error, OSError):
            return []
    return []


def processes_with_marker(marker: str) -> list[int]:
    """Pids of the live (not exited-and-unreaped) processes whose command line contains ``marker``."""
    return [proc.pid for proc in psutil.process_iter() if any(marker in part for part in _live_command_line(proc))]
