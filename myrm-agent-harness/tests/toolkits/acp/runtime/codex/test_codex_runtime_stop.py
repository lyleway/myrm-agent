"""Stopping ``CodexRuntime`` through ``RuntimePool`` against a scripted app server: a turn, and every wait before it exists.

A stop ends a running turn through ``turn/interrupt`` and, when that is not obeyed, by ending the server. Before the turn
exists the runtime waits on the server four times (the handshake, the user's config, the thread, the turn start); a stop
ends each of those waits at once, with the server and its process tree. What a real Codex does is covered by the
``test_real_codex_*`` tests.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Coroutine
from contextlib import aclosing
from dataclasses import dataclass
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.runtime.codex.stopping import StopSignal
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import (
    AcpErrorCode,
    AuthMode,
    CliSessionRecord,
    PermissionBroker,
    PermissionMode,
    RuntimeEvent,
    RuntimeEventType,
)
from tests.toolkits.acp._brokers import AnsweringBroker
from tests.toolkits.acp._stores import RecordingStore
from tests.toolkits.acp.runtime.codex._real import (
    ended_cleanly,
    error_code_of,
    errors_of,
    failure_of,
    pid_gone,
    run_turn,
    text_of,
)
from tests.toolkits.acp.runtime.codex._scripted import ScriptedServer, command_request, complete, say

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in server is a POSIX shebang script")

# Every wait before the turn exists is bounded by 30 s; a stop has to end it long before that.
_STOPPED_WITHIN = 10.0


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


def _start_turn(
    pool: RuntimePool, workspace: Path, session: str = "chat-1", *, broker: PermissionBroker | None = None
) -> tuple[asyncio.Task[None], list[RuntimeEvent]]:
    """Run a turn in the background; its events are collected as they come."""
    events: list[RuntimeEvent] = []

    async def drive() -> None:
        async for event in pool.run_turn("codex", "go", session, workspace=str(workspace), permissions=broker):
            events.append(event)

    return asyncio.create_task(drive()), events


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(30):
        while not condition():
            await asyncio.sleep(0.01)


def _said_something(events: list[RuntimeEvent]) -> bool:
    return any(e.type is RuntimeEventType.TEXT_DELTA for e in events)


# -- a turn that exists --------------------------------------------------------------------------------------------------


async def test_a_stop_interrupts_the_turn_and_the_same_server_serves_the_next(tmp_path: Path, workspace: Path) -> None:
    waiting = [say("working"), {"wait_interrupt": True}, complete("interrupted")]
    server = ScriptedServer(tmp_path / "s", {"turns": [waiting, [say("again"), complete()]]})
    pool = server.pool()
    try:
        task, events = _start_turn(pool, workspace)
        await _until(lambda: _said_something(events))
        await pool.cancel("codex", "chat-1")
        await asyncio.wait_for(task, 20)
        second = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert error_code_of(events) is AcpErrorCode.CANCELLED
    assert server.received("turn/interrupt") == [{"threadId": "thread-1", "turnId": "turn-1"}]
    assert ended_cleanly(second)
    assert len(server.starts()) == 1


async def test_a_stop_that_is_not_obeyed_ends_the_server_and_the_next_turn_starts_another(
    tmp_path: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("myrm_agent_harness.toolkits.acp.runtime.codex.stopping._INTERRUPT_SECONDS", 0.3)
    monkeypatch.setattr("myrm_agent_harness.toolkits.acp.runtime.codex.stopping._STOP_GRACE_SECONDS", 0.6)
    stuck = {"turns": [[say("stuck"), {"hang": True}]]}
    server = ScriptedServer(tmp_path / "s", {"processes": [stuck, {"turns": [[complete()]]}]})
    pool = server.pool()
    try:
        task, events = _start_turn(pool, workspace)
        await _until(lambda: _said_something(events))
        await pool.cancel("codex", "chat-1")
        await asyncio.wait_for(task, 20)
        second = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert error_code_of(events) is AcpErrorCode.CANCELLED
    assert await pid_gone(server.pids()[0])
    assert ended_cleanly(second)
    assert len(server.starts()) == 2


async def test_the_time_limit_of_a_turn_interrupts_it_and_the_server_stays(tmp_path: Path, workspace: Path) -> None:
    waiting = [say("slow"), {"wait_interrupt": True}, complete("interrupted")]
    server = ScriptedServer(tmp_path / "s", {"turns": [waiting, [complete()]]})
    # The limit trips the first turn; the second must finish inside it even on a loaded machine.
    pool = server.pool(timeout_seconds=3)
    try:
        first = await run_turn(pool, workspace)
        second = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert error_code_of(first) is AcpErrorCode.TIMEOUT
    assert len(server.received("turn/interrupt")) == 1
    assert ended_cleanly(second)
    assert len(server.starts()) == 1


async def test_a_stop_while_a_request_waits_answers_it_with_cancel(tmp_path: Path, workspace: Path) -> None:
    steps = [say("about to ask"), command_request(), {"wait_interrupt": True}, complete("interrupted")]
    server = ScriptedServer(tmp_path / "s", {"turns": [steps]})
    broker = AnsweringBroker(None)
    pool = server.pool()
    try:
        task, events = _start_turn(pool, workspace, broker=broker)
        async with asyncio.timeout(30):
            await broker.asked_event.wait()
        await pool.cancel("codex", "chat-1")
        await asyncio.wait_for(task, 20)
    finally:
        await pool.close_all()

    assert error_code_of(events) is AcpErrorCode.CANCELLED
    assert broker.withdrawn
    assert server.answers() == [{"decision": "cancel"}]


async def test_a_stop_that_arrives_with_the_answer_to_turn_start_interrupts_the_turn_that_now_exists(
    tmp_path: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = StopSignal.guard
    waits = 0

    async def guard_then_stop[T](self: StopSignal, work: Coroutine[object, object, T]) -> T:
        """Land the stop the moment the third wait (server start, thread, ``turn/start``) has its answer."""
        nonlocal waits
        result = await original(self, work)
        waits += 1
        if waits == 3:
            self.request()
        return result

    monkeypatch.setattr(StopSignal, "guard", guard_then_stop)
    waiting = [{"wait_interrupt": True}, complete("interrupted")]
    server = ScriptedServer(tmp_path / "s", {"turns": [waiting, [say("again"), complete()]]})
    pool = server.pool()
    try:
        events = await run_turn(pool, workspace)
        second = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert error_code_of(events) is AcpErrorCode.CANCELLED
    assert server.received("turn/interrupt") == [{"threadId": "thread-1", "turnId": "turn-1"}]
    assert ended_cleanly(second)
    assert len(server.starts()) == 1


# -- every wait before the turn exists -------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Wait:
    """One of the waits before a turn exists: the request the server never answers, and what makes the runtime send it."""

    method: str
    mode: PermissionMode = "safe"
    auth_mode: AuthMode = "subscription"
    recorded_thread: bool = False


_WAITS = {
    "handshake": _Wait("initialize"),
    "login": _Wait("account/login/start", auth_mode="api_key"),
    "config read": _Wait("config/read", mode="allow_all"),
    "thread start": _Wait("thread/start"),
    "thread resume": _Wait("thread/resume", recorded_thread=True),
    "turn start": _Wait("turn/start"),
}


@pytest.mark.parametrize("wait", _WAITS.values(), ids=_WAITS)
async def test_a_stop_in_a_wait_before_the_turn_exists_ends_it_at_once_with_the_server_and_what_it_started(
    wait: _Wait, tmp_path: Path, workspace: Path
) -> None:
    hung = {"silent": [wait.method], "spawn_child": True}
    server = ScriptedServer(tmp_path / "s", {"processes": [hung, {"turns": [[say("again"), complete()]]}]})
    store = RecordingStore() if wait.recorded_thread else None
    if store is not None:
        store.records["chat-1"] = CliSessionRecord("thread-old", str(workspace.resolve()))
    pool = server.pool(
        mode=wait.mode,
        auth_mode=wait.auth_mode,
        store=store,
        env={"OPENAI_API_KEY": "sk-secret"} if wait.auth_mode == "api_key" else None,
    )
    try:
        task, events = _start_turn(pool, workspace)
        await _until(lambda: bool(server.received(wait.method)))
        await pool.cancel("codex", "chat-1")
        await asyncio.wait_for(task, _STOPPED_WITHIN)
        second = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    (error,) = errors_of(events)
    failure = failure_of(error)
    assert (failure.code, failure.retryable) == (AcpErrorCode.CANCELLED, False)
    assert events[-1] is error
    assert RuntimeEventType.DONE not in [e.type for e in events]
    assert await pid_gone(server.pids()[0])
    assert await pid_gone(server.children()[0])
    # The stop is over with the turn: the next one starts a server of its own and runs.
    assert ended_cleanly(second)
    assert text_of(second) == "again"
    assert len(server.starts()) == 2


async def test_a_chat_that_waits_for_the_server_runs_once_the_chat_before_it_is_stopped_in_a_wait(
    tmp_path: Path, workspace: Path
) -> None:
    hung = {"silent": ["thread/start"], "spawn_child": True}
    server = ScriptedServer(tmp_path / "s", {"processes": [hung, {"turns": [[say("second"), complete()]]}]})
    pool = server.pool()
    try:
        first, first_events = _start_turn(pool, workspace, "chat-1")
        await _until(lambda: bool(server.received("thread/start")))
        second, second_events = _start_turn(pool, workspace, "chat-2")
        await asyncio.sleep(0.2)  # chat-2 is queued behind chat-1 for the server of this directory
        await pool.cancel("codex", "chat-1")
        await asyncio.wait_for(asyncio.gather(first, second), _STOPPED_WITHIN)
    finally:
        await pool.close_all()

    assert error_code_of(first_events) is AcpErrorCode.CANCELLED
    assert ended_cleanly(second_events)
    assert text_of(second_events) == "second"
    assert await pid_gone(server.pids()[0])
    assert await pid_gone(server.children()[0])


async def test_a_turn_stopped_while_it_waits_for_the_server_never_runs(tmp_path: Path, workspace: Path) -> None:
    waiting = [say("one"), {"wait_interrupt": True}, complete("interrupted")]
    server = ScriptedServer(tmp_path / "s", {"turns": [waiting, [say("three"), complete()]]})
    pool = server.pool()
    queued: list[RuntimeEvent] = []

    async def queued_turn() -> None:
        # What the delegation stream does when it sees the stop of a turn at the turn's first event.
        async with aclosing(pool.run_turn("codex", "go", "chat-2", workspace=str(workspace))) as stream:
            async for event in stream:
                queued.append(event)
                await pool.cancel("codex", "chat-2")
                break

    try:
        first, first_events = _start_turn(pool, workspace, "chat-1")
        await _until(lambda: _said_something(first_events))
        second = asyncio.create_task(queued_turn())
        await asyncio.sleep(0.2)  # chat-2 is queued behind chat-1
        await pool.cancel("codex", "chat-2")  # nothing is running for it yet
        assert not queued
        await pool.cancel("codex", "chat-1")
        await asyncio.wait_for(asyncio.gather(first, second), 20)
        third = await run_turn(pool, workspace, session_id="chat-3")
    finally:
        await pool.close_all()

    assert len(queued) == 1
    assert len(server.received("thread/start")) == 2  # chat-1's and chat-3's: chat-2 never opened one
    assert len(server.received("turn/start")) == 2
    assert ended_cleanly(third)
    assert text_of(third) == "three"


async def test_a_server_that_is_slow_in_every_wait_is_waited_for_and_nothing_stops_the_turn(
    tmp_path: Path, workspace: Path
) -> None:
    slow = dict.fromkeys(("initialize", "account/login/start", "config/read", "thread/start", "turn/start"), 0.3)
    server = ScriptedServer(tmp_path / "s", {"delays": slow, "turns": [[say("late"), complete()]]})
    pool = server.pool(mode="allow_all", auth_mode="api_key", env={"OPENAI_API_KEY": "sk-secret"})
    try:
        events = await run_turn(pool, workspace)
    finally:
        await pool.close_all()

    assert ended_cleanly(events)
    assert text_of(events) == "late"
    assert len(server.starts()) == 1


async def test_a_stop_as_the_turn_begins_ends_it_as_stopped(tmp_path: Path, workspace: Path) -> None:
    server = ScriptedServer(tmp_path / "s", {"turns": [[{"wait_interrupt": True}, complete("interrupted")]]})
    pool = server.pool()
    try:
        task, events = _start_turn(pool, workspace)
        await _until(lambda: bool(events))
        await pool.cancel("codex", "chat-1")
        await asyncio.wait_for(task, 20)
    finally:
        await pool.close_all()

    assert error_code_of(events) is AcpErrorCode.CANCELLED
    assert RuntimeEventType.DONE not in [e.type for e in events]
