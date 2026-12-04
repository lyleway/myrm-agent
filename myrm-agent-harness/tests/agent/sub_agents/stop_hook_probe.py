"""One retry-loop run of a sub-agent with the hooks it fired recorded, for the tests of the START/STOP contract.

``run_recording_hooks`` drives ``SubagentExecutor.run_with_retry`` (the real single-attempt pipeline unless an attempt
is given) with the hook dispatcher replaced by a recorder; ``StubChild`` is the child agent that pipeline builds, and
``FAILED_RETURN`` / ``SUCCESS_RETURNS`` are the results a stubbed attempt returns.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import ExitStack, contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.sub_agents.executor import SubagentExecutor
from myrm_agent_harness.agent.sub_agents.types import (
    SubagentConfig,
    SubAgentResult,
    SubAgentStatus,
)

FAILED_RETURN = SubAgentResult(
    success=False,
    task_id="stop-pair",
    agent_type="worker",
    error="no tools",
    duration_seconds=1.5,
    status=SubAgentStatus.FAILED,
    trace_id="trace-1",
)
SUCCESS_RETURNS = [
    pytest.param(
        SubAgentResult(
            success=True,
            task_id="stop-pair",
            agent_type="worker",
            result="done",
            duration_seconds=2.5,
            status=SubAgentStatus.COMPLETED,
            trace_id="trace-1",
        ),
        id="completed",
    ),
    pytest.param(
        SubAgentResult(
            success=True,
            task_id="stop-pair",
            agent_type="worker",
            duration_seconds=0.5,
            status=SubAgentStatus.YIELDED,
            payload={"action_type": "swarm_fission"},
            trace_id="trace-1",
        ),
        id="yielded",
    ),
    pytest.param(
        SubAgentResult(
            success=True,
            task_id="stop-pair",
            agent_type="worker",
            duration_seconds=0.5,
            status=SubAgentStatus.PENDING_APPROVAL,
            payload={"action_type": "approval"},
            trace_id="trace-1",
        ),
        id="pending_approval",
    ),
]


@contextmanager
def patched_attempt(
    attempt: AsyncMock | None, fire_hook: Callable[..., Awaitable[object]] | None = None
) -> Iterator[None]:
    """Replace the single attempt (unless the real pipeline should run) and optionally the hook dispatcher."""
    with ExitStack() as stack:
        if fire_hook is not None:
            stack.enter_context(patch("myrm_agent_harness.agent.hooks.executor.fire_hook", fire_hook))
        if attempt is not None:
            stack.enter_context(patch.object(SubagentExecutor, "_run_single_attempt", attempt))
        yield


async def invoke_retry_loop(config: SubagentConfig, context: dict[str, object] | None = None) -> SubAgentResult:
    parent_agent = MagicMock()
    parent_agent._subagent_manager = None
    parent_agent._last_context = {}
    return await SubagentExecutor().run_with_retry(
        task_id="stop-pair",
        agent_type="worker",
        task_description="task",
        config=config,
        context=context or {},
        tool_registry_getter=lambda: [],
        start_time=0.0,
        parent_agent=parent_agent,
        cancel_flags={},
        children_agents={},
        children_steering={},
        trace_id="trace-1",
    )


async def run_recording_hooks(
    config: SubagentConfig, attempt: AsyncMock | None = None
) -> tuple[SubAgentResult, list[tuple[str, dict[str, object]]]]:
    """Run the retry loop once and return its result with the hooks it fired, in order.

    Without ``attempt`` the real single-attempt pipeline runs.
    """
    fire_hook = AsyncMock()
    with patched_attempt(attempt, fire_hook):
        result = await invoke_retry_loop(config)
    return result, [(call.args[0], call.args[1]) for call in fire_hook.await_args_list]


def worker_config(tools: tuple[str, ...] = ()) -> SubagentConfig:
    return SubagentConfig(system_prompt="test", timeout_seconds=10, max_retries=1, retry_backoff_seconds=0, tools=tools)


def failure_payload(result: SubAgentResult) -> dict[str, object]:
    return {
        "task_id": "stop-pair",
        "agent_type": "worker",
        "success": False,
        "status": result.status.value,
        "error": result.error,
        "duration_seconds": result.duration_seconds,
        "trace_id": "trace-1",
    }


class StubChild:
    """Child agent whose run() streams one answer and then ends without interrupts."""

    checkpointer = None
    last_run_stats = None
    _agent = None

    async def run(self, **_: object) -> AsyncIterator[dict[str, object]]:
        yield {"type": AgentEventType.MESSAGE.value, "data": "all good"}
