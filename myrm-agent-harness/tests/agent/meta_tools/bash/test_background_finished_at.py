"""A job that has ended keeps the time it ran, however late it is read.

The registry used to count a job's uptime up to the moment of each read, ended or not, so the same finished job read a
few seconds later was said to have run a few seconds longer. The reader that settles a job now records when it ended,
and every read of an ended job measures up to that moment.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import cast
from unittest.mock import patch

import pytest

from myrm_agent_harness.agent.meta_tools.bash._background.registry import get_background_registry
from myrm_agent_harness.agent.meta_tools.bash._background.types import BackgroundProcessInfo, FinishListener
from myrm_agent_harness.core.context_vars import workspace_root_var
from myrm_agent_harness.toolkits.code_execution.executors.models import AsyncProcessProtocol
from tests.agent.meta_tools.bash.fake_background_proc import FakeOutputPipe, FakeProc, wait_until
from tests.agent.meta_tools.bash.real_stack import RealBashStack

pytestmark = pytest.mark.usefixtures("jobs")

_NOW = "myrm_agent_harness.agent.meta_tools.bash._background.types.time.time"
_STARTED = 100.0


def _info(*, status: str, finished_at: float | None = None) -> BackgroundProcessInfo:
    return BackgroundProcessInfo(
        job_id="job",
        pid=1,
        command="sleep 1",
        session_id="session",
        started_at=_STARTED,
        status=status,
        finished_at=finished_at,
    )


@pytest.mark.parametrize("read_at", [103.5, 160.0, 9999.0], ids=["at-the-end", "a-minute-later", "much-later"])
def test_an_ended_job_measures_up_to_when_it_ended_not_up_to_when_it_is_read(read_at: float) -> None:
    info = _info(status="exited", finished_at=103.5)

    with patch(_NOW, return_value=read_at):
        assert info.uptime_seconds == 3.5
        assert info.to_dict()["uptime_seconds"] == 3.5


def test_a_running_job_measures_up_to_the_read() -> None:
    info = _info(status="running")

    with patch(_NOW, return_value=107.0):
        assert info.uptime_seconds == 7.0


def test_a_job_marked_ended_whose_end_is_not_recorded_yet_measures_up_to_the_read() -> None:
    """``kill`` marks a job killed before its reader settles it; until then there is no end to measure up to."""
    info = _info(status="killed")

    with patch(_NOW, return_value=104.0):
        assert info.uptime_seconds == 4.0


def test_a_clock_that_went_back_gives_no_negative_uptime() -> None:
    assert _info(status="exited", finished_at=90.0).uptime_seconds == 0.0


async def _register(
    jobs: list[FakeProc], pid: int, *, hold_open: bool = False, finish_listener: FinishListener | None = None
) -> FakeProc:
    proc = FakeProc(pid=pid, stdout=[], stdout_pipe=FakeOutputPipe([b"line\n"], hold_open=hold_open))
    jobs.append(proc)
    await get_background_registry().register(
        cast(AsyncProcessProtocol, proc), command="build", session_id="finished-at", finish_listener=finish_listener
    )
    return proc


@pytest.mark.asyncio
async def test_the_finish_listener_already_sees_when_the_job_ended(jobs: list[FakeProc]) -> None:
    seen: list[BackgroundProcessInfo] = []

    async def listener(info: BackgroundProcessInfo) -> None:
        seen.append(info)

    proc = await _register(jobs, 74001, finish_listener=listener)
    proc.finish(0)
    await wait_until(lambda: bool(seen), what="the finish listener")

    assert seen[0].status == "exited"
    assert seen[0].finished_at is not None
    assert seen[0].finished_at >= seen[0].started_at


@pytest.mark.asyncio
async def test_a_reader_stopped_while_the_job_still_runs_records_no_end(jobs: list[FakeProc]) -> None:
    await _register(jobs, 74002, hold_open=True)
    entry = get_background_registry()._entries[74002]
    assert entry.reader_task is not None
    # A task cancelled before its first step never enters the reader: wait until it is reading.
    await wait_until(lambda: entry.stdout_total == 1, what="the reader to take the first line")

    entry.reader_task.cancel()
    done, _ = await asyncio.wait({entry.reader_task}, timeout=5)
    info = get_background_registry().get(74002)

    assert done
    assert info is not None
    assert (info.status, info.finished_at) == ("running", None)


@pytest.fixture
def stack(shared_real_stack: RealBashStack) -> Iterator[RealBashStack]:
    """The shared real stack, with the workspace a job's log goes into bound for the test."""
    token = workspace_root_var.set(str(shared_real_stack.workspace))
    yield shared_real_stack
    workspace_root_var.reset(token)


async def _listed(stack: RealBashStack, pid: int) -> dict[str, object]:
    """The row ``list`` shows for job ``pid``: what the model reads."""
    reply = cast(dict[str, object], await stack.process_tool.ainvoke({"action": "list"}, config=stack.config))
    rows = cast(dict[str, list[dict[str, object]]], reply["content"])["processes"]
    return next(row for row in rows if row["pid"] == pid)


@pytest.mark.asyncio
async def test_a_job_that_exited_is_listed_with_the_time_it_ran_whenever_it_is_read(stack: RealBashStack) -> None:
    pid = await stack.start_background("echo hello; exit 3")
    await stack.process_tool.ainvoke({"action": "wait", "pid": pid, "timeout_seconds": 10}, config=stack.config)

    first = await _listed(stack, pid)
    await asyncio.sleep(0.3)
    second = await _listed(stack, pid)

    assert first["status"] == "exited"
    assert first["uptime_seconds"] == second["uptime_seconds"]
    info = get_background_registry().get(pid)
    assert info is not None
    assert info.finished_at is not None
    assert first["uptime_seconds"] == round(info.finished_at - info.started_at, 2)


@pytest.mark.asyncio
async def test_a_job_that_was_killed_is_listed_with_the_time_it_ran_whenever_it_is_read(stack: RealBashStack) -> None:
    pid = await stack.start_background("sleep 60")
    entry = get_background_registry()._entries[pid]
    await stack.stop_job(pid)
    assert entry.reader_task is not None
    done, _ = await asyncio.wait({entry.reader_task}, timeout=10)
    assert done, "the reader of the killed job did not finish"

    first = await _listed(stack, pid)
    await asyncio.sleep(0.3)
    second = await _listed(stack, pid)

    assert first["status"] == "killed"
    assert first["uptime_seconds"] == second["uptime_seconds"]
    assert entry.info.finished_at is not None


@pytest.mark.asyncio
async def test_a_running_job_is_listed_with_an_uptime_that_keeps_growing(stack: RealBashStack) -> None:
    pid = await stack.start_background("sleep 60")
    try:
        first = await _listed(stack, pid)
        await asyncio.sleep(0.3)
        second = await _listed(stack, pid)
        info = get_background_registry().get(pid)
    finally:
        await stack.stop_job(pid)

    assert info is not None
    assert info.finished_at is None
    assert first["status"] == second["status"] == "running"
    assert cast(float, second["uptime_seconds"]) > cast(float, first["uptime_seconds"])
