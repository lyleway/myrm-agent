"""A stop that comes while a real Gemini or Qwen is still starting ends the turn and the agent, not the model's answer.

The model is scripted and the agent is real. The host stops the turn as soon as the agent process exists: it has not
answered ``initialize`` yet, so there is no session and no prompt to cancel. The turn must end as a cancellation, the
model must never be asked, and no process the agent started (Gemini starts a second one) may outlive the turn.

Run with ``-m integration``. An agent that is not installed skips its tests, unless ``MYRM_CONTRACT_REQUIRE_CLIS``
names it. No login and no real model are involved.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import psutil
import pytest

from myrm_agent_harness.toolkits.acp.types import AcpError, AcpErrorCode, RuntimeEvent, RuntimeEventType
from tests.toolkits.acp._brokers import AnsweringBroker

from ._real_agents import SCRIPTED_AGENTS, TURN_SECONDS, scripted_pool

pytestmark = pytest.mark.integration

_STOPPED_WITHIN_SECONDS = 20
_GONE_WITHIN_SECONDS = 5


def _alive(process: psutil.Process) -> bool:
    """Whether the process still runs; one that was killed and not yet reaped does not count."""
    try:
        return process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _agents(known: set[int]) -> list[int]:
    """The pids below this process that were not there before the turn and still run."""
    return [
        child.pid for child in psutil.Process().children(recursive=True) if child.pid not in known and _alive(child)
    ]


async def _wait_for_agents(known: set[int], *, present: bool, within: float) -> list[int]:
    """The agents after they appeared (``present``) or after they were gone; what is left when ``within`` runs out."""
    deadline = time.monotonic() + within
    while True:
        agents = _agents(known)
        if bool(agents) == present or time.monotonic() > deadline:
            return agents
        await asyncio.sleep(0.01)


@pytest.mark.parametrize("agent", sorted(SCRIPTED_AGENTS))
async def test_a_stop_while_the_agent_is_starting_ends_the_turn_and_the_agent_before_the_model_is_asked(
    agent: str, tmp_path: Path
) -> None:
    workspace, home = tmp_path / "work", tmp_path / "home"
    workspace.mkdir()
    home.mkdir()
    known = {child.pid for child in psutil.Process().children(recursive=True)}
    events: list[RuntimeEvent] = []

    async with SCRIPTED_AGENTS[agent].api() as api:
        pool = scripted_pool(agent, api, home)

        async def run() -> None:
            turn = pool.run_turn(agent, "hello", "chat-1", workspace=str(workspace), permissions=AnsweringBroker(True))
            events.extend([event async for event in turn])

        try:
            turn = asyncio.create_task(run())
            assert await _wait_for_agents(known, present=True, within=TURN_SECONDS), "the agent never started"
            await pool.cancel(agent, "chat-1")
            await asyncio.wait_for(turn, timeout=_STOPPED_WITHIN_SECONDS)
            left = await _wait_for_agents(known, present=False, within=_GONE_WITHIN_SECONDS)
        finally:
            await pool.close_all()

    last = events[-1]
    assert last.type is RuntimeEventType.ERROR
    error = last.data["error"]
    assert isinstance(error, AcpError)
    assert error.code is AcpErrorCode.CANCELLED
    assert api.requests == []
    assert left == []
