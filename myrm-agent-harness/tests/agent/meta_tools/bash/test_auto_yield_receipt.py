"""What the auto-yield receipt says about the lines it leaves out.

A build or test command that ends or outlives its yield window returns the last 50 lines of the job. A job that printed
more says so, and names the log that holds the whole output when it has one.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import cast

import pytest

from myrm_agent_harness.agent.meta_tools.bash._background.job_store import BackgroundJobStore
from myrm_agent_harness.agent.meta_tools.bash._background.registry import get_background_registry
from myrm_agent_harness.agent.meta_tools.bash._background.types import BackgroundProcessInfo
from myrm_agent_harness.agent.meta_tools.bash._executor.auto_yield import build_auto_yield_return, wait_for_yield_window
from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import create_file_read_tool
from myrm_agent_harness.core.context_vars import workspace_root_var
from myrm_agent_harness.toolkits.code_execution.executors.models import AsyncProcessProtocol
from tests.agent.meta_tools.bash.fake_background_proc import FakeOutputPipe, FakeProc, wait_until
from tests.agent.meta_tools.bash.real_stack import SESSION_ID, RealBashStack, StubBin

pytestmark = pytest.mark.usefixtures("jobs")

_SESSION = "receipt-session"


async def _job(jobs: list[FakeProc], pid: int, lines: int, *, finished: bool) -> BackgroundProcessInfo:
    """A job that printed ``line-1`` to ``line-<lines>``: ended when *finished*, otherwise alive and silent."""
    text = ("\n".join(f"line-{i}" for i in range(1, lines + 1)) + "\n").encode()
    proc = FakeProc(pid=pid, stdout=[], stdout_pipe=FakeOutputPipe([text], hold_open=not finished))
    jobs.append(proc)
    registry = get_background_registry()
    await registry.register(cast(AsyncProcessProtocol, proc), command="npm test", session_id=_SESSION)
    entry = registry._entries[pid]
    await wait_until(lambda: entry.stdout_total == lines, what="the lines to be read")
    if finished:
        proc.finish(0)
        assert entry.reader_task is not None
        await asyncio.wait_for(entry.reader_task, timeout=5)
    info = registry.get(pid)
    assert info is not None
    return info


async def _receipt(info: BackgroundProcessInfo) -> str:
    return str((await build_auto_yield_return(info=info, yield_seconds=5))["content"])


def _printed_lines(receipt: str) -> list[str]:
    return re.findall(r"^line-\d+$", receipt, re.MULTILINE)


@pytest.mark.asyncio
async def test_a_job_of_fifty_lines_is_shown_whole_without_a_note(jobs: list[FakeProc], workspace: Path) -> None:
    receipt = await _receipt(await _job(jobs, 75001, 50, finished=True))

    assert _printed_lines(receipt) == [f"line-{i}" for i in range(1, 51)]
    assert "not shown" not in receipt


@pytest.mark.asyncio
async def test_a_finished_job_names_the_log_that_holds_the_lines_its_receipt_leaves_out(
    jobs: list[FakeProc], workspace: Path
) -> None:
    receipt = await _receipt(await _job(jobs, 75002, 120, finished=True))

    assert _printed_lines(receipt) == [f"line-{i}" for i in range(71, 121)]
    named = re.search(r"\[Earlier 70 lines not shown\. Full output: (\S+) \(read it with file_read_tool\)\]", receipt)
    assert named is not None
    assert (workspace / named.group(1)).read_text(encoding="utf-8").splitlines() == [f"line-{i}" for i in range(1, 121)]


@pytest.mark.asyncio
async def test_a_running_job_says_so_in_the_partial_output(jobs: list[FakeProc], workspace: Path) -> None:
    receipt = await _receipt(await _job(jobs, 75003, 120, finished=False))

    assert "still running" in receipt
    assert "Partial output:\n[Earlier 70 lines not shown. Full output: " in receipt


@pytest.mark.asyncio
async def test_a_job_below_the_log_threshold_names_its_log_once_it_has_ended(
    jobs: list[FakeProc], workspace: Path
) -> None:
    receipt = await _receipt(await _job(jobs, 75004, 60, finished=True))

    named = re.search(r"\[Earlier 10 lines not shown\. Full output: (\S+) \(read it with file_read_tool\)\]", receipt)
    assert named is not None
    assert (workspace / named.group(1)).read_text(encoding="utf-8").splitlines() == [f"line-{i}" for i in range(1, 61)]


@pytest.mark.asyncio
async def test_a_job_that_ends_inside_the_yield_window_names_its_log(jobs: list[FakeProc], workspace: Path) -> None:
    registry = get_background_registry()
    running = await _job(jobs, 75006, 60, finished=False)
    waiting = asyncio.create_task(wait_for_yield_window(registry, running.pid, yield_seconds=5))
    await asyncio.sleep(0)

    jobs[-1].finish(0)
    ended = await asyncio.wait_for(waiting, timeout=5)

    assert ended is not None
    assert ended.status == "exited"
    assert "[Earlier 10 lines not shown. Full output: " in await _receipt(ended)


@pytest.mark.asyncio
async def test_without_a_workspace_the_receipt_still_says_lines_are_missing(jobs: list[FakeProc]) -> None:
    receipt = await _receipt(await _job(jobs, 75007, 60, finished=True))

    assert "[Earlier 10 lines not shown.]" in receipt
    assert "Full output" not in receipt


@pytest.mark.asyncio
async def test_a_single_missing_line_is_not_called_lines(jobs: list[FakeProc], workspace: Path) -> None:
    receipt = await _receipt(await _job(jobs, 75005, 51, finished=True))

    assert "[Earlier 1 line not shown. Full output: " in receipt


@pytest.mark.asyncio
@pytest.mark.parametrize("lines", [120, 60], ids=["above-the-log-threshold", "below-the-log-threshold"])
async def test_a_real_build_that_ends_inside_the_yield_window_names_the_log_that_holds_its_lines(
    real_stack: RealBashStack, stub_bin: StubBin, ledger: BackgroundJobStore, lines: int
) -> None:
    stub_bin.add("make", f'i=1\nwhile [ "$i" -le {lines} ]; do echo "line-$i"; i=$((i + 1)); done')
    token = workspace_root_var.set(str(real_stack.workspace))
    try:
        receipt = await real_stack.run("make test")
    finally:
        workspace_root_var.reset(token)

    assert _printed_lines(receipt) == [f"line-{i}" for i in range(lines - 49, lines + 1)]
    named = re.search(
        rf"\[Earlier {lines - 50} lines not shown\. Full output: (\S+) \(read it with file_read_tool\)\]", receipt
    )
    assert named is not None
    log = real_stack.workspace / named.group(1)
    assert log.read_text(encoding="utf-8").splitlines() == [f"line-{i}" for i in range(1, lines + 1)]
    assert [row.vault_log_ref for row in ledger.list_recent(session_id=SESSION_ID)] == [log.name]
    # The receipt says how to read the log: the file read tool opens the very path it names.
    read = await create_file_read_tool().ainvoke({"paths": [named.group(1)]}, config=real_stack.config)
    assert "1|line-1\n" in read
    assert f"{lines}|line-{lines}" in read
