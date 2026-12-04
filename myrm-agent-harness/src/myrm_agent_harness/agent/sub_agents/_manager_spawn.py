"""Subagent spawn and execution operations for SubagentManager.

[INPUT]
- types::SubagentConfig, SubAgentResult, SubAgentStatus
- approval_journal::ApprovalJournal (POS: Replay-safe approval round-trips of one delegation)
- checkpointer::discard_stale_subagent_thread (POS: Clears a subagent thread an earlier process left under a reused id)
- spawn_capability::readonly_spawn_floor (POS: The handle a read-only spawn runs under when its caller bound none that withholds WRITE)
- _awaited_children::AwaitedChildren (POS: Ownership of a settled child's result; a child a caller is blocked on hands its result to that caller)
- executor::SubagentExecutor (POS: Retry logic and actual agent execution)
- streaming.types::AgentEventType (POS: SSE event types)
- runtime.events.system_events::SubagentLifecycleData, to_json_object

[OUTPUT]
- SubagentSpawnMixin: Mixin providing _run_in_slot (a child holds one of the manager's concurrency slots while it
  runs and the stream is told it has started only then; the rest queue, and one cancelled there never starts),
  _run_subagent, _run_subagent_core, spawn_child (SSOT read-only capability floor; the wait for a child's result times
  its run, not its time queued for a slot; its cancel flag ends with its task), the per-manager approval_journal and
  awaited_children, and _should_wake_parent (the one test of whether a settled child restarts its parent)

[POS]
Spawn and execution lifecycle for SubagentManager.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from functools import cached_property, partial
from typing import TYPE_CHECKING

from langchain_core.tools import BaseTool

from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.sub_agents._awaited_children import AwaitedChildren
from myrm_agent_harness.agent.sub_agents.approval_journal import ApprovalJournal
from myrm_agent_harness.agent.sub_agents.checkpointer import discard_stale_subagent_thread
from myrm_agent_harness.agent.sub_agents.spawn_capability import readonly_spawn_floor
from myrm_agent_harness.agent.sub_agents.types import (
    SubagentConfig,
    SubAgentResult,
    SubAgentStatus,
    WorkspacePolicy,
)
from myrm_agent_harness.core.security.ocap import AttenuationError, CapabilityHandle, capability_scope
from myrm_agent_harness.runtime.events.system_events import (
    SubagentLifecycleData,
    to_json_object,
)
from myrm_agent_harness.utils.runtime.progress_sink import (
    ToolProgressSink,
    get_tool_progress_sink,
)
from myrm_agent_harness.utils.runtime.steering import SteeringToken

if TYPE_CHECKING:
    from myrm_agent_harness.agent.base_agent import BaseAgent
    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

    from .executor import SubagentExecutor
    from .manager import SubagentTask

logger = logging.getLogger(__name__)

_HARD_TIMEOUT_MULTIPLIER = 3
"""Hard execution timeout = config.timeout_seconds * this multiplier.

