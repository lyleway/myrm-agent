"""Kill a shell and everything it started.

[INPUT]
- psutil (POS: process tree inspection for shells that share the server's process group)
- utils.os_compat (POS: names the force-kill signal in a way that exists on Windows too)

[OUTPUT]
kill_process_tree: stop a process tree. POSIX sends a polite signal (SIGTERM unless the caller names another), then
kills after a grace period; Windows kills at once.

[POS]
Process-tree reaper for persistent shells. A shell with its own process group is stopped with one group signal;
a shell launched under a native sandbox shares the server's group, which must never be signalled, so its
descendants are stopped one by one. Descendants are listed while the shell is alive so a child that left the group
(``setsid``) is still stopped, and a shell that has already been reaped is never signalled by PID because the
operating system may have given that PID to an unrelated process group. Used by the timeout, cancel and close paths
so none leaves an orphan behind.
Nothing here waits for a worker thread: the tree is listed and watched on the event loop, so a stop still reaches the
shell when the default executor is busy or already shut down, which is how it is while the loop closes. A stop that is
itself cancelled during the grace period kills at once what has not ended, because nobody waits that period out then.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Callable, Sequence
from functools import partial

import psutil

from myrm_agent_harness.utils import os_compat

logger = logging.getLogger(__name__)

# How often a stop looks whether the descendants it signalled have ended.
_POLL_SECONDS = 0.05


def _descendants(pid: int) -> list[psutil.Process]:
    """What ``pid`` started and still has, listed inline: a short read of the process table."""
    try:
        return psutil.Process(pid).children(recursive=True)
    except psutil.Error:
        return []
    except (OSError, SystemError):
        # psutil fails with a plain OSError when the host is out of file descriptors (its Linux scan opens
        # /proc/<pid>/stat of every process) and, on macOS, with SystemError for a process reaped mid-read
        # (giampaolo/psutil#3024). The stop goes on without the descendants rather than not at all.
        logger.warning("process_tree_descendants_unlisted pid=%d", pid, exc_info=True)
        return []


def _signal(process: psutil.Process, sig: signal.Signals) -> None:
    """Send one signal; a process that is already gone, or that we may not signal, is not an error."""
    with contextlib.suppress(psutil.Error):
        process.send_signal(sig)


def _running(process: psutil.Process) -> bool:
    """Whether ``process`` is still there to be killed: a zombie only waits for its parent to collect it."""
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def _kill_each(processes: Sequence[psutil.Process]) -> None:
    for process in processes:
        _signal(process, os_compat.SIGKILL)


def _kill_shell(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        process.kill()


def _kill_group(pgid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGKILL)


async def _reap_survivors(descendants: Sequence[psutil.Process], grace_period: float) -> None:
    """Kill whatever from the pre-signal snapshot is still running once the grace period has passed.

    The kill sits in ``finally``: a stop cancelled during the wait has no grace period left to wait out.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + grace_period
    survivors = [child for child in descendants if _running(child)]
    try:
        while survivors and loop.time() < deadline:
            await asyncio.sleep(_POLL_SECONDS)
            survivors = [child for child in survivors if _running(child)]
    finally:
        _kill_each(survivors)


async def _wait_out(
    process: asyncio.subprocess.Process,
    descendants: Sequence[psutil.Process],
    grace_period: float,
    kill_shell: Callable[[], None],
) -> None:
    """Give the shell the grace period to end after the polite signals, kill it if it does not, then reap its leftovers."""
    try:
        await asyncio.wait_for(process.wait(), timeout=grace_period)
    except TimeoutError:
        kill_shell()
    except asyncio.CancelledError:
        # Only the closing event loop gets here: nobody waits out the grace period then, so what ignored the polite
        # signal is ended now rather than left running.
        kill_shell()
        _kill_each(descendants)
        raise
    await _reap_survivors(descendants, grace_period)


async def _terminate_in_shared_group(
    process: asyncio.subprocess.Process, grace_period: float, terminate_signal: signal.Signals
) -> None:
    """Stop the shell and its descendants without signalling the process group the server itself lives in."""
    # Taken while the shell is alive: once it dies its children re-parent to init and the tree is lost.
    descendants = _descendants(process.pid)
    # Children first: a shell blocked on a foreground command only handles its own SIGTERM after that command ends.
    for child in descendants:
        _signal(child, terminate_signal)
    # The shell may have exited since the snapshot; its descendants still have to be reaped below.
    with contextlib.suppress(ProcessLookupError):
        process.send_signal(terminate_signal)
    await _wait_out(process, descendants, grace_period, partial(_kill_shell, process))


async def _terminate_own_group(
    process: asyncio.subprocess.Process, pgid: int, grace_period: float, terminate_signal: signal.Signals
) -> None:
    """Stop a shell that leads its own group with one group signal, then sweep the descendants that left the group."""
    # A descendant that called setsid is no longer in ``pgid`` and would outlive the group signal.
    descendants = _descendants(process.pid)
    # The group may be gone since the snapshot; the descendants that left it still have to be reaped below.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, terminate_signal)
    for child in descendants:
        _signal(child, terminate_signal)
    await _wait_out(process, descendants, grace_period, partial(_kill_group, pgid))


async def kill_process_tree(
    process: asyncio.subprocess.Process,
    is_windows: bool,
    grace_period: float = 2.0,
    terminate_signal: signal.Signals = signal.SIGTERM,
) -> None:
    """Kill a process and its entire process tree; a process that was already reaped is left alone.

    ``terminate_signal`` is the polite first signal on POSIX: a shell that hangs up on SIGHUP ignores SIGTERM while it
    is interactive. Whatever it leaves running after ``grace_period`` is killed, at once if the stop is cancelled first.
    """
    pid = process.pid
    if pid is None:
        return

    # Reaped means the PID is free for reuse: signalling it (or its group) could hit an unrelated process.
    if process.returncode is not None:
        return

    if is_windows:
        try:
            p = await asyncio.create_subprocess_exec(
                "taskkill",
                "/F",
                "/T",
                "/PID",
                str(pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await p.wait()
        except Exception:
            process.kill()
        return

    try:
        pgid = os.getpgid(pid)
        if pgid == os.getpgid(os.getpid()):
            await _terminate_in_shared_group(process, grace_period, terminate_signal)
        else:
            await _terminate_own_group(process, pgid, grace_period, terminate_signal)
    except (ProcessLookupError, OSError):
        pass
