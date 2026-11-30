"""The stop of a toolchain step (npm, the CLI's ``--version`` probe) ends what ignored SIGTERM, even when it is cut short."""

from __future__ import annotations

import asyncio
import signal
import sys
import time
from collections.abc import Iterator

import pytest

from myrm_agent_harness.toolkits.acp.toolchains import manager as manager_module
from myrm_agent_harness.toolkits.acp.toolchains.manager import _stop_group
from myrm_agent_harness.utils.os_compat import get_process_group_kwargs
from tests.support.marked_processes import kill_marked, process_alive, wait_until

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="isolated toolchains are POSIX only")

_MARKER = "4741.01"


@pytest.fixture(autouse=True)
def _remove_leftovers() -> Iterator[None]:
    yield
    kill_marked(_MARKER)


async def _stubborn_step() -> asyncio.subprocess.Process:
    """A step in a group of its own, and a command it started: both ignore SIGTERM."""
    process = await asyncio.create_subprocess_exec(
        "sh", "-c", f"trap '' TERM; sleep {_MARKER} & wait", **get_process_group_kwargs()
    )
    await wait_until(lambda: process_alive(_MARKER))
    return process


@pytest.mark.asyncio
async def test_what_ignores_sigterm_is_killed_once_the_grace_period_has_passed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manager_module, "_TERMINATE_GRACE_SECONDS", 0.3)
    process = await _stubborn_step()

    started = time.monotonic()
    await _stop_group(process)

    assert time.monotonic() - started >= 0.3
    assert process.returncode == -signal.SIGKILL
    await wait_until(lambda: not process_alive(_MARKER))


@pytest.mark.asyncio
async def test_a_stop_cancelled_during_the_grace_period_kills_what_ignored_sigterm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(manager_module, "_TERMINATE_GRACE_SECONDS", 30.0)
    process = await _stubborn_step()
    stop = asyncio.create_task(_stop_group(process))
    await asyncio.sleep(0.3)  # SIGTERM went out and was ignored
    assert process.returncode is None and process_alive(_MARKER)

    stop.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stop

    await wait_until(lambda: not process_alive(_MARKER), timeout=5.0)
    assert await asyncio.wait_for(process.wait(), 5.0) == -signal.SIGKILL
