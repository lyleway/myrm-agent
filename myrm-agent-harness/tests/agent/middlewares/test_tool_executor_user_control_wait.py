"""A call waiting for the person at the user-control gate is cut at the executor's deadline without running its action.

The browser's gate waits for the person inside the tool's coroutine, up to ten minutes, while the executor gives a
browser tool a two-minute deadline and one retry. A cut ends a wait that never reached the action, so the retry waits
again and the action never runs twice; an acting call that outlasts a takeover is answered with the re-observe notice
instead of acting on a page the person has changed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool

from myrm_agent_harness.agent.middlewares.tooling import tool_executor
from myrm_agent_harness.agent.middlewares.tooling.tool_executor import execute_with_retry
from myrm_agent_harness.utils.errors import ToolError
from myrm_agent_harness.utils.runtime.user_control import ToolRole, UserControl, apply_user_control_gate

TOOL = "browser_interact_tool"
REOBSERVE = "Take a fresh snapshot first."
# The executor's per-attempt deadline, shrunk so that a test does not wait for it.
DEADLINE_S = 0.2


class _Surface:
    def __init__(self) -> None:
        self.user_control = UserControl()
        self.observed_generation = 0


@dataclass(frozen=True)
class _Run:
    reply: str | None
    error: str | None
    attempts: int
    actions: int


@pytest.fixture(autouse=True)
def _executor(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(tool_executor, "get_tool_timeout", lambda name, args: DEADLINE_S)
    with (
        patch.object(tool_executor, "get_event_logger", return_value=None),
        patch.object(tool_executor, "_backoff_sleep", return_value=None),
    ):
        yield


async def _call_while_a_person_drives(role: ToolRole, *, hands_back_after_s: float) -> _Run:
    surface = _Surface()
    actions: list[str] = []

    async def act(note: str = "") -> str:
        actions.append(note)
        return "acted"

    tool = StructuredTool.from_function(coroutine=act, name=TOOL, description="The gated tool.")
    apply_user_control_gate([tool], surface, roles={TOOL: role}, exempt=frozenset(), reobserve_notice=REOBSERVE)
    attempts: list[None] = []

    async def handler(_request: object) -> ToolMessage:
        attempts.append(None)
        return ToolMessage(content=str(await tool.ainvoke({})), name=TOOL, tool_call_id="tc_1")

    request = MagicMock()
    request.tool_call = {"name": TOOL, "id": "tc_1"}
    surface.user_control.acquire()
    hand_back = asyncio.get_running_loop().call_later(hands_back_after_s, surface.user_control.release)
    reply: str | None = None
    error: str | None = None
    try:
        message = await execute_with_retry(request, handler, TOOL, "tc_1", allowed_domains=None)
        assert isinstance(message, ToolMessage)
        reply = str(message.content)
    except ToolError as exc:
        error = str(exc)
    finally:
        hand_back.cancel()
    return _Run(reply=reply, error=error, attempts=len(attempts), actions=len(actions))


@pytest.mark.asyncio
@pytest.mark.parametrize("role", [ToolRole.ACT, ToolRole.OBSERVE])
async def test_a_wait_that_outlasts_both_attempts_ends_without_running_the_action(role: ToolRole) -> None:
    run = await _call_while_a_person_drives(role, hands_back_after_s=4 * DEADLINE_S)

    assert (run.attempts, run.actions) == (2, 0)
    assert run.error is not None
    assert "timed out after 2 attempts" in run.error


@pytest.mark.asyncio
async def test_an_acting_call_replayed_after_the_hand_back_gets_the_reobserve_notice() -> None:
    run = await _call_while_a_person_drives(ToolRole.ACT, hands_back_after_s=1.5 * DEADLINE_S)

    assert (run.attempts, run.actions, run.reply) == (2, 0, REOBSERVE)


@pytest.mark.asyncio
async def test_an_observing_call_replayed_after_the_hand_back_runs_once() -> None:
    run = await _call_while_a_person_drives(ToolRole.OBSERVE, hands_back_after_s=1.5 * DEADLINE_S)

    assert (run.attempts, run.actions, run.reply) == (2, 1, "acted")
