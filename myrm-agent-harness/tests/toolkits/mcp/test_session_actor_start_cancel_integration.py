"""A start its caller gave up on must not leave the session connecting.

A real stdio server that spawns and never answers ``initialize``: the caller of ``MCPSessionActor.start`` is cancelled
(what a closing pool, a prewarm cancelled by the composer losing focus or a stopping server does). The caller holds no
other reference to the actor, so the start itself has to stop the owner task and wait for its process to go; otherwise a
server that answers late would serve to nobody for the life of the process. The cancel may land at any moment of the
attempt, including while the SDK is stopping the process of an attempt that already failed: a plain task cancel there
defeats the SDK's shielded teardown, which leaves the process running and the owner stuck on its pipes.
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.mcp import session_actor as session_actor_module
from myrm_agent_harness.toolkits.mcp.session_actor import MCPSessionActor
from tests.support.marked_processes import wait_until
from tests.support.mcp_testkit.hung_server import HungServer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="asserts POSIX process teardown"),
]

# A server still connecting reads no queue, so closing it must not wait for the drain of a graceful shutdown.
_GRACE_THAT_MUST_NOT_BE_WAITED_OUT = 60.0
_TEARDOWN_BUDGET_S = 15.0
# The SDK waits two seconds for a server to leave after its stdin is closed; the cancel lands inside that wait.
_CONNECT_LIMIT_S = 1.0
_INTO_THE_TEARDOWN_S = 1.5


@pytest.fixture
def hung(tmp_path: Path) -> Iterator[HungServer]:
    server = HungServer(tmp_path)
    yield server
    server.kill()


def _actor(hung: HungServer, connect_timeout: float) -> MCPSessionActor:
    connection: dict[str, object] = {"transport": "stdio", "command": sys.executable, "args": hung.config.args}
    return MCPSessionActor(hung.config.name, connection, connect_timeout=connect_timeout)


async def test_cancelling_a_start_closes_the_session_and_waits_for_its_process_to_go(
    hung: HungServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_actor_module, "_CLOSE_TIMEOUT", _GRACE_THAT_MUST_NOT_BE_WAITED_OUT)
    actor = _actor(hung, connect_timeout=_GRACE_THAT_MUST_NOT_BE_WAITED_OUT)
    start = asyncio.create_task(actor.start())
    await wait_until(lambda: hung.spawned >= 1, timeout=30.0)
    assert hung.running()

    began = time.monotonic()
    start.cancel()
    with pytest.raises(asyncio.CancelledError):
        await start
    elapsed = time.monotonic() - began

    assert not hung.running(), "the cancelled start returned while its process was still alive"
    assert not actor.is_healthy()
    assert elapsed < _TEARDOWN_BUDGET_S, f"closing a session that never connected took {elapsed:.1f}s"
    assert hung.spawned == 1, "the owner task went on to start the server again"


async def test_a_cancel_landing_in_the_teardown_of_a_failed_attempt_leaves_that_teardown_alone(
    hung: HungServer,
) -> None:
    actor = _actor(hung, connect_timeout=_CONNECT_LIMIT_S)
    start = asyncio.create_task(actor.start())
    await wait_until(lambda: hung.spawned >= 1, timeout=30.0)
    await asyncio.sleep(_INTO_THE_TEARDOWN_S)
    assert hung.running(), "the first attempt's process is expected to be in the SDK's teardown wait"

    start.cancel()
    finished, _ = await asyncio.wait({start}, timeout=_TEARDOWN_BUDGET_S)

    assert finished, "closing the session hung after a cancel landed in the transport teardown"
    assert start.cancelled()
    assert not hung.running(), "the interrupted teardown left the server process running"
    assert hung.spawned == 1, "the owner task went on to start the server again"
