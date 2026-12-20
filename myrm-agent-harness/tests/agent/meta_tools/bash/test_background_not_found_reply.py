"""What the model is told when it asks about a pid the registry no longer holds.

The registry drops a finished job a few minutes after it ends and a restart empties it; the ledger keeps one row per
job. So an action on a pid the registry lacks is answered from the asking session's own rows in the ledger, and the
words are decided once, whichever action asked.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Literal, cast
from unittest.mock import patch

import pytest
from langchain_core.runnables import RunnableConfig

from myrm_agent_harness.agent.context_management.infra.evicted import evicted_rel_path
from myrm_agent_harness.agent.meta_tools.bash._background.job_store import (
    BackgroundJobStore,
    reset_background_job_store_for_tests,
)
from myrm_agent_harness.agent.meta_tools.bash._background.registry import get_background_registry
from myrm_agent_harness.agent.meta_tools.bash._tool import process_handlers
from myrm_agent_harness.agent.meta_tools.bash.bash_process_tools import create_bash_process_tool
from myrm_agent_harness.core.context_vars import workspace_root_var
from myrm_agent_harness.toolkits.code_execution.executors.models import AsyncProcessProtocol
from tests.agent.meta_tools.bash.fake_background_proc import FakeOutputPipe, FakeProc, wait_until
from tests.agent.meta_tools.bash.real_stack import SESSION_ID, RealBashStack

pytestmark = pytest.mark.usefixtures("jobs")

_SESSION = "lookup-session"
_KILL = "myrm_agent_harness.agent.meta_tools.bash._background.termination.kill_spawned_group"
_PID_ACTIONS = ("output", "wait", "kill", "write_stdin", "submit_stdin", "close_stdin")
_OUTCOMES = ["finished_with_log", "finished_without_log", "killed", "orphaned", "unknown"]
_STOPPED_OR_DONE = re.compile(r"terminat|stopp|kill|cancel|finish")
_BEYOND_SQLITE = 2**63

_Ended = Literal["exited", "killed", "orphaned"]


class _Counted:
    """The metrics collector a test swaps in: it keeps every counter call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, float, dict[str, object]]] = []

    def counter(self, name: str, value: float, labels: dict[str, object] | None = None) -> None:
        self.calls.append((name, value, dict(labels or {})))

    @property
    def outcomes(self) -> list[object]:
        return [labels["outcome"] for _, _, labels in self.calls]


@pytest.fixture
def counted() -> Iterator[_Counted]:
    collector = _Counted()
    with patch.object(process_handlers, "get_metrics_collector", return_value=collector):
        yield collector


def _plain(pid: int) -> str:
    return f"No background process with pid={pid} in this session."


async def _ask(action: str, pid: int, *, session: str = _SESSION) -> dict[str, object]:
    config: RunnableConfig = {"configurable": {"context": {"session_id": session}}}
    arguments: dict[str, object] = {"action": action, "pid": pid}
    if action == "wait":
        arguments["timeout_seconds"] = 1
    return cast(dict[str, object], await create_bash_process_tool().ainvoke(arguments, config=config))


async def _words(action: str, pid: int) -> str:
    return str((await _ask(action, pid))["content"])


async def _settle_and_forget(pid: int) -> None:
    """Wait for the reader of an ended job to finish what it does at the end, then drop the entry as the reaper does.

    A kill cancels the reader, so that is expected; any other failure of the reader fails the test.
    """
    registry = get_background_registry()
    entry = registry._entries[pid]
    assert entry.reader_task is not None
    done, _ = await asyncio.wait({entry.reader_task}, timeout=5)
    assert done, f"the reader of pid={pid} did not finish"
    if not entry.reader_task.cancelled():
        entry.reader_task.result()
    registry._entries.pop(pid)


async def _register(jobs: list[FakeProc], pid: int, *, stdout: list[bytes], hold_open: bool = False) -> FakeProc:
    pipe = FakeOutputPipe(stdout, hold_open=hold_open)
    proc = FakeProc(pid=pid, stdout=[], stdout_pipe=pipe)
    jobs.append(proc)
    await get_background_registry().register(cast(AsyncProcessProtocol, proc), command="build", session_id=_SESSION)
    return proc


