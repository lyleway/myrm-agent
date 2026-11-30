"""An agent whose output has ended is not given the next turn, even before its exit has been reported.

The SDK closes its connection when the agent's output ends, and the event loop can report that before it reports the
agent's exit. A turn that follows right after a crash must start a new agent and not be handed the closed connection.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from acp.schema import AgentCapabilities as AdvertisedCapabilities
from acp.schema import InitializeResponse

from myrm_agent_harness.toolkits.acp.runtime.acp.runtime import AcpRuntime
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig, RuntimeEventType


def _runtime(workspace: Path) -> AcpRuntime:
    # ``claude`` is outside the driver contract, so ``safe`` could not hold it to a mode; this is about liveness.
    config = RuntimeConfig(backend_type="acp", command="claude", permission_mode="allow_all")
    return AcpRuntime("acp", config, workspace=str(workspace))


def _process() -> MagicMock:
    """An agent whose exit has not been reported (``returncode`` stays ``None``) and whose output goes on."""
    process = MagicMock()
    process.returncode = None
    process.stdout = asyncio.StreamReader()
    return process


def _context(connection: MagicMock, process: MagicMock) -> MagicMock:
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=(connection, process))
    context.__aexit__ = AsyncMock(return_value=None)
    return context


def _connection(**prompt: object) -> MagicMock:
    connection = MagicMock()
    # An agent that advertises nothing cannot give a conversation back: its session is opened new.
    connection.initialize = AsyncMock(
        return_value=InitializeResponse(protocol_version=1, agent_capabilities=AdvertisedCapabilities())
    )
    connection.new_session = AsyncMock(return_value=MagicMock(session_id="sess-1"))
    connection.cancel = AsyncMock()
    connection.prompt = AsyncMock(**prompt)
    return connection


@pytest.mark.asyncio
async def test_an_agent_whose_output_goes_on_is_alive(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    runtime._process = _process()

    assert runtime.is_alive is True


@pytest.mark.asyncio
async def test_an_agent_whose_output_has_ended_is_gone_before_its_exit_is_reported(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    process = _process()
    runtime._process = process

    process.stdout.feed_eof()

    assert process.returncode is None
    assert runtime.is_alive is False


@pytest.mark.asyncio
async def test_an_agent_that_gives_no_output_stream_is_judged_by_its_exit(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    process = _process()
    process.stdout = None
    runtime._process = process

    assert runtime.is_alive is True
    process.returncode = 1
    assert runtime.is_alive is False


@pytest.mark.asyncio
async def test_the_turn_after_a_closed_connection_starts_a_new_agent(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    crashed = _process()

    async def lose_the_connection(**_: object) -> None:
        crashed.stdout.feed_eof()  # the agent died: the SDK sees the end of its output, then fails the request
        raise ConnectionError("Connection closed")

    first = _context(_connection(side_effect=lose_the_connection), crashed)
    healthy = _connection(return_value=MagicMock(stop_reason="end_turn"))
    second = _context(healthy, _process())

    with patch("acp.spawn_agent_process", side_effect=[first, second]) as spawn:
        after_crash = [event async for event in runtime.run_turn("one", "s1")]
        next_turn = [event async for event in runtime.run_turn("two", "s1")]

    assert RuntimeEventType.ERROR in {event.type for event in after_crash}
    assert RuntimeEventType.DONE in {event.type for event in next_turn}
    assert spawn.call_count == 2
    healthy.prompt.assert_awaited_once()
