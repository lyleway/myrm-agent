"""A delegation the model starts, as the shipped agent runs it.

The model reaches ``invoke_acp_agent_tool`` through the tool executor of the middleware stack ``build_middlewares``
assembles, which cuts most tools off at a deadline of its own and runs them again once. A delegated turn keeps its own
clock (``RuntimeConfig.timeout_seconds``), and that clock stands still while a person decides on a permission request,
so a wall-clock deadline of the executor would cut a turn that is in order and then run it from its start again; a turn
that did run out of its own time is not run again either. Each test compiles the graph a run builds around the real
tool, over a scripted model and a pool whose turns take a set time, and shrinks the executor's deadline so that the test
does not wait a minute for it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
from typing import Unpack

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from myrm_agent_harness.agent.middlewares.tooling import tool_executor
from myrm_agent_harness.toolkits.acp.acp_agent_tools import create_invoke_acp_agent_tool
from myrm_agent_harness.toolkits.acp.types import (
    AcpError,
    AcpErrorCode,
    DelegationPool,
    PermissionBroker,
    PermissionRequest,
    PermissionVerdict,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
    create_event,
)
from tests.support.shipped_graph import shipped_agent, shipped_session
from tests.toolkits.acp._fake_backends import DelegationTurnOptions
from tests.toolkits.acp._scripted_pool import FINISH, ScriptedPool, calls, fails, says

EXECUTOR_DEADLINE_S = 0.3
TURN_SECONDS = 1.0


class TimedPool:
    """A pool whose turn takes ``TURN_SECONDS`` (spent asking the person first when ``ask`` is set); with ``times_out``
    the turn ends at once in the turn's own timeout. It counts the turns."""

    @property
    def available_backends(self) -> list[str]:
        return ["claude"]

    def __init__(self, *, ask: bool = False, times_out: bool = False) -> None:
        self._ask = ask
        self._times_out = times_out
        self.turns = 0

    def get_config(self, name: str) -> RuntimeConfig:
        return RuntimeConfig(backend_type="cli", command="claude", timeout_seconds=600)

    async def run_turn(
        self,
        name: str,
        prompt: str,
        session_id: str,
        *,
        workspace: str,
        **options: Unpack[DelegationTurnOptions],
    ) -> AsyncGenerator[RuntimeEvent]:
        self.turns += 1
        if self._times_out:
            timeout = AcpError(code=AcpErrorCode.TIMEOUT, message="Agent 'claude' timed out after 600s", retryable=True)
            yield create_event(RuntimeEventType.ERROR, session_id, error=timeout)
            return
        permissions = options.get("permissions")
        if self._ask and permissions is not None:
            request = PermissionRequest(
                agent=name, session_id=session_id, tool_name="Edit", kind="edit", title="Edit", input={}
            )
            await permissions.decide(request)
        else:
            await asyncio.sleep(TURN_SECONDS)
        yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="finished")
        yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

    async def cancel(self, name: str, session_id: str) -> None:
        return None


class SlowPerson:
    """The host's broker: the person takes ``TURN_SECONDS`` to answer, then allows."""

    def __init__(self) -> None:
        self.asked = 0

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        self.asked += 1
        await asyncio.sleep(TURN_SECONDS)
        return PermissionVerdict(allowed=True)


@pytest.fixture(autouse=True)
def _session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(tool_executor, "get_tool_timeout", lambda name, args: EXECUTOR_DEADLINE_S)
    with shipped_session(tmp_path):
        yield


async def _delegate(
    pool: DelegationPool, workspace: Path, permissions: PermissionBroker | None = None
) -> list[ToolMessage]:
    tool = create_invoke_acp_agent_tool(pool, workspace=str(workspace), permissions=permissions)
    call = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "delegate-1",
                "name": "invoke_acp_agent_tool",
                "args": {"agent_name": "claude", "task": "refactor the parser", "mode": "persistent"},
            }
        ],
    )
    _, agent = shipped_agent([call, AIMessage(content="done")], [tool])
    result = await agent.ainvoke({"messages": [HumanMessage(content="go")]})
    return [m for m in result["messages"] if isinstance(m, ToolMessage)]


async def test_a_delegation_longer_than_the_executors_deadline_completes_in_one_turn(tmp_path: Path) -> None:
    pool = TimedPool()

    answers = await _delegate(pool, tmp_path)

    assert [m.status for m in answers] == ["success"]
    assert "finished" in str(answers[0].content)
    assert pool.turns == 1


async def test_a_person_taking_longer_than_the_executors_deadline_does_not_cut_the_delegation(tmp_path: Path) -> None:
    pool = TimedPool(ask=True)
    person = SlowPerson()

    answers = await _delegate(pool, tmp_path, permissions=person)

    assert [m.status for m in answers] == ["success"]
    assert (pool.turns, person.asked) == (1, 1)


async def test_a_turn_that_ran_out_of_its_own_time_is_not_run_again(tmp_path: Path) -> None:
    pool = TimedPool(times_out=True)

    answers = await _delegate(pool, tmp_path)

    assert "timed out after 600s" in str(answers[0].content)
    assert pool.turns == 1


async def test_a_failure_after_work_hands_the_model_the_facts_and_starts_the_agent_once(tmp_path: Path) -> None:
    pool = ScriptedPool(
        [says("lexer refactored"), calls("edit"), fails(AcpErrorCode.RATE_LIMITED, "slow down", retryable=True)]
    )

    answers = await _delegate(pool, tmp_path)

    first_line, *rest = str(answers[0].content).splitlines()
    assert first_line.startswith("[error] Delegation to 'claude' failed (rate_limited) after ")
    assert first_line.endswith("s and 1 tool call: slow down")
    assert rest[-2:] == ["Output before the failure:", "lexer refactored"]
    assert pool.starts == 1


async def test_a_crash_before_any_tool_call_starts_the_agent_twice(tmp_path: Path) -> None:
    crash = fails(AcpErrorCode.PROCESS_CRASHED, "agent exited", retryable=True)
    pool = ScriptedPool([crash], [says("finished"), FINISH])

    answers = await _delegate(pool, tmp_path)

    assert [m.status for m in answers] == ["success"]
    assert "finished" in str(answers[0].content)
    assert pool.starts == 2