async def _ended_and_forgotten(jobs: list[FakeProc], pid: int, *, lines: int, exit_code: int = 0) -> None:
    """A job of the session that printed ``lines`` lines and ended; the registry no longer holds it."""
    proc = await _register(jobs, pid, stdout=["".join(f"line-{n}\n" for n in range(lines)).encode()] if lines else [])
    proc.finish(exit_code)
    await _settle_and_forget(pid)


def _row(
    ledger: BackgroundJobStore,
    pid: int,
    *,
    session_id: str = _SESSION,
    status: _Ended | None = None,
    exit_code: int | None = 0,
    log: str | None = None,
    started_at: float = 1.0,
) -> None:
    """A ledger row as the registry leaves it: still running unless ``status`` says how it ended."""
    job_id = f"job-{session_id}-{pid}-{started_at}"
    ledger.insert_running(job_id=job_id, pid=pid, session_id=session_id, command="serve", started_at=started_at)
    if status == "orphaned":
        ledger.mark_orphaned(job_id)
    elif status is not None:
        ledger.update_terminal(
            job_id,
            status=status,
            exit_code=exit_code,
            error_category=None,
            completed_at=started_at + 1,
            vault_log_ref=log,
        )


@pytest.mark.asyncio
async def test_without_a_ledger_a_dropped_job_gets_the_plain_answer(jobs: list[FakeProc], counted: _Counted) -> None:
    reset_background_job_store_for_tests()
    await _ended_and_forgotten(jobs, 73001, lines=3)

    assert await _words("output", 73001) == _plain(73001)
    assert await _words("output", 73002) == _plain(73002)
    assert counted.outcomes == ["unknown", "unknown"]


@pytest.mark.asyncio
async def test_a_finished_job_the_registry_dropped_is_answered_with_its_exit_code_and_its_log(
    jobs: list[FakeProc], ledger: BackgroundJobStore, workspace: Path, counted: _Counted
) -> None:
    await _ended_and_forgotten(jobs, 73003, lines=3, exit_code=2)

    result = await _ask("output", 73003)

    record = ledger.list_recent(session_id=_SESSION)[0]
    assert record.vault_log_ref is not None
    log_file = evicted_rel_path(_SESSION, record.vault_log_ref)
    assert result["content"] != _plain(73003)
    assert "finished (exit code 2)" in str(result["content"])
    assert log_file in str(result["content"])
    assert (workspace / log_file).read_text(encoding="utf-8").splitlines() == ["line-0", "line-1", "line-2"]
    assert result["metadata"] == {"pid": 73003, "found": False, "action": "output"}
    assert counted.outcomes == ["finished_with_log"]


@pytest.mark.asyncio
async def test_a_finished_job_that_printed_nothing_says_no_log_was_kept(
    jobs: list[FakeProc], ledger: BackgroundJobStore, workspace: Path, counted: _Counted
) -> None:
    await _ended_and_forgotten(jobs, 73004, lines=0, exit_code=3)

    words = await _words("wait", 73004)

    assert "finished (exit code 3)" in words
    assert "No output log was kept for it." in words
    assert ".context" not in words
    assert counted.outcomes == ["finished_without_log"]


@pytest.mark.asyncio
async def test_a_job_that_was_stopped_is_answered_as_terminated_with_its_log(
    jobs: list[FakeProc], ledger: BackgroundJobStore, workspace: Path, counted: _Counted
) -> None:
    proc = await _register(jobs, 73005, stdout=[b"line-0\n"], hold_open=True)
    entry = get_background_registry()._entries[73005]
    await wait_until(lambda: entry.stdout_total == 1, what="the line to be read")

    with patch(_KILL, side_effect=lambda _pid, sig: proc.finish(-sig)):
        await _ask("kill", 73005)
    await _settle_and_forget(73005)

    words = await _words("output", 73005)

    record = ledger.list_recent(session_id=_SESSION)[0]
    assert record.status == "killed"
    assert record.vault_log_ref is not None
    assert "was terminated before it finished" in words
    assert "pid=73005 finished" not in words
    assert evicted_rel_path(_SESSION, record.vault_log_ref) in words
    assert counted.outcomes == ["killed"]


