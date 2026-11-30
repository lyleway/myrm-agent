"""One shell per run identity, however many commands of the run arrive together.

The parallel sub-agents of a run share its shell. These tests drive the registry the local executor keeps, with real
shells: commands that arrive together start one shell, a caller that checks a shell another command is running
gets it at once, neither waiting for that command nor restarting its shell, and a shell the registry drops is closed,
so a command that waited on it runs once, on the shell that replaced it. A shell replaced because its grants only grew
finishes the command that runs in it and closes behind it; one that lost a directory is closed with its command, and
closing the executor ends either. A request stopped while its first shell starts leaves no shell behind: the registry
keeps a session only once it has started, so nothing else would close it.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.types import AccessRoot
from myrm_agent_harness.toolkits.code_execution.config import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.local import _bash_sessions
from myrm_agent_harness.toolkits.code_execution.executors.local.executor import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionContext, ExecutionResult
from myrm_agent_harness.toolkits.code_execution.session import LocalPersistentSession
from myrm_agent_harness.toolkits.code_execution.session.command_stream import SESSION_CLOSED_BEFORE_START
from myrm_agent_harness.toolkits.code_execution.session.models import SessionExecutionResult
from tests.support.marked_processes import wait_until
from tests.toolkits.code_execution._session_helpers import hold_command, make_config

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="drives a real bash shell")

_SETTLE_S = 10
# A variable the shell is started with: which shell a command ran in is the value it prints.
_SHELL_MARK = "MYRM_TEST_SHELL"


@pytest.fixture
async def executor(tmp_path: Path) -> AsyncIterator[LocalExecutor]:
    local = LocalExecutor(ExecutionConfig(), workspace_path=str(tmp_path))
    try:
        yield local
    finally:
        await local.close()


def _context(session_id: str) -> ExecutionContext:
    return ExecutionContext(code="true", session_id=session_id)


@dataclass(frozen=True)
class _BusyShell:
    context: ExecutionContext
    session: LocalPersistentSession
    gate: Path
    running: asyncio.Task[SessionExecutionResult]


async def _busy_shell(executor: LocalExecutor, tmp_path: Path) -> _BusyShell:
    """A shell that is running a command which holds it until the test creates ``gate``."""
    context = _context("busy")
    session = await executor._get_or_create_bash_session(context, executor._build_bash_env(None))
    started, gate = tmp_path / "started", tmp_path / "gate"
    running = asyncio.create_task(session.execute(hold_command(started, gate)))
    await wait_until(started.exists)
    return _BusyShell(context, session, gate, running)


async def test_commands_that_arrive_together_start_one_shell(
    executor: LocalExecutor, monkeypatch: pytest.MonkeyPatch
) -> None:
    spawned: list[int] = []
    create_process = LocalPersistentSession._create_process

    async def counting(self: LocalPersistentSession) -> asyncio.subprocess.Process:
        process = await create_process(self)
        spawned.append(process.pid)
        return process

    monkeypatch.setattr(LocalPersistentSession, "_create_process", counting)

    env = executor._build_bash_env(None)
    sessions = await asyncio.gather(*(executor._get_or_create_bash_session(_context("shared"), env) for _ in range(4)))

    assert len({id(session) for session in sessions}) == 1
    assert len(spawned) == 1
    assert len(executor._bash_sessions) == 1


async def test_a_caller_that_checks_a_busy_shell_neither_waits_for_its_command_nor_restarts_it(
    executor: LocalExecutor, tmp_path: Path
) -> None:
    busy = await _busy_shell(executor, tmp_path)
    assert busy.session.process is not None
    pid = busy.session.process.pid

    async with asyncio.timeout(_SETTLE_S):
        checked = await executor._get_or_create_bash_session(busy.context, executor._build_bash_env(None))

    assert checked is busy.session
    assert not busy.running.done(), "the check came back while the command was still running"
    assert busy.session.process is not None and busy.session.process.pid == pid, "the shell was not restarted"

    busy.gate.touch()
    async with asyncio.timeout(_SETTLE_S):
        result = await busy.running
    assert result.success and result.stdout == "released", "the command that was running was not interrupted"


async def test_a_shell_that_is_no_longer_alive_is_closed_when_its_replacement_is_started(
    executor: LocalExecutor,
) -> None:
    context, env = _context("dead"), executor._build_bash_env(None)
    dead = await executor._get_or_create_bash_session(context, env)
    assert dead.process is not None
    dead.process.kill()
    await dead.process.wait()

    try:
        replacement = await executor._get_or_create_bash_session(context, env)

        assert replacement is not dead
        refused = await dead.execute("echo orphan")
        assert refused.error == SESSION_CLOSED_BEFORE_START, "the dropped shell was not closed, so a command revived it"
    finally:
        await dead.close()


async def test_a_shell_that_fails_its_health_check_is_closed_when_its_replacement_is_started(
    executor: LocalExecutor, monkeypatch: pytest.MonkeyPatch
) -> None:
    context, env = _context("sick"), executor._build_bash_env(None)
    sick = await executor._get_or_create_bash_session(context, env)

    async def failing_probe() -> bool:
        return False

    monkeypatch.setattr(sick, "check_health", failing_probe)
    try:
        replacement = await executor._get_or_create_bash_session(context, env)

        assert replacement is not sick
        assert len(executor._bash_sessions) == 1
        refused = await sick.execute("echo orphan")
        assert refused.error == SESSION_CLOSED_BEFORE_START, "the dropped shell was not closed, so a command revived it"
    finally:
        await sick.close()


@dataclass
class _GrantSwap:
    """A shell that runs a held command with another command queued behind it, while the run's grants can change."""

    executor: LocalExecutor
    context: ExecutionContext
    old: LocalPersistentSession
    gate: Path
    running: asyncio.Task[SessionExecutionResult]
    queued: asyncio.Task[ExecutionResult]
    granted: list[tuple[AccessRoot, ...]]
    first: Path
    second: Path

    async def change_to(self, *roots: Path) -> LocalPersistentSession:
        """The run's grants become ``roots``; the shell the registry hands out next reports itself as ``new``."""
        self.granted[0] = tuple(AccessRoot(path=str(root)) for root in roots)
        return await self.executor._get_or_create_bash_session(
            self.context, {**self.executor._build_bash_env(None), _SHELL_MARK: "new"}
        )


