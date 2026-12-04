"""Every sub-agent run that fires SUBAGENT_START ends with a SUBAGENT_STOP.

The hook pair is the contract external subscribers use to open and close a per-run span, so each way one
attempt can end (a returned result of any status, or an exception of any class) must close it. The runs that end
by cancellation are in ``test_subagent_stop_hook_cancel``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import fields
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.agent.hooks.types import HookEvent
from myrm_agent_harness.agent.sub_agents.types import (
    SubagentBudgetExceededError,
    SubagentConfig,
    SubAgentResult,
    SubAgentStatus,
)
from myrm_agent_harness.core.hooks.types import (
    SubagentStartPayload,
    SubagentStopPayload,
)
from myrm_agent_harness.toolkits.llms.errors.error_types import FailoverReason
from myrm_agent_harness.toolkits.llms.errors.exceptions import MyrmLLMError
from tests.agent.sub_agents.stop_hook_probe import (
    FAILED_RETURN,
    SUCCESS_RETURNS,
    StubChild,
    failure_payload,
    run_recording_hooks,
    worker_config,
)

_PAIR = [HookEvent.SUBAGENT_START, HookEvent.SUBAGENT_STOP]

_EXCEPTIONS = [
    pytest.param(TimeoutError, id="timeout"),
    pytest.param(lambda: MyrmLLMError(error_code=FailoverReason.OVERLOADED, default_msg="provider down"), id="llm"),
    pytest.param(lambda: SubagentBudgetExceededError("over budget"), id="budget"),
    pytest.param(lambda: RuntimeError("boom"), id="other"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("make_error", _EXCEPTIONS)
async def test_a_run_that_raises_is_closed_by_one_stop_carrying_the_result(
    make_error: Callable[[], BaseException],
) -> None:
    result, hooks = await run_recording_hooks(worker_config(), AsyncMock(side_effect=make_error()))

    assert result.success is False
    assert [event for event, _ in hooks] == _PAIR
    assert hooks[1][1] == failure_payload(result)


@pytest.mark.asyncio
async def test_a_run_that_makes_no_attempt_is_still_closed() -> None:
    attempt = AsyncMock()

    result, hooks = await run_recording_hooks(
        SubagentConfig(system_prompt="test", max_retries=0, retry_backoff_seconds=0), attempt
    )

    attempt.assert_not_awaited()
    assert result.status is SubAgentStatus.FAILED
    assert [event for event, _ in hooks] == _PAIR
    assert hooks[1][1] == failure_payload(result)


@pytest.mark.asyncio
async def test_an_attempt_that_returns_failed_is_closed() -> None:
    result, hooks = await run_recording_hooks(worker_config(), AsyncMock(return_value=FAILED_RETURN))

    assert result is FAILED_RETURN
    assert [event for event, _ in hooks] == _PAIR
    assert hooks[1][1] == failure_payload(FAILED_RETURN)


@pytest.mark.asyncio
@pytest.mark.parametrize("returned", SUCCESS_RETURNS)
async def test_an_attempt_that_returns_a_success_status_is_closed(returned: SubAgentResult) -> None:
    result, hooks = await run_recording_hooks(worker_config(), AsyncMock(return_value=returned))

    assert result is returned
    assert [event for event, _ in hooks] == _PAIR
    assert hooks[1][1] == {
        "task_id": "stop-pair",
        "agent_type": "worker",
        "success": True,
        "status": returned.status.value,
        "result": returned.result,
        "duration_seconds": returned.duration_seconds,
        "trace_id": "trace-1",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("returned", [FAILED_RETURN, SUCCESS_RETURNS[0].values[0]], ids=["failed", "completed"])
async def test_the_fired_payloads_match_the_typed_payload_contract(returned: SubAgentResult) -> None:
    """The exported payload dataclasses are what subscribers type against, so they must name every fired key."""
    _, hooks = await run_recording_hooks(worker_config(), AsyncMock(return_value=returned))

    start, stop = (payload for _, payload in hooks)
    assert set(start) == {f.name for f in fields(SubagentStartPayload)}
    assert set(stop) <= {f.name for f in fields(SubagentStopPayload)}
    assert {"status", "trace_id"} <= set(stop)


@pytest.mark.asyncio
async def test_the_real_success_pipeline_closes_its_run_with_the_answer() -> None:
    with patch(
        "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin.build_child_agent",
        return_value=StubChild(),
    ):
        result, hooks = await run_recording_hooks(worker_config())

    assert result.status is SubAgentStatus.COMPLETED
    assert [event for event, _ in hooks] == _PAIR
    assert hooks[1][1] == {
        "task_id": "stop-pair",
        "agent_type": "worker",
        "success": True,
        "status": "completed",
        "result": "all good",
        "duration_seconds": result.duration_seconds,
        "trace_id": "trace-1",
    }


@pytest.mark.asyncio
async def test_the_real_pipeline_closes_a_run_whose_tool_allowlist_is_empty() -> None:
    result, hooks = await run_recording_hooks(worker_config(tools=("missing_tool",)))

    assert result.status is SubAgentStatus.FAILED
    assert "no tools after filtering" in result.error
    assert [event for event, _ in hooks] == _PAIR
    assert hooks[1][1] == failure_payload(result)
