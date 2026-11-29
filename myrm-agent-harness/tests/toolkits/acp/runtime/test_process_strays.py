"""``ManagedProcess`` ends what the agent started in process groups of its own, which a group signal does not reach.

Codex starts every MCP server in a group of its own and does not stop it when it is stopped itself, so the server of
an agent that was stopped would run on with nobody to end it. The stop lists those processes and signals them before
it waits for anything: a thread pool that is busy or closed, or a stop cancelled as it begins, does not keep them
alive. A walk of the process table or a signal to one of them that fails costs those processes, never the agent. A
stop that a closing event loop cancels while it waits out its grace period kills what ignored the SIGTERM.
"""

from __future__ import annotations

import asyncio
import errno
import os
import signal
import sys
import threading
import time
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from pathlib import Path
from unittest.mock import Mock

import psutil
import pytest

from myrm_agent_harness.toolkits.acp.runtime import process as process_module
from myrm_agent_harness.toolkits.acp.runtime.process import ManagedProcess, spawn_managed_process

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")


def _spawn(code: str, tmp_path: Path) -> AbstractAsyncContextManager[ManagedProcess]:
    return spawn_managed_process([sys.executable, "-c", code], env=dict(os.environ), cwd=str(tmp_path))


async def _gone(pid: int) -> bool:
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        await asyncio.sleep(0.05)
    return False


@asynccontextmanager
async def _agent_with_stray(tmp_path: Path, *, deaf: bool = False) -> AsyncIterator[tuple[ManagedProcess, int]]:
    """A running agent and the pid of a child it started in a process group of its own.

    A ``deaf`` agent survives a SIGTERM and creates ``tmp_path / "termed"`` when it gets one; its child ignores it.
    Both are killed on the way out, so a stop that does not reach them leaves nothing sleeping for a minute.
    """
    marker = tmp_path / "pids"
    # A signal that is ignored stays ignored in a process started from this one, so the child is deaf as well.
    ignore_sigterm = "signal.signal(signal.SIGTERM, signal.SIG_IGN)" if deaf else ""
    note_sigterm = (
        f"signal.signal(signal.SIGTERM, lambda *_: open({str(tmp_path / 'termed')!r}, 'w').close())" if deaf else ""
    )
    code = f"""
import os, signal, subprocess, time
{ignore_sigterm}
child = subprocess.Popen(["sleep", "60"], start_new_session=True)
{note_sigterm}
open({str(marker)!r}, "w").write(f"{{os.getpid()}} {{child.pid}}")
print("ready", flush=True)
time.sleep(60)
"""
    started: list[psutil.Process] = []
    try:
        async with _spawn(code, tmp_path) as agent:
            async for _ in agent.lines():
                break
            agent_pid, child = (int(pid) for pid in marker.read_text().split())
            started = [psutil.Process(agent_pid), psutil.Process(child)]
            assert os.getpgid(child) == child  # outside the agent's group, so a group signal cannot reach it
            yield agent, child
    finally:
        for process in started:
            with suppress(psutil.Error):
                process.kill()


async def test_a_child_in_a_group_of_its_own_is_ended_with_the_agent(tmp_path: Path) -> None:
    async with _agent_with_stray(tmp_path) as (agent, child):
        await agent.terminate()

        assert await _gone(child)


@pytest.mark.asyncio(loop_scope="function")  # its own loop: the test swaps the default executor of the loop
async def test_a_stop_is_not_held_up_by_a_default_executor_that_is_busy(tmp_path: Path) -> None:
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
    release = threading.Event()
    async with _agent_with_stray(tmp_path) as (agent, child):
        loop.run_in_executor(None, release.wait)  # the only worker is taken until the test lets it go
        try:
            async with asyncio.timeout(3):
                await agent.terminate()
        finally:
            release.set()

        assert await _gone(child)


@pytest.mark.asyncio(loop_scope="function")  # its own loop: the test closes the default executor of the loop
async def test_a_stop_does_not_need_the_default_executor_to_be_open(tmp_path: Path) -> None:
    executor = ThreadPoolExecutor(max_workers=1)
    asyncio.get_running_loop().set_default_executor(executor)
    async with _agent_with_stray(tmp_path) as (agent, child):
        executor.shutdown()

        await agent.terminate()

        assert await _gone(child)


