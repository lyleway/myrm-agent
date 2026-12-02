"""``ManagedProcess`` ends what the agent started in process groups of its own, which a group signal does not reach.

Codex starts every MCP server in a group of its own and does not stop it when it is stopped itself, so the server of
an agent that was stopped would run on with nobody to end it. The stop lists those processes and signals them before
it waits for anything: a thread pool that is busy or closed, or a stop cancelled as it begins, does not keep them
alive. A walk of the process table or a signal to one of them that fails costs those processes, never the agent. A
stop that a closing event loop cancels while it waits out its grace period kills what ignored the SIGTERM, also when
the loop is the one of a host process that then exits. An agent that leaves by itself once its input ends is not
stopped, and what it started and left running is ended when the process is closed, as is what a stopped agent started
after the stop had listed its descendants (an MCP server that Codex starts again while it ignores the SIGTERM).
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


def _agent_code(tmp_path: Path, *, deaf: bool) -> str:
    """The program of an agent that starts a child in a process group of its own and writes both pids to ``pids``.

    A ``deaf`` agent survives a SIGTERM and creates ``termed`` when it gets one; its child ignores it.
    """
    # A signal that is ignored stays ignored in a process started from this one, so the child is deaf as well.
    ignore_sigterm = "signal.signal(signal.SIGTERM, signal.SIG_IGN)" if deaf else ""
    note_sigterm = (
        f"signal.signal(signal.SIGTERM, lambda *_: open({str(tmp_path / 'termed')!r}, 'w').close())" if deaf else ""
    )
    return f"""
import os, signal, subprocess, time
{ignore_sigterm}
child = subprocess.Popen(["sleep", "60"], start_new_session=True)
{note_sigterm}
open({str(tmp_path / "pids")!r}, "w").write(f"{{os.getpid()}} {{child.pid}}")
print("ready", flush=True)
time.sleep(60)
"""


@asynccontextmanager
async def _agent_with_stray(tmp_path: Path, *, deaf: bool = False) -> AsyncIterator[tuple[ManagedProcess, int]]:
    """A running agent (see ``_agent_code``) and the pid of its child in a process group of its own.

    Both are killed on the way out, so a stop that does not reach them leaves nothing sleeping for a minute.
    """
    started: list[psutil.Process] = []
    try:
        async with _spawn(_agent_code(tmp_path, deaf=deaf), tmp_path) as agent:
            async for _ in agent.lines():
                break
            agent_pid, child = (int(pid) for pid in (tmp_path / "pids").read_text().split())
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


async def test_a_stop_cancelled_before_the_loop_runs_it_has_already_signalled_the_agent_and_its_children(
    tmp_path: Path,
) -> None:
    loop = asyncio.get_running_loop()
    async with _agent_with_stray(tmp_path, deaf=True) as (agent, child):
        before = asyncio.all_tasks()
        stopping = asyncio.ensure_future(agent.terminate())
        # Queued behind the step that starts the stop and ahead of the stop's own first turn on the loop: a loop that
        # closes right after a stop was asked for cancels what it finds there.
        loop.call_soon(lambda: [task.cancel() for task in asyncio.all_tasks() - before - {stopping}])
        await asyncio.gather(stopping, return_exceptions=True)
        assert stopping.cancelled()  # the cancellation is passed on, never swallowed

        # The agent ignores the SIGTERM, so only a SIGKILL ends it: the stop had signalled before it was cancelled.
        async with asyncio.timeout(3):
            returncode = await agent.wait()

        assert returncode == -signal.SIGKILL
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


# A server in miniature: a turn task owns the agent, a stop is under way, and ``asyncio.run`` ends under it.
_HOST = """
import asyncio, os, sys
from pathlib import Path

from myrm_agent_harness.toolkits.acp.runtime.process import spawn_managed_process

work, code = Path(sys.argv[1]), sys.argv[2]
agents = []


async def turn():
    async with spawn_managed_process([sys.executable, "-c", code], env=dict(os.environ), cwd=str(work)) as agent:
        agents.append(agent)
        async for _ in agent.lines():
            pass


