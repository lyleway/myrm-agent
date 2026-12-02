"""A stop reaches an ACP turn before its session exists, and no later turn is handed an agent that never finished starting.

The agent is a stdlib script that goes silent in ``initialize`` or in ``session/new`` the first time it runs (and starts a
tool process, like an agent that is starting its MCP servers); once it has been asked, a new agent answers.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import psutil
import pytest

from myrm_agent_harness.toolkits.acp.context_brief import BriefTurn, HistoryProvider
from myrm_agent_harness.toolkits.acp.runtime.acp.runtime import AcpRuntime
from myrm_agent_harness.toolkits.acp.types import (
    AcpError,
    AcpErrorCode,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the silent agent is ended with a POSIX signal")

_SILENT_AGENT = Path(__file__).parent / "_silent_acp_agent.py"
# Far shorter than the turn limit and than the silence of the agent: a turn that ends in this time was not waiting for either.
_ENDS_WITHIN = 10.0


def _runtime(step: str, state: Path) -> AcpRuntime:
    """A runtime over the silent agent, which goes silent in ``step`` (a word that is no step: never)."""
    return AcpRuntime(
        "silent",
        RuntimeConfig(
            backend_type="acp",
            command=sys.executable,
            args=[str(_SILENT_AGENT), step, str(state)],
            timeout_seconds=120,
            # The silent agent says nothing of its mode, and what is under test is the stop.
            permission_mode="allow_all",
        ),
        workspace=str(state),
    )


async def _drain(runtime: AcpRuntime, history: HistoryProvider | None = None) -> list[RuntimeEvent]:
    return [event async for event in runtime.run_turn("hi", "chat-1", history=history)]


async def _until(condition: Callable[[], bool], timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "the condition never held"
        await asyncio.sleep(0.02)


def _running(pid: int) -> bool:
    """Whether the process still runs; one that was killed and not yet reaped does not count."""
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


async def _gone(pid: int, within: float = 5.0) -> bool:
    deadline = time.monotonic() + within
    while _running(pid):
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.02)
    return True


def _error_of(events: list[RuntimeEvent]) -> AcpError:
    last = events[-1]
    assert last.type is RuntimeEventType.ERROR
    error = last.data["error"]
    assert isinstance(error, AcpError)
    return error


def _text_of(events: list[RuntimeEvent]) -> str:
    return "".join(str(event.data.get("content")) for event in events if event.type is RuntimeEventType.TEXT_DELTA)


async def _finish(runtime: AcpRuntime, turn: asyncio.Task[list[RuntimeEvent]] | None, state: Path) -> None:
    """End what a failing test may have left: the turn, the agent and the tool the silent agent started."""
    if turn is not None:
        turn.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(turn, timeout=20)
    with contextlib.suppress(Exception):
        await asyncio.wait_for(runtime.close(), timeout=20)
    tool = state / "tool.pid"
    if tool.exists():
        with contextlib.suppress(psutil.Error):
            psutil.Process(int(tool.read_text(encoding="utf-8"))).kill()


@pytest.mark.parametrize("step", ["initialize", "session/new"])
async def test_a_stop_while_the_agent_has_not_answered_ends_the_turn_and_the_agent_with_its_tool(
    step: str, tmp_path: Path
) -> None:
    runtime = _runtime(step, tmp_path)
    turn = asyncio.create_task(_drain(runtime))
    try:
        await _until((tmp_path / "asked").exists)
        agent = runtime._process
        assert agent is not None
        tool = int((tmp_path / "tool.pid").read_text(encoding="utf-8"))

        began = time.monotonic()
        await runtime.cancel("chat-1")
        events = await asyncio.wait_for(turn, _ENDS_WITHIN)

        assert time.monotonic() - began < _ENDS_WITHIN
        error = _error_of(events)
        assert error.code is AcpErrorCode.CANCELLED
        assert not error.retryable
        assert agent.returncode is not None
        assert await _gone(tool)
        assert not runtime.is_alive
    finally:
        await _finish(runtime, turn, tmp_path)


async def test_the_turn_after_a_stop_in_the_start_runs_on_a_new_agent(tmp_path: Path) -> None:
    runtime = _runtime("session/new", tmp_path)
    turn = asyncio.create_task(_drain(runtime))
    try:
        await _until((tmp_path / "asked").exists)
        first = runtime._process
        await runtime.cancel("chat-1")
        await asyncio.wait_for(turn, _ENDS_WITHIN)

        events = await asyncio.wait_for(_drain(runtime), _ENDS_WITHIN)

        assert _text_of(events) == "done"
        assert events[-1].type is RuntimeEventType.DONE
        assert runtime._process is not first
    finally:
        await _finish(runtime, None, tmp_path)


async def test_a_turn_cancelled_while_the_agent_has_not_answered_leaves_no_agent_for_the_next_turn(
    tmp_path: Path,
) -> None:
    runtime = _runtime("session/new", tmp_path)
    turn = asyncio.create_task(_drain(runtime))
    try:
        await _until((tmp_path / "asked").exists)
        first = runtime._process
        assert first is not None
        tool = int((tmp_path / "tool.pid").read_text(encoding="utf-8"))

        turn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await turn

        assert first.returncode is not None
        assert await _gone(tool)
        assert not runtime.is_alive
        events = await asyncio.wait_for(_drain(runtime), _ENDS_WITHIN)
        assert _text_of(events) == "done"
    finally:
        await _finish(runtime, None, tmp_path)


async def test_a_stop_that_lands_while_the_earlier_messages_are_prepared_ends_the_turn_before_the_prompt(
    tmp_path: Path,
) -> None:
    runtime = _runtime("never", tmp_path)

    async def earlier() -> Sequence[BriefTurn]:
        await runtime.cancel("chat-1")
        return ()

    try:
        events = await asyncio.wait_for(_drain(runtime, earlier), _ENDS_WITHIN)

        assert _error_of(events).code is AcpErrorCode.CANCELLED
        assert not (tmp_path / "prompts").exists()
        assert runtime.is_alive
        again = await asyncio.wait_for(_drain(runtime), _ENDS_WITHIN)
        assert _text_of(again) == "done"
    finally:
        await _finish(runtime, None, tmp_path)


async def test_a_stop_asked_while_no_turn_runs_does_not_stop_the_next_turn(tmp_path: Path) -> None:
    runtime = _runtime("never", tmp_path)
    try:
        await runtime.cancel("chat-1")

        events = await asyncio.wait_for(_drain(runtime), _ENDS_WITHIN)

        assert _text_of(events) == "done"
        assert events[-1].type is RuntimeEventType.DONE
    finally:
        await _finish(runtime, None, tmp_path)