@pytest.mark.parametrize("status", ["orphaned", None], ids=["recorded-orphaned", "recorded-running"])
@pytest.mark.asyncio
async def test_a_job_the_ledger_cannot_vouch_for_is_answered_as_unknown_never_as_stopped(
    ledger: BackgroundJobStore, counted: _Counted, status: Literal["orphaned"] | None
) -> None:
    _row(ledger, 73006, status=status)

    words = await _words("kill", 73006)

    assert f"the ledger records it as {status or 'running'}" in words
    assert "its result is unknown" in words
    assert _STOPPED_OR_DONE.search(words.lower()) is None
    assert counted.outcomes == ["orphaned"]


@pytest.mark.asyncio
async def test_a_pid_only_another_session_has_run_is_answered_like_a_pid_nobody_has_run(
    ledger: BackgroundJobStore, counted: _Counted, caplog: pytest.LogCaptureFixture
) -> None:
    _row(ledger, 73007, session_id="someone-else", status="exited")

    with caplog.at_level(logging.WARNING, logger=process_handlers.__name__):
        assert await _words("output", 73007) == _plain(73007)
        assert await _words("output", 73008) == _plain(73008)
        # No pid is this large and SQLite cannot hold it: the number is wrong, the ledger is fine.
        assert await _words("output", _BEYOND_SQLITE) == _plain(_BEYOND_SQLITE)

    assert counted.outcomes == ["unknown", "unknown", "unknown"]
    assert [r for r in caplog.records if r.name == process_handlers.__name__] == []


@pytest.mark.asyncio
async def test_a_job_another_session_still_runs_is_not_revealed_by_a_pid_of_the_same_number(
    jobs: list[FakeProc], ledger: BackgroundJobStore, counted: _Counted
) -> None:
    proc = FakeProc(pid=73009, stdout=[], stdout_pipe=FakeOutputPipe([], hold_open=True))
    jobs.append(proc)
    await get_background_registry().register(cast(AsyncProcessProtocol, proc), command="serve", session_id="owner")

    assert await _words("output", 73009) == _plain(73009)
    assert counted.outcomes == ["unknown"]


@pytest.mark.asyncio
async def test_a_reused_pid_is_answered_from_the_newest_row_of_the_session(
    ledger: BackgroundJobStore, counted: _Counted
) -> None:
    _row(ledger, 73010, status="exited", exit_code=1, started_at=1.0)
    _row(ledger, 73010, status="exited", exit_code=0, started_at=2.0)
    _row(ledger, 73010, session_id="someone-else", status="exited", exit_code=9, started_at=3.0)

    words = await _words("output", 73010)

    assert "finished (exit code 0)" in words
    assert "exit code 1" not in words
    assert "exit code 9" not in words


@pytest.mark.asyncio
async def test_a_row_without_an_exit_code_still_says_the_job_finished(
    ledger: BackgroundJobStore, counted: _Counted
) -> None:
    _row(ledger, 73011, status="exited", exit_code=None)

    assert "pid=73011 finished and is no longer listed." in await _words("output", 73011)


@pytest.mark.parametrize("action", _PID_ACTIONS)
@pytest.mark.asyncio
async def test_every_action_gets_its_words_from_the_same_place(
    ledger: BackgroundJobStore, counted: _Counted, action: str
) -> None:
    _row(ledger, 73012, status="exited", exit_code=4, log="output_abc.txt")

    # The reply carries an exit code and a log name, not the output, so it must not tell the wakeup handler the
    # model now holds the result.
    with patch.object(process_handlers, "report_result_read") as reported:
        result = await _ask(action, 73012)

    assert result["content"] == (
        "pid=73012 finished (exit code 4) and is no longer listed. "
        f"Its output is in {evicted_rel_path(_SESSION, 'output_abc.txt')} (read it with file_read_tool)."
    )
    assert result["metadata"] == {"pid": 73012, "found": False, "action": action}
    assert counted.outcomes == ["finished_with_log"]
    reported.assert_not_called()


