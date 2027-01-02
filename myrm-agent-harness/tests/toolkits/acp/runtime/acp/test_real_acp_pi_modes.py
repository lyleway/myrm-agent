"""Pi has no proof that it asks before it acts, so it runs as ``allow_all``: there it reads and edits with the host never
asked, and ``safe`` refuses it by name before any process starts.

The model is scripted and the agent is real. Run with ``-m integration``. Pi, or its adapter, that is not installed skips
these tests, unless ``MYRM_CONTRACT_REQUIRE_CLIS`` names it. No login and no real model are involved.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import (
    AcpErrorCode,
    PermissionMode,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
)
from tests.toolkits.acp._brokers import AnsweringBroker
from tests.toolkits.acp._events import error_of
from tests.toolkits.acp._fake_model_apis import ToolCall
from tests.toolkits.acp.cli_contract import agent_binary

from ._real_agents import SCRIPTED_AGENTS, TURN_SECONDS, scripted_pool

pytestmark = pytest.mark.integration

_AGENT = "pi"
_PROMPT = "do the scripted work"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


async def _turn(
    workspace: Path, home: Path, calls: list[ToolCall], mode: PermissionMode, broker: AnsweringBroker
) -> list[RuntimeEvent]:
    async with SCRIPTED_AGENTS[_AGENT].api(calls=calls) as api:
        pool = scripted_pool(_AGENT, api, home, mode)
        try:
            return [
                event
                async for event in pool.run_turn(
                    _AGENT, _PROMPT, "chat-1", workspace=str(workspace), permissions=broker
                )
            ]
        finally:
            await pool.close_all()


def _ended_cleanly(events: list[RuntimeEvent]) -> bool:
    return events[-1].type is RuntimeEventType.DONE and not any(e.type is RuntimeEventType.ERROR for e in events)


def _results(events: list[RuntimeEvent]) -> list[RuntimeEvent]:
    return [event for event in events if event.type is RuntimeEventType.TOOL_RESULT]


async def test_allow_all_reads_a_file_and_asks_nobody(workspace: Path, home: Path) -> None:
    (workspace / "existing.txt").write_text("alpha beta\n")
    broker = AnsweringBroker(False)

    events = await _turn(
        workspace, home, [ToolCall("read", {"path": str(workspace / "existing.txt")})], "allow_all", broker
    )

    assert _ended_cleanly(events)
    assert broker.asked == []
    assert any("alpha beta" in str(result.data["output"]) for result in _results(events))


async def test_allow_all_edits_a_file_and_asks_nobody(workspace: Path, home: Path) -> None:
    target = workspace / "existing.txt"
    target.write_text("alpha beta\n")
    broker = AnsweringBroker(False)
    call = ToolCall("edit", {"path": str(target), "oldText": "alpha", "newText": "omega"})

    events = await _turn(workspace, home, [call], "allow_all", broker)

    assert _ended_cleanly(events)
    assert broker.asked == []
    assert not [result for result in _results(events) if result.data["is_error"]]
    assert target.read_text() == "omega beta\n"


async def test_safe_refuses_it_by_naming_allow_all_and_asks_the_model_nothing(workspace: Path, home: Path) -> None:
    async with SCRIPTED_AGENTS[_AGENT].api(calls=[ToolCall("write", {"path": "out.txt", "content": "hello"})]) as api:
        pool = scripted_pool(_AGENT, api, home, "safe")
        try:
            events = [event async for event in pool.run_turn(_AGENT, _PROMPT, "chat-1", workspace=str(workspace))]
        finally:
            await pool.close_all()

    assert events[-1].type is RuntimeEventType.ERROR
    assert "'allow_all'" in error_of(events[-1]).message
    assert api.requests == []
    assert not (workspace / "out.txt").exists()


async def _turn_without_a_login(workspace: Path, home: Path) -> list[RuntimeEvent]:
    """A turn of Pi in a home that holds no model and no login, as a host runs it before its user has set Pi up."""
    pool = RuntimePool(max_concurrent=1)
    pool.register(
        _AGENT,
        RuntimeConfig(
            backend_type="cli",
            command=agent_binary(_AGENT),
            auth_mode="api_key",
            env={"HOME": str(home)},
            timeout_seconds=TURN_SECONDS,
            permission_mode="allow_all",
        ),
    )
    try:
        return [
            event
            async for event in pool.run_turn(
                _AGENT, _PROMPT, "chat-1", workspace=str(workspace), permissions=AnsweringBroker(False)
            )
        ]
    finally:
        await pool.close_all()


async def test_without_a_login_the_turn_ends_as_an_auth_failure(workspace: Path, home: Path) -> None:
    events = await _turn_without_a_login(workspace, home)

    assert events[-1].type is RuntimeEventType.ERROR
    assert error_of(events[-1]).code is AcpErrorCode.AUTH_FAILED
    assert not any(event.type is RuntimeEventType.DONE for event in events)
