"""``ManagedProcess`` ends what the agent started in process groups of its own, which a group signal does not reach.

Codex starts every MCP server in a group of its own and does not stop it when it is stopped itself, so the server of
an agent that was stopped would run on with nobody to end it.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from contextlib import AbstractAsyncContextManager
from pathlib import Path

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


async def test_a_child_in_a_group_of_its_own_is_ended_with_the_agent(tmp_path: Path) -> None:
    marker = tmp_path / "child.pid"
    code = f"""
import subprocess, time
child = subprocess.Popen(["sleep", "60"], start_new_session=True)
open({str(marker)!r}, "w").write(str(child.pid))
print("ready", flush=True)
time.sleep(60)
"""
    async with _spawn(code, tmp_path) as agent:
        async for _ in agent.lines():
            break
        child = int(marker.read_text())
        assert os.getpgid(child) == child  # outside the agent's group, so a group signal cannot reach it

        await agent.terminate()

    assert await _gone(child)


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
