"""A cancelled sub-agent run still closes its SUBAGENT_START with a SUBAGENT_STOP.

A cancellation landing while the STOP is still being delivered adds a final ``cancelled`` STOP, so delivery is at-least-once
and the last STOP carries the run's final status; a second cancellation inside the cancel path's own hook
delivery is the one case that leaves no STOP. A run its cancel token cut short, and one the hard deadline killed, end the same way.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.hooks.executor import HookExecutor
from myrm_agent_harness.agent.hooks.registry import HookRegistry
from myrm_agent_harness.agent.hooks.session_access import set_hook_executor
from myrm_agent_harness.agent.hooks.types import HookEvent
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.sub_agents.manager import SubagentManager
from myrm_agent_harness.agent.sub_agents.types import (
    SubAgentResult,
    SubAgentStatus,
)
from myrm_agent_harness.core.hooks.types import (
    CallableHookDefinition,
    HookCallable,
    HookResult,
)
from tests.agent.sub_agents.stop_hook_probe import (
    FAILED_RETURN,
    SUCCESS_RETURNS,
    StubChild,
    failure_payload,
    invoke_retry_loop,
    patched_attempt,
    run_recording_hooks,
    worker_config,
)


class _CutShortChild(StubChild):
    """Child agent whose run() says half an answer, then reports that its cancel token cut the run short."""

    async def run(self, **_: object) -> AsyncIterator[dict[str, object]]:
        yield {"type": AgentEventType.MESSAGE.value, "data": "half an answer"}
        yield {"type": AgentEventType.CANCELLED.value, "data": "Cancelled after 3 nodes"}


class _CancelledBeforeStartChild(StubChild):
    """Child agent whose token was cancelled before the run began: the stream holds the report and nothing else."""

    async def run(self, **_: object) -> AsyncIterator[dict[str, object]]:
        yield {"type": AgentEventType.CANCELLED.value, "data": "Cancelled before start"}


@pytest.mark.asyncio
async def test_a_cancelled_run_is_closed_by_a_stop_that_follows_cancel_complete() -> None:
    result, hooks = await run_recording_hooks(worker_config(), AsyncMock(side_effect=asyncio.CancelledError()))

    assert result.status is SubAgentStatus.CANCELLED
    assert [event for event, _ in hooks] == [
        HookEvent.SUBAGENT_START,
        HookEvent.SUBAGENT_CANCEL_COMPLETE,
        HookEvent.SUBAGENT_STOP,
    ]
    assert hooks[2][1] == failure_payload(result)
    assert hooks[2][1]["error"] == "Cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("child_class", [_CutShortChild, _CancelledBeforeStartChild], ids=["mid_run", "before_start"])
async def test_a_run_its_cancel_token_cut_short_is_closed_as_cancelled_not_completed(
    child_class: type[StubChild],
) -> None:
    """A stopped worker is a cancelled one: its half answer must not come back as a finished result."""
    with patch(
        "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin.build_child_agent",
        return_value=child_class(),
    ):
        result, hooks = await run_recording_hooks(worker_config())

    assert result.success is False
    assert result.status is SubAgentStatus.CANCELLED
    assert result.error == "Cancelled"
    assert [event for event, _ in hooks] == [
        HookEvent.SUBAGENT_START,
        HookEvent.SUBAGENT_CANCEL_START,
        HookEvent.SUBAGENT_CANCEL_COMPLETE,
        HookEvent.SUBAGENT_STOP,
    ]
    assert hooks[1][1]["task_id"] == "stop-pair"
    assert hooks[3][1] == failure_payload(result)


@pytest.mark.asyncio
async def test_a_cancellation_during_stop_delivery_still_gives_every_subscriber_a_final_stop() -> None:
    """Hooks run one after another; a cancel landing in the first must not leave the second without a STOP."""
    seen: dict[str, list[tuple[str, object]]] = {"slow": [], "fast": []}
    stop_started = asyncio.Event()
    completed = SUCCESS_RETURNS[0].values[0]

    def subscriber(name: str, *, slow_first_stop: bool) -> HookCallable:
        async def hook(event: str, payload: dict[str, object]) -> HookResult:
            seen[name].append((event, payload.get("status")))
            stops = [entry for entry in seen[name] if entry[0] == HookEvent.SUBAGENT_STOP]
            if slow_first_stop and event == HookEvent.SUBAGENT_STOP and len(stops) == 1:
                stop_started.set()
                await asyncio.sleep(30)
            return HookResult(hook_type="callable", success=True)

        return hook

    registry = HookRegistry()
    for event in (HookEvent.SUBAGENT_START, HookEvent.SUBAGENT_STOP, HookEvent.SUBAGENT_CANCEL_COMPLETE):
        registry.register(event, CallableHookDefinition(fn=subscriber("slow", slow_first_stop=True), priority=10))
        registry.register(event, CallableHookDefinition(fn=subscriber("fast", slow_first_stop=False), priority=0))
    set_hook_executor(HookExecutor(registry))
    try:
        with patched_attempt(AsyncMock(return_value=completed)):
            run = asyncio.create_task(invoke_retry_loop(worker_config()))
            await stop_started.wait()
            run.cancel()
            result = await run
    finally:
        set_hook_executor(None)

    assert result.status is SubAgentStatus.CANCELLED
    for entries in seen.values():
        stops = [status for event, status in entries if event == HookEvent.SUBAGENT_STOP]
        assert stops, "every subscriber that saw START must see a STOP"
        assert stops[-1] == "cancelled"


@pytest.mark.asyncio
async def test_a_run_killed_by_the_hard_timeout_reports_timed_out_while_its_hooks_see_a_cancellation() -> None:
    """The manager's deadline cancels the run; its result says timed out, the executor's STOP says cancelled."""
    config = worker_config()
    object.__setattr__(config, "timeout_seconds", 0.25)  # hard deadline: 0.75s

    async def hang(*_: object, **__: object) -> None:
        await asyncio.sleep(60)

    fire_hook = AsyncMock()
    with (
        patch("myrm_agent_harness.agent.hooks.graceful_shutdown.get_shutdown_manager"),
        patched_attempt(AsyncMock(side_effect=hang), fire_hook),
    ):
        manager = SubagentManager(parent_agent=MagicMock())
        result = await manager._run_subagent(
            task_id="stop-pair",
            agent_type="worker",
            task_description="task",
            config=config,
            context={},
            tool_registry_getter=lambda: [],
            trace_id="trace-1",
        )

    assert result.status is SubAgentStatus.TIMED_OUT
    assert result.error == "Hard timeout after 0.75s"
    hooks = [(call.args[0], call.args[1]) for call in fire_hook.await_args_list]
    assert [event for event, _ in hooks] == [
        HookEvent.SUBAGENT_START,
        HookEvent.SUBAGENT_CANCEL_COMPLETE,
        HookEvent.SUBAGENT_STOP,
    ]
    assert hooks[2][1]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_a_genuine_failure_reported_at_the_deadline_is_not_replaced_by_a_timeout() -> None:
    """Only a run the executor reports as cancelled becomes timed out; its own failure stays as it is."""
    config = worker_config()
    object.__setattr__(config, "timeout_seconds", 0.25)

    async def fail_when_the_deadline_cancels(*_: object, **__: object) -> SubAgentResult:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            return FAILED_RETURN
        raise AssertionError("the deadline never cancelled the run")

    with (
        patch("myrm_agent_harness.agent.hooks.graceful_shutdown.get_shutdown_manager"),
        patch.object(SubagentManager, "_run_subagent_core", fail_when_the_deadline_cancels),
    ):
        manager = SubagentManager(parent_agent=MagicMock())
        result = await manager._run_subagent(
            task_id="stop-pair",
            agent_type="worker",
            task_description="task",
            config=config,
            context={},
            tool_registry_getter=lambda: [],
        )

    assert result is FAILED_RETURN