async def _busy_under_first_grant(
    executor: LocalExecutor, tmp_path: Path, outside_tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> _GrantSwap:
    """The run's shell opens under one granted directory and runs a command that holds it, with one queued behind."""
    first, second = outside_tmp_path / "first", outside_tmp_path / "second"
    first.mkdir()
    second.mkdir()
    granted: list[tuple[AccessRoot, ...]] = [(AccessRoot(path=str(first)),)]
    monkeypatch.setattr(_bash_sessions, "shell_grants", lambda work_dir: granted[0])
    context = ExecutionContext(
        code=f"echo ${_SHELL_MARK}",
        work_dir=str(tmp_path),
        workspace_root=str(tmp_path),
        session_id="replaced",
        timeout=30,
    )
    old = await executor._get_or_create_bash_session(context, {**executor._build_bash_env(None), _SHELL_MARK: "old"})
    started, gate = tmp_path / "started", tmp_path / "gate"
    running = asyncio.create_task(old.execute(hold_command(started, gate)))
    await wait_until(started.exists)
    queued = asyncio.create_task(executor.execute_bash(context))
    await wait_until(lambda: old._commands_waiting == 1)
    return _GrantSwap(executor, context, old, gate, running, queued, granted, first, second)


async def test_a_command_queued_on_a_shell_that_was_replaced_runs_on_the_shell_that_replaced_it(
    executor: LocalExecutor, tmp_path: Path, outside_tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    swap = await _busy_under_first_grant(executor, tmp_path, outside_tmp_path, monkeypatch)
    try:
        replacement = await swap.change_to(swap.second)
        async with asyncio.timeout(_SETTLE_S):
            result = await swap.queued
        await swap.running

        assert replacement is not swap.old
        assert result.success, result.error
        assert result.stdout == "new", "the command ran in the shell of the old grants, or in a shell nobody tracks"
        assert len(executor._bash_sessions) == 1
    finally:
        await swap.old.close()


async def test_a_shell_whose_grants_only_grew_finishes_its_running_command_and_closes_behind_it(
    executor: LocalExecutor, tmp_path: Path, outside_tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    swap = await _busy_under_first_grant(executor, tmp_path, outside_tmp_path, monkeypatch)
    try:
        replacement = await swap.change_to(swap.first, swap.second)
        async with asyncio.timeout(_SETTLE_S):
            arriving = await executor.execute_bash(swap.context)

        assert replacement is not swap.old
        assert not swap.running.done(), "the directory that was added ended the command that was running"
        assert not swap.queued.done(), "the command queued behind it did not wait for the command ahead of it"
        assert arriving.success and arriving.stdout == "new", "a command that arrived after the change waited"
        assert len(executor._bash_sessions) == 1
        assert len(executor._retiring_bash_sessions) == 1

        swap.gate.touch()
        async with asyncio.timeout(_SETTLE_S):
            finished = await swap.running
            queued = await swap.queued
            await wait_until(lambda: not swap.old.is_alive)

        assert finished.success and finished.stdout == "released"
        assert queued.success and queued.stdout == "new", "the queued command ran in the shell of the old grants"
        assert not executor._retiring_bash_sessions
    finally:
        await swap.old.close()


async def test_a_shell_that_lost_a_grant_is_closed_with_its_running_command(
    executor: LocalExecutor, tmp_path: Path, outside_tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    swap = await _busy_under_first_grant(executor, tmp_path, outside_tmp_path, monkeypatch)
    try:
        await swap.change_to(swap.second)
        async with asyncio.timeout(_SETTLE_S):
            cut_off = await swap.running
            await swap.queued

        assert not cut_off.success, "the command that still held the revoked directory ran on"
        assert not swap.old.is_alive
        assert not executor._retiring_bash_sessions
    finally:
        await swap.old.close()


async def test_closing_the_executor_closes_a_retired_shell_with_the_command_it_still_runs(
    executor: LocalExecutor, tmp_path: Path, outside_tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    swap = await _busy_under_first_grant(executor, tmp_path, outside_tmp_path, monkeypatch)
    try:
        await swap.change_to(swap.first, swap.second)
        assert len(executor._retiring_bash_sessions) == 1

        async with asyncio.timeout(_SETTLE_S):
            await executor.close()
            cut_off = await swap.running

        assert not cut_off.success
        assert not swap.old.is_alive, "the executor was closed and its retired shell still runs"
        assert not executor._retiring_bash_sessions
    finally:
        await swap.old.close()


@pytest.mark.parametrize(
    ("old", "new", "kept"),
    [
        ((("/a", True),), (("/a", True),), True),
        ((("/a", True),), (("/a", True), ("/b", False)), True),
        ((("/a", False),), (("/a", True),), True),
        ((), (("/a", True),), True),
        ((("/a", True),), (("/b", True),), False),
        ((("/a", True),), (("/a", False),), False),
        ((("/a", True), ("/b", True)), (("/a", True),), False),
        ((("/a", False),), (), False),
    ],
    ids=["same", "added", "made-writable", "first-grant", "replaced", "made-read-only", "removed", "all-removed"],
)
def test_the_new_grants_keep_the_old_ones_when_no_directory_is_removed_or_made_read_only(
    old: tuple[tuple[str, bool], ...], new: tuple[tuple[str, bool], ...], kept: bool
) -> None:
    def roots(shape: tuple[tuple[str, bool], ...]) -> tuple[AccessRoot, ...]:
        return tuple(AccessRoot(path=path, writable=writable) for path, writable in shape)

    assert _bash_sessions._keeps_every_grant(roots(new), roots(old)) is kept


async def test_a_command_that_arrives_while_the_executor_closes_runs_on_a_new_shell_that_stays_registered(
    executor: LocalExecutor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing the executor of a pooled chat can overlap a command of that chat: it is neither lost nor left running
    in a shell the registry no longer lists, because its new shell starts only after the old one's close returned."""
    busy = await _busy_shell(executor, tmp_path)
    closing, finish_close = asyncio.Event(), asyncio.Event()
    close_session = LocalPersistentSession.close

    async def held_close(self: LocalPersistentSession) -> None:
        closing.set()
        await finish_close.wait()
        await close_session(self)

    monkeypatch.setattr(LocalPersistentSession, "close", held_close)
    closing_all = asyncio.create_task(executor.close())
    await asyncio.wait_for(closing.wait(), _SETTLE_S)

    late_context = ExecutionContext(
        code="echo late", work_dir=str(tmp_path), workspace_root=str(tmp_path), session_id="busy", timeout=30
    )
    late = asyncio.create_task(executor.execute_bash(late_context))
    await wait_until(lambda: busy.session._commands_waiting == 1)
    assert not late.done(), "the command did not wait for the close to return"

    finish_close.set()
    async with asyncio.timeout(_SETTLE_S):
        await closing_all
        result = await late
        await busy.running
    shells = list(executor._bash_sessions.values())
    try:
        assert result.success and result.stdout == "late"
        assert len(shells) == 1 and shells[0] is not busy.session and shells[0].is_alive
    finally:
        for shell in shells:
            await shell.close()


async def test_a_command_the_registry_hands_a_closed_shell_twice_comes_back_as_the_refusal(
    executor: LocalExecutor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed = LocalPersistentSession(make_config(work_dir=str(tmp_path)))
    await closed.close()
    asked: list[str] = []

    async def always_closed(context: ExecutionContext, env: dict[str, str]) -> LocalPersistentSession:
        asked.append("asked")
        return closed

    monkeypatch.setattr(executor, "_get_or_create_bash_session", always_closed)
    context = ExecutionContext(
        code="echo hi", work_dir=str(tmp_path), workspace_root=str(tmp_path), session_id="closed", timeout=30
    )

    try:
        result = await executor.execute_bash(context)

        assert not result.success
        assert result.error == SESSION_CLOSED_BEFORE_START
        assert len(asked) == 2, "the command is handed to the registry once more, not again and again"
    finally:
        await closed.close()


async def test_a_request_stopped_while_its_first_shell_starts_leaves_no_shell(
    executor: LocalExecutor, monkeypatch: pytest.MonkeyPatch
) -> None:
    spawned: list[asyncio.subprocess.Process] = []
    initializing = asyncio.Event()
    create_process = LocalPersistentSession._create_process

    async def recording(self: LocalPersistentSession) -> asyncio.subprocess.Process:
        process = await create_process(self)
        spawned.append(process)
        return process

    async def stalled(self: LocalPersistentSession) -> None:
        initializing.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(LocalPersistentSession, "_create_process", recording)
    monkeypatch.setattr(LocalPersistentSession, "_initialize_shell", stalled)

    env = executor._build_bash_env(None)
    starting = asyncio.create_task(executor._get_or_create_bash_session(_context("stopped"), env))
    await asyncio.wait_for(initializing.wait(), _SETTLE_S)
    starting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await starting

    assert not executor._bash_sessions, "a session whose shell never finished starting was registered"
    (shell,) = spawned
    try:
        async with asyncio.timeout(_SETTLE_S):
            await shell.wait()
    except TimeoutError:
        shell.kill()
        pytest.fail("the stopped request left its shell running, and no session of the registry would ever close it")