async def main():
    owner = asyncio.create_task(turn())
    while not agents or not (work / "pids").exists():
        await asyncio.sleep(0.02)
    stop = asyncio.ensure_future(agents[0].terminate())
    while not (work / "termed").exists():  # the SIGTERM is out and the agent does not obey it
        await asyncio.sleep(0.02)
    assert agents[0].returncode is None and not owner.done() and not stop.done()


asyncio.run(main())
"""


async def test_a_host_that_ends_under_a_waiting_stop_leaves_neither_the_agent_nor_its_child(tmp_path: Path) -> None:
    host = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _HOST, str(tmp_path), _agent_code(tmp_path, deaf=True), stderr=asyncio.subprocess.PIPE
    )
    try:
        async with asyncio.timeout(30):
            _, stderr = await host.communicate()
        assert host.returncode == 0, stderr.decode()
        agent, child = (int(pid) for pid in (tmp_path / "pids").read_text().split())

        assert await _gone(agent)
        assert await _gone(child)
    finally:
        if host.returncode is None:
            host.kill()
            await host.wait()
        pids = tmp_path / "pids"
        for pid in pids.read_text().split() if pids.exists() else []:
            with suppress(psutil.Error, ValueError):
                psutil.Process(int(pid)).kill()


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


def _leaving_agent_code(tmp_path: Path, *, deaf: bool) -> str:
    """The program of an agent that starts a child in a process group of its own and leaves when its input ends.

    A ``deaf`` child ignores a SIGTERM; the agent never needs one.
    """
    ignore_sigterm = "signal.signal(signal.SIGTERM, signal.SIG_IGN)" if deaf else ""
    return f"""
import os, signal, subprocess, sys
{ignore_sigterm}
child = subprocess.Popen(["sleep", "60"], start_new_session=True)
open({str(tmp_path / "pids")!r}, "w").write(f"{{os.getpid()}} {{child.pid}}")
print("ready", flush=True)
sys.stdin.read()
"""


@pytest.mark.parametrize("deaf", [False, True], ids=["obeys_sigterm", "ignores_sigterm"])
async def test_what_an_agent_leaves_running_when_it_exits_after_its_input_ends_is_ended_with_the_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deaf: bool
) -> None:
    monkeypatch.setattr(process_module, "_TERMINATE_GRACE_SECONDS", 1.0)
    started: list[psutil.Process] = []
    try:
        async with spawn_managed_process(
            [sys.executable, "-c", _leaving_agent_code(tmp_path, deaf=deaf)],
            env=dict(os.environ),
            cwd=str(tmp_path),
            interactive=True,
        ) as agent:
            async for _ in agent.lines():
                break
            child = int((tmp_path / "pids").read_text().split()[1])
            started = [psutil.Process(child)]
            agent.close_stdin()

            assert await agent.wait() == 0  # it left by itself, and what it started did not leave with it
            assert started[0].is_running()

        assert not agent.killed_by_us
        assert await _gone(child)
    finally:
        for process in started:
            with suppress(psutil.Error):
                process.kill()


def _restarting_agent_code(late: Path) -> str:
    """The program of an agent that ignores a SIGTERM and, when it gets one, starts a child in a group of its own.

    The child stays in the agent's session, as Codex's MCP servers do, and its pid is written to ``late``.
    """
    return f"""
import signal, subprocess, time

def on_sigterm(*_):
    child = subprocess.Popen(["sleep", "60"], process_group=0)
    open({str(late)!r}, "w").write(str(child.pid))

signal.signal(signal.SIGTERM, on_sigterm)
print("ready", flush=True)
while True:
    time.sleep(1)
"""


async def test_what_an_agent_starts_while_it_ignores_the_sigterm_is_ended_with_the_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_module, "_TERMINATE_GRACE_SECONDS", 1.0)
    late = tmp_path / "late.pid"
    try:
        async with _spawn(_restarting_agent_code(late), tmp_path) as agent:
            async for _ in agent.lines():
                break
        # Leaving the context closed the agent: the stop listed no child, the SIGTERM made it start one, and the
        # SIGKILL at the end of the grace period ended the agent only.
        child = int(late.read_text())

        assert agent.killed_by_us
        assert await _gone(child)
    finally:
        if late.exists():
            with suppress(psutil.Error, ValueError):
                psutil.Process(int(late.read_text())).kill()
