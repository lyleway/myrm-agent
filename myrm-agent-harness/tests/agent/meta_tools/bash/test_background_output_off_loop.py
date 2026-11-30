"""A read of a background job's output masks its window in a worker thread, so the event loop keeps serving every chat.

Masking a window of 64 KiB costs a tenth of a second to half a second of CPU. On the loop that is how long every other
chat of the server waits for each read of a job's output; in a worker thread the loop keeps turning.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Sequence
from typing import cast

import pytest

import myrm_agent_harness.agent.meta_tools.bash._background.output_window as window_module
from myrm_agent_harness.agent.meta_tools.bash._background.registry import get_background_registry
from myrm_agent_harness.agent.meta_tools.bash._background.types import BackgroundProcessInfo
from myrm_agent_harness.agent.meta_tools.bash._executor.auto_yield import build_auto_yield_return
from myrm_agent_harness.agent.meta_tools.bash._tool.process_handlers import handle_output, handle_wait
from myrm_agent_harness.toolkits.code_execution.executors.models import AsyncProcessProtocol
from tests.agent.meta_tools.bash.fake_background_proc import FakeProc, wait_until

pytestmark = pytest.mark.usefixtures("jobs")

_SESSION = "off-loop-session"
_PRINTED = [f"line-{i}" for i in range(1, 6)]


async def _finished_job(jobs: list[FakeProc], pid: int) -> BackgroundProcessInfo:
    """A job that printed five lines and ended."""
    proc = FakeProc(pid=pid, stdout=[("\n".join(_PRINTED) + "\n").encode()])
    jobs.append(proc)
    registry = get_background_registry()
    await registry.register(cast(AsyncProcessProtocol, proc), command="print-lines", session_id=_SESSION)
    proc.finish(0)
    await wait_until(
        lambda: (info := registry.get(pid)) is not None and info.status != "running", what="the job to settle"
    )
    info = registry.get(pid)
    assert info is not None
    return info


@pytest.fixture
def masking_threads(monkeypatch: pytest.MonkeyPatch) -> set[int]:
    """The threads that mask a window while a test runs."""
    threads: set[int] = set()
    original = window_module.redact_window

    def recording(lines: Sequence[str]) -> list[str]:
        threads.add(threading.get_ident())
        return original(lines)

    monkeypatch.setattr(window_module, "redact_window", recording)
    return threads


def _assert_masked_off_the_loop_thread(threads: set[int]) -> None:
    assert threads, "no window was masked"
    assert threading.get_ident() not in threads, "the window was masked on the event loop's thread"


@pytest.mark.asyncio
async def test_read_output_masks_the_window_in_a_worker_thread(jobs: list[FakeProc], masking_threads: set[int]) -> None:
    await _finished_job(jobs, 76001)

    read = await get_background_registry().read_output(76001, max_lines=10)

    _assert_masked_off_the_loop_thread(masking_threads)
    assert read["stdout"] == _PRINTED


@pytest.mark.asyncio
async def test_the_output_action_masks_the_window_in_a_worker_thread(
    jobs: list[FakeProc], masking_threads: set[int]
) -> None:
    await _finished_job(jobs, 76002)

    result = await handle_output(_SESSION, 76002, 10)

    _assert_masked_off_the_loop_thread(masking_threads)
    assert cast(dict[str, object], result["content"])["stdout"] == _PRINTED


@pytest.mark.asyncio
async def test_the_wait_action_masks_the_window_in_a_worker_thread(
    jobs: list[FakeProc], masking_threads: set[int]
) -> None:
    await _finished_job(jobs, 76003)

    result = await handle_wait(_SESSION, 76003, 5)

    _assert_masked_off_the_loop_thread(masking_threads)
    assert cast(dict[str, object], result["content"])["stdout"] == _PRINTED


@pytest.mark.asyncio
async def test_the_auto_yield_receipt_masks_the_window_in_a_worker_thread(
    jobs: list[FakeProc], masking_threads: set[int]
) -> None:
    info = await _finished_job(jobs, 76004)

    receipt = await build_auto_yield_return(info=info, yield_seconds=5)

    _assert_masked_off_the_loop_thread(masking_threads)
    assert "\n".join(_PRINTED) in str(receipt["content"])


@pytest.mark.asyncio
async def test_the_loop_keeps_turning_while_a_read_masks(jobs: list[FakeProc], monkeypatch: pytest.MonkeyPatch) -> None:
    """A read whose masking takes 0.6 s (two streams) leaves the loop free: a ticker on it keeps ticking."""
    await _finished_job(jobs, 76005)
    original = window_module.redact_window

    def slow(lines: Sequence[str]) -> list[str]:
        time.sleep(0.3)
        return original(lines)

    monkeypatch.setattr(window_module, "redact_window", slow)
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker = asyncio.create_task(tick())
    try:
        await get_background_registry().read_output(76005, max_lines=10)
    finally:
        ticker.cancel()

    assert ticks >= 10, f"the loop ticked {ticks} times during a read that took 0.6 s"


@pytest.mark.asyncio
async def test_reads_of_one_job_that_overlap_all_see_its_lines(jobs: list[FakeProc]) -> None:
    await _finished_job(jobs, 76006)
    registry = get_background_registry()

    reads = await asyncio.gather(*(registry.read_output(76006, max_lines=10) for _ in range(4)))

    assert [read["stdout"] for read in reads] == [_PRINTED] * 4
    assert registry.get_output(76006, max_lines=10)["stdout"] == _PRINTED
