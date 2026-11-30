"""A stop that cannot count on the event loop's help: cancelled during its grace period, or with no worker thread free.

An event loop that closes cancels every task it still has, a stop in its grace period included, after it has shut the
default executor down. Nobody waits the grace period out then and nothing can be handed to a worker thread, so what
ignored the polite signal has to be killed at once, by a stop that needs no thread.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor

import psutil
import pytest

from myrm_agent_harness.toolkits.code_execution.session.process_tree import kill_process_tree
from tests.support.marked_processes import kill_marked, process_alive, wait_until

# Far longer than a test may take: only a stop that does not wait for it can pass.
_LONG_GRACE_S = 30.0
_IN_EITHER_GROUP = pytest.mark.parametrize("own_group", [False, True], ids=["shared-group", "own-group"])


@contextlib.asynccontextmanager
async def _shell(script: str, marker: str, *, own_group: bool) -> AsyncIterator[asyncio.subprocess.Process]:
    """A shell running ``script`` in the server's group or in a group of its own; a failing test's leftovers go."""
    process = await asyncio.create_subprocess_exec("bash", "-c", script, start_new_session=own_group)
    assert (os.getpgid(process.pid) == process.pid) is own_group, "the shell is in the group the case names"
    try:
        await wait_until(lambda: process_alive(marker))
        yield process
    finally:
        kill_marked(marker)
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()


def _stubborn_shell(
    marker: str, *, own_group: bool
) -> contextlib.AbstractAsyncContextManager[asyncio.subprocess.Process]:
    """A shell blocked on a command, both ignoring SIGTERM."""
    return _shell(f"trap '' TERM; sleep {marker}; echo never", marker, own_group=own_group)


@pytest.mark.asyncio
@_IN_EITHER_GROUP
async def test_a_stop_cancelled_during_the_grace_period_kills_what_ignored_the_polite_signal(own_group: bool) -> None:
    marker = f"4731.0{int(own_group)}"
    async with _stubborn_shell(marker, own_group=own_group) as process:
        stop = asyncio.create_task(kill_process_tree(process, is_windows=False, grace_period=_LONG_GRACE_S))
        await asyncio.sleep(0.3)  # the polite signal went out and was ignored
        assert process.returncode is None and process_alive(marker)

        stop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stop

        await wait_until(lambda: not process_alive(marker), timeout=5.0)
        assert await asyncio.wait_for(process.wait(), 5.0) == -signal.SIGKILL


@pytest.mark.asyncio
@_IN_EITHER_GROUP
async def test_a_stop_cancelled_while_it_watches_the_descendants_kills_the_ones_still_running(own_group: bool) -> None:
    """The shell ends on the polite signal and its child ignores it, so the stop is left watching that child alone."""
    marker = f"4731.1{int(own_group)}"
    script = f"bash -c \"trap '' TERM; exec sleep {marker}\" & wait"
    async with _shell(script, marker, own_group=own_group) as process:
        stop = asyncio.create_task(kill_process_tree(process, is_windows=False, grace_period=_LONG_GRACE_S))
        await asyncio.wait_for(process.wait(), 5.0)
        await asyncio.sleep(0.2)
        assert process_alive(marker) and not stop.done()

        stop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stop

        await wait_until(lambda: not process_alive(marker), timeout=5.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("pool", ["busy", "shut-down"])
@_IN_EITHER_GROUP
async def test_a_stop_needs_no_worker_thread(pool: str, own_group: bool) -> None:
    marker = f"4731.2{int(own_group)}"
    executor = ThreadPoolExecutor(max_workers=1)
    asyncio.get_running_loop().set_default_executor(executor)
    release = threading.Event()
    if pool == "busy":
        executor.submit(release.wait)
    else:
        executor.shutdown()
    try:
        async with _stubborn_shell(marker, own_group=own_group) as process:
            async with asyncio.timeout(10.0):
                await kill_process_tree(process, is_windows=False, grace_period=0.3)

            await asyncio.wait_for(process.wait(), 5.0)
            await wait_until(lambda: not process_alive(marker), timeout=5.0)
    finally:
        release.set()
        executor.shutdown(wait=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        OSError(24, "Too many open files"),
        SystemError("returned a result with an exception set"),
        psutil.AccessDenied(pid=1),
        psutil.ZombieProcess(pid=1),
    ],
    ids=["out-of-descriptors", "process-reaped-mid-read", "access-denied", "zombie"],
)
@_IN_EITHER_GROUP
async def test_a_stop_that_cannot_list_the_tree_still_ends_the_shell(
    failure: Exception, own_group: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = f"4731.3{int(own_group)}"

    def unlistable(self: psutil.Process, recursive: bool = False) -> list[psutil.Process]:
        raise failure

    async with _stubborn_shell(marker, own_group=own_group) as process:
        monkeypatch.setattr(psutil.Process, "children", unlistable)

        await kill_process_tree(process, is_windows=False, grace_period=0.3)

        assert await asyncio.wait_for(process.wait(), 5.0) == -signal.SIGKILL
        if own_group:
            await wait_until(
                lambda: not process_alive(marker), timeout=5.0
            )  # the group kill reaches what was not listed