@pytest.mark.asyncio
async def test_the_counter_takes_five_outcomes_and_carries_nothing_else(
    ledger: BackgroundJobStore, counted: _Counted
) -> None:
    _row(ledger, 73013, status="exited", log="output_a.txt")
    _row(ledger, 73014, status="exited")
    _row(ledger, 73015, status="killed", exit_code=-15)
    _row(ledger, 73016, status="orphaned")
    for pid in range(73013, 73018):
        await _ask("output", pid)

    assert counted.outcomes == _OUTCOMES
    assert {name for name, _, _ in counted.calls} == {"bash_bg_lookup_miss"}
    assert {value for _, value, _ in counted.calls} == {1}
    assert all(set(labels) == {"outcome"} for _, _, labels in counted.calls)


@pytest.mark.asyncio
async def test_a_job_the_registry_holds_is_not_a_miss(
    jobs: list[FakeProc], ledger: BackgroundJobStore, counted: _Counted
) -> None:
    await _register(jobs, 73018, stdout=[b"line-0\n"], hold_open=True)

    result = await _ask("output", 73018)

    assert cast(dict[str, object], result["content"])["status"] == "running"
    assert counted.calls == []


@pytest.mark.asyncio
async def test_a_ledger_that_cannot_be_read_gives_the_plain_answer_and_one_warning(
    ledger: BackgroundJobStore, counted: _Counted, caplog: pytest.LogCaptureFixture
) -> None:
    _row(ledger, 73019, status="exited")

    with (
        patch.object(ledger, "get_by_session_pid", side_effect=sqlite3.OperationalError("database is locked")),
        caplog.at_level(logging.WARNING, logger=process_handlers.__name__),
    ):
        words = await _words("output", 73019)

    assert words == _plain(73019)
    assert [r.getMessage() for r in caplog.records if r.name == process_handlers.__name__] == [
        "Background job ledger lookup failed pid=73019: database is locked"
    ]
    assert counted.outcomes == ["unknown"]


async def _start_real_job(real_stack: RealBashStack, command: str) -> int:
    token = workspace_root_var.set(str(real_stack.workspace))
    try:
        return await real_stack.start_background(command)
    finally:
        workspace_root_var.reset(token)


async def _real_output_reply(real_stack: RealBashStack, pid: int) -> str:
    reply = await real_stack.process_tool.ainvoke({"action": "output", "pid": pid}, config=real_stack.config)
    return str(cast(dict[str, object], reply)["content"])


@pytest.mark.asyncio
async def test_a_real_job_that_ended_and_was_dropped_is_answered_with_its_exit_code_and_its_log(
    real_stack: RealBashStack, ledger: BackgroundJobStore
) -> None:
    pid = await _start_real_job(real_stack, "printf 'one\\ntwo\\n'; exit 3")
    await real_stack.process_tool.ainvoke(
        {"action": "wait", "pid": pid, "timeout_seconds": 10}, config=real_stack.config
    )
    await _settle_and_forget(pid)

    words = await _real_output_reply(real_stack, pid)

    [row] = ledger.list_recent(session_id=SESSION_ID)
    assert row.vault_log_ref is not None
    log_file = evicted_rel_path(SESSION_ID, row.vault_log_ref)
    assert words == (
        f"pid={pid} finished (exit code 3) and is no longer listed. "
        f"Its output is in {log_file} (read it with file_read_tool)."
    )
    assert (real_stack.workspace / log_file).read_text(encoding="utf-8").splitlines() == ["one", "two"]


@pytest.mark.asyncio
async def test_a_real_job_that_was_killed_and_dropped_is_answered_as_terminated_with_its_log(
    real_stack: RealBashStack, ledger: BackgroundJobStore
) -> None:
    pid = await _start_real_job(real_stack, "echo up; sleep 60")
    entry = get_background_registry()._entries[pid]
    await wait_until(lambda: entry.stdout_total == 1, timeout_seconds=10, what="the first line to be read")
    await real_stack.stop_job(pid)
    await _settle_and_forget(pid)

    words = await _real_output_reply(real_stack, pid)

    [row] = ledger.list_recent(session_id=SESSION_ID)
    assert row.status == "killed"
    assert row.vault_log_ref is not None
    log_file = evicted_rel_path(SESSION_ID, row.vault_log_ref)
    assert words.startswith(f"pid={pid} was terminated before it finished")
    assert f"Its output is in {log_file} (read it with file_read_tool)." in words
    assert (real_stack.workspace / log_file).read_text(encoding="utf-8").splitlines() == ["up"]