async def test_a_stop_cancelled_as_it_begins_has_already_signalled_the_agent_and_its_children(tmp_path: Path) -> None:
    loop = asyncio.get_running_loop()
    async with _agent_with_stray(tmp_path) as (agent, child):
        # An eager task runs its first step inside ``ensure_future``. Cancelling the stop right after that is what a
        # loop that shuts down does to a stop that has got no further.
        loop.set_task_factory(asyncio.eager_task_factory)
        try:
            before = asyncio.all_tasks()
            stopping = asyncio.ensure_future(agent.terminate())
        finally:
            loop.set_task_factory(None)
        for task in asyncio.all_tasks() - before - {stopping}:
            task.cancel()
        await asyncio.gather(stopping, return_exceptions=True)
        assert stopping.cancelled()  # the cancellation is passed on, never swallowed

        async with asyncio.timeout(3):
            returncode = await agent.wait()

        # The SIGTERM of the first step or the SIGKILL the cancelled stop adds: the kernel delivers whichever it finds
        # first, and that differs between platforms.
        assert returncode in {-signal.SIGTERM, -signal.SIGKILL}
        assert await _gone(child)


async def test_a_stop_cancelled_in_its_grace_period_ends_what_ignores_the_sigterm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_module, "_TERMINATE_GRACE_SECONDS", 60.0)  # only the cancellation can end the wait
    async with _agent_with_stray(tmp_path, deaf=True) as (agent, child):
        before = asyncio.all_tasks()
        stopping = asyncio.ensure_future(agent.terminate())
        async with asyncio.timeout(10):
            while not (tmp_path / "termed").exists():  # the SIGTERM is out: the stop now waits out its grace period
                await asyncio.sleep(0.02)
        assert agent.returncode is None
        assert psutil.Process(child).is_running()  # neither the agent nor its child obeyed it
        # What a closing event loop does to the stop, with nobody left to wait for the end of the grace period.
        for task in asyncio.all_tasks() - before - {stopping}:
            task.cancel()
        await asyncio.gather(stopping, return_exceptions=True)
        assert stopping.cancelled()  # the cancellation is passed on, never swallowed

        async with asyncio.timeout(3):
            returncode = await agent.wait()

        assert returncode == -signal.SIGKILL
        assert await _gone(child)


@pytest.mark.parametrize("call", ["children", "send_signal"])
@pytest.mark.parametrize(
    "failure",
    [
        OSError(errno.EMFILE, "Too many open files"),  # psutil reads /proc/<pid>/stat of every process on Linux
        SystemError("returned a result with an exception set"),  # psutil on macOS, a process reaped mid-read
        psutil.NoSuchProcess(1),  # the process is gone by the time it is listed or signalled
    ],
    ids=["os_error", "system_error", "no_such_process"],
)
async def test_a_failing_walk_or_signal_costs_the_descendants_and_never_the_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call: str, failure: Exception
) -> None:
    async with _agent_with_stray(tmp_path) as (agent, _):
        with monkeypatch.context() as patched:
            patched.setattr(psutil.Process, call, Mock(side_effect=failure))

            await agent.terminate()

        assert agent.returncode == -signal.SIGTERM


async def test_what_that_child_started_is_ended_too(tmp_path: Path) -> None:
    marker = tmp_path / "grandchild.pid"
    code = f"""
import subprocess, time
subprocess.Popen(["sh", "-c", "sleep 60 & echo $! > {marker}; wait"], start_new_session=True)
print("ready", flush=True)
time.sleep(60)
"""
    async with _spawn(code, tmp_path) as agent:
        async for _ in agent.lines():
            break
        async with asyncio.timeout(10):
            while not marker.exists() or not marker.read_text().strip():
                await asyncio.sleep(0.02)
        grandchild = int(marker.read_text())

        await agent.terminate()

    assert await _gone(grandchild)


async def test_a_child_that_ignores_sigterm_and_holds_the_pipes_neither_delays_the_stop_nor_outlives_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_module, "_TERMINATE_GRACE_SECONDS", 8.0)
    marker = tmp_path / "child.pid"
    deaf = tmp_path / "child.deaf"
    child_code = (
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        f"open({str(deaf)!r}, 'w').close(); time.sleep(60)"
    )
    code = f"""
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", {child_code!r}], start_new_session=True)
open({str(marker)!r}, "w").write(str(child.pid))
print("ready", flush=True)
time.sleep(60)
"""
    async with _spawn(code, tmp_path) as agent:
        async for _ in agent.lines():
            break
        async with asyncio.timeout(10):
            while not deaf.exists():
                await asyncio.sleep(0.02)
        child = int(marker.read_text())

        started = time.monotonic()
        await agent.terminate()
        stopped_in = time.monotonic() - started

    assert stopped_in < 4.0  # the pipes the child holds open are not waited on
    assert await _gone(child)