Only applies when config.timeout_seconds is set (not None). The wait-level
timeout returns control to the parent non-fatally. The hard timeout is a safety
net that terminates truly runaway agents while still giving them enough headroom
to finish after a wait timeout. When timeout_seconds is None, the subagent runs
until max_turns, staleness detection, or budget limits stop it.
"""


async def _announce_start(sink: ToolProgressSink, task_id: str, event: dict[str, object]) -> None:
    """Tell the stream a child has started; a stream that cannot be told never stops the child."""
    try:
        await sink.emit(event)
    except Exception:
        logger.warning("[subagent:%s] Failed to announce the start to the stream.", task_id, exc_info=True)


class SubagentSpawnMixin:
    """Spawn, execution, and result handling for SubagentManager."""

    # These attributes are provided by SubagentManager.__init__
    _semaphore: asyncio.Semaphore
    _executor: SubagentExecutor
    _parent_agent: BaseAgent
    _children: dict[str, SubagentTask]
    _children_types: dict[str, str]
    _children_descriptions: dict[str, str]
    _children_configs: dict[str, SubagentConfig]
    _children_steering: dict[str, SteeringToken]
    _children_observability: dict[str, dict[str, object]]
    _children_agents: dict[str, BaseAgent]
    _children_detached: dict[str, bool]
    _cancel_flags: dict[str, bool]
    _children_internal: dict[str, bool]

    @cached_property
    def approval_journal(self) -> ApprovalJournal:
        """Delegations of this manager's agent that are waiting on UI approval."""
        return ApprovalJournal(discard_stale_thread=discard_stale_subagent_thread)

    @cached_property
    def awaited_children(self) -> AwaitedChildren:
        """Children some caller is blocked on right now; each of them hands its result to that caller."""
        return AwaitedChildren()

    def _should_wake_parent(self, task_id: str, result: SubAgentResult) -> bool:
        """A settled child restarts its parent only when nobody has received its result.

        A cancelled child has no result to deliver, and a child a caller is blocked on delivers it to that caller.
        """
        return (
            result.status is not SubAgentStatus.CANCELLED
            and task_id not in self.awaited_children
            and hasattr(self._parent_agent, "trigger_async_wakeup")
        )

    if TYPE_CHECKING:
        # Provided by SubagentManager / SubagentControlMixin.
        def _task_id_exists(self, task_id: str) -> bool: ...
        def _validate_depth(self, task_id: str, config: SubagentConfig) -> SubAgentResult | None: ...
        def _validate_capacity(
            self, task_id: str, agent_type: str, config: SubagentConfig
        ) -> SubAgentResult | None: ...
        def _build_observability_metadata(self, config: SubagentConfig) -> dict[str, object]: ...
        def _cleanup_child(self, task_id: str, task: SubagentTask) -> None: ...
        def keep_while_descendants_run(self, task_id: str, agent: BaseAgent) -> None: ...
        def patch_child_running_token_usage(self, task_id: str, token_usage: dict[str, object]) -> None: ...

    async def _run_subagent(
        self,
        task_id: str,
        agent_type: str,
        task_description: str,
        config: SubagentConfig,
        context: dict[str, object],
        tool_registry_getter: Callable[[], list[BaseTool]],
        trace_id: str = "",
        steering_token: SteeringToken | None = None,
        cancel_token: CancellationToken | None = None,
        resume_command: object | None = None,
        parent_progress_sink: ToolProgressSink | None = None,
        complexity_tier: str | None = None,
    ) -> SubAgentResult:
        inner_coro = self._run_subagent_core(
            task_id,
            agent_type,
            task_description,
            config,
            context,
            tool_registry_getter,
            trace_id,
            steering_token,
            cancel_token=cancel_token,
            resume_command=resume_command,
            parent_progress_sink=parent_progress_sink,
            complexity_tier=complexity_tier,
        )
        if config.timeout_seconds is None:
            return await inner_coro
        hard_timeout = config.timeout_seconds * _HARD_TIMEOUT_MULTIPLIER
        try:
            async with asyncio.timeout(hard_timeout) as deadline:
                result = await inner_coro
            # The executor answers the deadline's cancellation with a CANCELLED result instead of raising,
            # so only a CANCELLED result under an expired deadline is a timeout; any other result is kept.
            if not (deadline.expired() and result.status is SubAgentStatus.CANCELLED):
                return result
        except TimeoutError:
            pass
        logger.warning(
            "[subagent:%s] Hard timeout after %ss (config timeout=%ss)",
            task_id,
            hard_timeout,
            config.timeout_seconds,
        )
        return SubAgentResult(
            success=False,
            task_id=task_id,
            agent_type=agent_type,
            error=f"Hard timeout after {hard_timeout}s",
            completed_at=time.time(),
            status=SubAgentStatus.TIMED_OUT,
            trace_id=trace_id,
        )

    async def _run_in_slot(
        self,
        task_id: str,
        agent_type: str,
        cancel_token: CancellationToken | None,
        started: asyncio.Future[None],
        announce: Callable[[], Awaitable[None]] | None,
        run: Callable[[], Awaitable[SubAgentResult]],
    ) -> SubAgentResult:
        """Run a child once it holds a concurrency slot; ``started`` resolves and ``announce`` runs at that moment.

        Children past the concurrency queue here, so the hard timeout inside ``run``, the wait of a caller
        (``spawn_child``) and the start the stream is told of all belong to the child's run, never to its place in
        the queue: a queued child announced as started would show the clock and the overtime warning of one at work.

        A child cancelled while it queued (its cancel flag, or the token of its request) ends at the slot with a
        CANCELLED result: it is neither announced nor built, and the slot passes to the next child at once.
        """
        async with self._semaphore:
            if self._cancel_flags.get(task_id) or (cancel_token is not None and cancel_token.is_cancelled):
                return SubAgentResult(
                    success=False,
                    task_id=task_id,
                    agent_type=agent_type,
                    error="Cancelled",
                    completed_at=time.time(),
                    status=SubAgentStatus.CANCELLED,
                )
            started.set_result(None)
            if announce is not None:
                await announce()
            return await run()

    async def _run_subagent_core(
        self,
        task_id: str,
        agent_type: str,
        task_description: str,
        config: SubagentConfig,
        context: dict[str, object],
        tool_registry_getter: Callable[[], list[BaseTool]],
        trace_id: str = "",
        steering_token: SteeringToken | None = None,
        cancel_token: CancellationToken | None = None,
        resume_command: object | None = None,
        parent_progress_sink: ToolProgressSink | None = None,
        complexity_tier: str | None = None,
    ) -> SubAgentResult:
        """Execute subagent with retry logic."""
        completed_normally = False
        try:
            result = await self._executor.run_with_retry(
                task_id=task_id,
                agent_type=agent_type,
                task_description=task_description,
                config=config,
                context=context,
                tool_registry_getter=tool_registry_getter,
                start_time=time.time(),
                parent_agent=self._parent_agent,
                cancel_flags=self._cancel_flags,
                children_agents=self._children_agents,
                children_steering=self._children_steering,
                trace_id=trace_id,
                steering_token=steering_token,
                cancel_token=cancel_token,
                resume_command=resume_command,
                parent_progress_sink=parent_progress_sink,
                complexity_tier=complexity_tier,
                on_running_token_usage=lambda usage: self.patch_child_running_token_usage(task_id, usage),
                internal=bool(self._children_internal.get(task_id, False)),
            )
            completed_normally = True
            return result
        finally:
            self._cancel_flags.pop(task_id, None)
            child = self._children_agents.pop(task_id, None)
            if child is not None:
                try:
                    # 正常完成时保留该子代理自己的 wait=false 后台孙代理（与
                    # cleanup_run 的 include_detached 语义一致）；异常/取消路径
                    # 级联取消所有后代。孙代理还在跑时本管理器继续持有该子代理，
                    # 上层的忙判定与停止才够得到它们。
                    child.cancel_all_children(include_detached=not completed_normally)
                    if completed_normally:
                        self.keep_while_descendants_run(task_id, child)
                except Exception:
                    logger.debug(
                        "[subagent:%s] Cascade cancel in finally failed",
                        task_id,
                        exc_info=True,
                    )

    async def spawn_child(
        self,
        task_id: str,
        agent_type: str,
        task_description: str,
        config: SubagentConfig,
        context: dict[str, object],
        tool_registry_getter: Callable[[], list[BaseTool]],
        wait: bool,
        parent_type: str | None = None,
        cancel_token: CancellationToken | None = None,
        resume_command: object | None = None,
        complexity_tier: str | None = None,
        internal: bool = False,
    ) -> SubAgentResult | dict[str, object]:
        if self._task_id_exists(task_id):
            return SubAgentResult(
                success=False,
                task_id=task_id,
                agent_type=agent_type,
                error=f"Task id '{task_id}' already exists",
                completed_at=time.time(),
                status=SubAgentStatus.FAILED,
            )

        depth_error = self._validate_depth(task_id, config)
        if depth_error is not None:
            return depth_error

        capacity_error = self._validate_capacity(task_id, agent_type, config)
        if capacity_error is not None:
            return capacity_error

        parent_trace = str(context.get("trace_id", "")) if context else ""
        trace_id = parent_trace or uuid.uuid4().hex[:16]
        parent_task_id = str(context.get("task_id", "")) if context else ""

        readonly_floor: CapabilityHandle | None = None
        if config.workspace_policy == WorkspacePolicy.READ_ONLY_SANDBOX:
            try:
                readonly_floor = readonly_spawn_floor(agent_type)
            except AttenuationError as exc:
                return SubAgentResult(
                    success=False,
                    task_id=task_id,
                    agent_type=agent_type,
                    error=f"Cannot bind a read-only capability to the child: {exc}",
                    completed_at=time.time(),
                    status=SubAgentStatus.FAILED,
                )

        steering_token = SteeringToken()
        self._children_steering[task_id] = steering_token

        from .manager import ACTIVE_SUBAGENTS

        ACTIVE_SUBAGENTS[task_id] = self  # type: ignore[assignment]
        parent_progress_sink = get_tool_progress_sink()

        observability_metadata = self._build_observability_metadata(config)
        budget_payload = observability_metadata.get("budget")
        # The stream is told when the child holds a slot, on the sink its progress and log events use, so a detached
        # child that queues past its parent's turn is announced where its later events go. Internal nodes stay out.
        announce: Callable[[], Awaitable[None]] | None = None
        if parent_progress_sink is not None and not internal:
            start_event: dict[str, object] = {
                "type": AgentEventType.SUBAGENT_START.value,
                "data": {
                    "task_id": task_id,
                    "parent_task_id": parent_task_id,
                    "agent_type": agent_type,
                    "description": task_description,
                    "role": config.delegation_role.value,
                    "control_scope": config.control_scope.value,
                    "budget": (budget_payload if isinstance(budget_payload, dict) else {}),
                },
            }
            announce = partial(_announce_start, parent_progress_sink, task_id, start_event)

        started: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        # The task copies the context at creation, so the floor must be bound here for a detached child to keep it.
        with capability_scope(readonly_floor) if readonly_floor is not None else nullcontext():
            task = asyncio.create_task(
                self._run_in_slot(
                    task_id,
                    agent_type,
                    cancel_token,
                    started,
                    announce,
                    partial(
                        self._run_subagent,
                        task_id=task_id,
                        agent_type=agent_type,
                        task_description=task_description,
                        config=config,
                        context=context,
                        tool_registry_getter=tool_registry_getter,
                        trace_id=trace_id,
                        steering_token=steering_token,
                        cancel_token=cancel_token,
                        resume_command=resume_command,
                        parent_progress_sink=parent_progress_sink,
                        complexity_tier=complexity_tier,
                    ),
                )
            )
        self._children[task_id] = task
        self._children_types[task_id] = agent_type
        self._children_descriptions[task_id] = task_description
        self._children_configs[task_id] = config
        self._children_internal[task_id] = internal
        self._children_detached[task_id] = not wait
        self._children_observability[task_id] = observability_metadata
        task.add_done_callback(lambda t: self._cleanup_child(task_id, t))
        # A child that ends before its run starts (cancelled while it queues) never reaches the run that drops its flag.
        task.add_done_callback(lambda _: self._cancel_flags.pop(task_id, None))

        session_id = str(context.get("session_id", "")) if context else ""
        if not session_id:
            parent_ctx = getattr(self._parent_agent, "_last_context", None)
            if isinstance(parent_ctx, dict):
                session_id = str(parent_ctx.get("session_id", "") or "")

        if session_id and not internal:
            from .manager import ACTIVE_SUBAGENT_SESSIONS

            ACTIVE_SUBAGENT_SESSIONS[task_id] = session_id

        if not internal:
            from .manager import _emit_global_subagent_event

            _emit_global_subagent_event(
                "spawn",
                task_id,
                session_id,
                SubagentLifecycleData(
                    agent_type=agent_type,
                    description=task_description,
                    role=config.delegation_role.value,
                    control_scope=config.control_scope.value,
                    budget=to_json_object(budget_payload if isinstance(budget_payload, dict) else None),
                ),
            )

        if wait:
            # Held until this caller resumes: a child that settles meanwhile hands its result here, not to a wakeup.
            with self.awaited_children.held((task_id,)):
                # The timeout bounds the child's run, so it starts once the child holds a concurrency slot.
                slot_or_end: set[asyncio.Future[SubAgentResult] | asyncio.Future[None]] = {task, started}
                await asyncio.wait(slot_or_end, return_when=asyncio.FIRST_COMPLETED)
                done, _pending = await asyncio.wait({task}, timeout=config.timeout_seconds)
            if done:
                result = task.result()
                if isinstance(result, SubAgentResult) and internal:
                    result.internal = True
                sink = get_tool_progress_sink()
                # Internal nodes never drain the shared notification queue (their own
                # notifications are suppressed) and emit no completion event, so they
                # cannot steal notifications meant for sibling business nodes.
                if sink and not internal:
                    notif_text = self.drain_notifications()  # type: ignore[attr-defined]
                    if notif_text:
                        await sink.emit(
                            {
                                "type": AgentEventType.SUBAGENT_COMPLETION.value,
                                "data": notif_text,
                            }
                        )
                return result

            if config.timeout_seconds is not None:
                logger.info(
                    "[subagent:%s] Wait timeout after %ss — agent continues in background",
                    task_id,
                    config.timeout_seconds,
                )
                return SubAgentResult(
                    success=False,
                    task_id=task_id,
                    agent_type=agent_type,
                    error=(
                        f"Timeout after {config.timeout_seconds}s, agent still running in background. "
                        "Use list_subagents to check progress, or cancel_subagent to stop it."
                    ),
                    completed_at=0.0,
                    status=SubAgentStatus.TIMED_OUT,
                    still_running=True,
                    trace_id=trace_id,
                )

        return {
            "task_id": task_id,
            "status": SubAgentStatus.RUNNING.value,
            "agent_type": agent_type,
            "role": config.delegation_role.value,
            "control_scope": config.control_scope.value,
            "budget": budget_payload if isinstance(budget_payload, dict) else {},
        }
