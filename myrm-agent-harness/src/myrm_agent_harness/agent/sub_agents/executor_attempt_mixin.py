"""SubagentExecutor single-attempt execution APIs.

[INPUT]
- .executor_helpers::_filter_fork_messages, _auto_vault_or_truncate, _parse_handover_state (POS: Pure helper functions for SubagentExecutor mixins and external callers.)
- .builder::build_child_agent, filter_tools, merge_child_stats (POS: Subagent construction helpers — tool filtering via DelegationCapabilityManifest, model resolution, token merge.)
- .event_forwarder::SubagentEventForwarder (POS: Subagent event forwarder. Translates subagent events into progress and log events.)
- .executor_delegation_mixin::SubagentExecutorDelegationMixin (POS: Orchestrator-role child agents receive scoped delegation meta-tools.)
- agent._internals._agent_helpers::child_run_scope (POS: Run a child agent inline with guards of its own, handing the parent's back untouched.)
- agent.streaming.answer_draft::AnswerDraft (POS: Streamed answer text honouring the restart contract.)
- .types::SubagentConfig, SubAgentResult, SubAgentStatus (POS: Subagent subsystem core type definitions.)
- toolkits.llms.errors.exceptions::MyrmLLMError (POS: Standardized LLM Error thrown by the Harness framework.)
- toolkits.llms.errors.error_types::FailoverReason (POS: LLM failover reason enum.)

[OUTPUT]
- SubagentExecutorAttemptMixin._inherit_parent_context
- SubagentExecutorAttemptMixin._run_single_attempt: returns the attempt's result (any status) or raises; closing the run with SUBAGENT_STOP is the retry loop's job. A child whose stream reported its own cancellation leaves the attempt as cancelled (``CancelledError``) however much it had said by then: a run that was cut short has no answer to hand back

[POS]
One child-agent run attempt including fork context and result post-processing.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, NoReturn, cast

from langchain_core.tools import BaseTool

from myrm_agent_harness.agent._internals._agent_helpers import child_run_scope
from myrm_agent_harness.agent.security.guards.taint_tracker import get_taint_tracker
from myrm_agent_harness.agent.streaming.answer_draft import AnswerDraft
from myrm_agent_harness.toolkits.llms.errors.error_types import FailoverReason
from myrm_agent_harness.toolkits.llms.errors.exceptions import MyrmLLMError
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.runtime.progress_sink import ToolProgressSink
from myrm_agent_harness.utils.runtime.steering import SteeringToken

from .builder import (
    _HANDOVER_PROTOCOL_PROMPT,
    build_child_agent,
    filter_tools,
    merge_child_stats,
)
from .event_forwarder import SubagentEventForwarder
from .executor_delegation_mixin import SubagentExecutorDelegationMixin
from .executor_helpers import (
    _auto_vault_or_truncate,
    _filter_fork_messages,
    _parse_handover_state,
    attach_partial_output,
)
from .types import (
    SubagentConfig,
    SubAgentResult,
    SubAgentStatus,
)

if TYPE_CHECKING:
    from langchain_core.messages import BaseMessage
    from langgraph.types import Command

    from myrm_agent_harness.agent.base_agent import BaseAgent
    from myrm_agent_harness.agent.hooks.types import HookEvent
    from myrm_agent_harness.agent.security.guards.taint_tracker import TaintTracker
    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken
    from myrm_agent_harness.utils.token_economics.tracker import TokenTracker

logger = get_agent_logger(__name__)


class SubagentExecutorAttemptMixin(SubagentExecutorDelegationMixin):
    """Execute a single subagent attempt."""

    async def _inherit_parent_context(
        self, context: dict[str, object], task_id: str, parent_agent: BaseAgent
    ) -> dict[str, object]:
        """Ensure child context inherits essential fields from parent agent's last run context."""
        parent_ctx = getattr(parent_agent, "_last_context", None) or {}
        inherited_keys = ("session_id", "workspace_path", "approval_session_key")
        merged = dict(context)
        for key in inherited_keys:
            if key not in merged and key in parent_ctx:
                merged[key] = parent_ctx[key]
        return merged

    async def _run_single_attempt(
        self,
        task_id: str,
        agent_type: str,
        task_description: str,
        config: SubagentConfig,
        context: dict[str, object],
        tool_registry_getter: Callable[[], list[BaseTool]],
        start_time: float,
        parent_tracker: TokenTracker | None,
        parent_taint: TaintTracker,
        parent_agent: BaseAgent,
        cancel_flags: dict[str, bool],
        children_agents: dict[str, BaseAgent],
        fire_hook: Callable[[str, dict[str, object]], Awaitable[object]],
        hook_event_cls: type[HookEvent],
        trace_id: str = "",
        steering_token: SteeringToken | None = None,
        cancel_token: CancellationToken | None = None,
        resume_command: object | None = None,
        parent_progress_sink: ToolProgressSink | None = None,
        complexity_tier: str | None = None,
        on_running_token_usage: Callable[[dict[str, object]], None] | None = None,
        internal: bool = False,
    ) -> SubAgentResult:
        """Execute one child-agent attempt. Raises on failure for retry."""
        parent_tools = tool_registry_getter()
        filtered_tools = filter_tools(config, parent_tools)
        if not filtered_tools and config.tools:
            parent_tool_names = {tool.name for tool in parent_tools}
            unavailable = sorted(set(config.tools) - parent_tool_names)
            error_msg = f"Subagent '{agent_type}' has no tools after filtering. Allowlist: {sorted(config.tools)}."
            if unavailable:
                error_msg += f" Not in parent toolkit: {unavailable}."
            else:
                error_msg += " All allowlisted tools were blocked by delegation policy or disallowed_tools."
            logger.error("[subagent:%s] %s", task_id, error_msg)
            return SubAgentResult(
                success=False,
                task_id=task_id,
                agent_type=agent_type,
                error=error_msg,
                completed_at=time.time(),
                duration_seconds=time.time() - start_time,
                status=SubAgentStatus.FAILED,
            )

        parent_manager = getattr(parent_agent, "_subagent_manager", None)
        current_depth = int(getattr(parent_manager, "current_depth", 0))
        child_agent = await build_child_agent(
            config,
            filtered_tools,
            task_description,
            parent_agent,
            current_depth,
            complexity_tier=complexity_tier,
        )
        await self._attach_child_delegation_tools(
            child_agent=child_agent,
            agent_type=agent_type,
            config=config,
        )
        children_agents[task_id] = child_agent
        answer = AnswerDraft()

        # Ensure subagent uses its own thread_id for checkpointing
        context["approval_session_key"] = task_id

        # Create event forwarder for progress tracking and event routing.
        # Framework-internal nodes (verification workers/verifiers) stay silent:
        # their events never reach user-facing trees or message timelines.
        event_forwarder = SubagentEventForwarder(
            task_id,
            agent_type,
            config,
            start_time,
            parent_progress_sink=parent_progress_sink if not internal else None,
            on_running_token_usage=on_running_token_usage,
            internal=internal,
        )

        from myrm_agent_harness.agent.streaming.types import AgentEventType

        chat_history: list[BaseMessage] = []
        if config.context_mode == "fork" and getattr(parent_agent, "checkpointer", None):
            try:
                parent_session_id = context.get("session_id") or getattr(parent_agent, "session_id", None)
                if parent_session_id:
                    from myrm_agent_harness.runtime.checkpointing import (
                        read_checkpoint_messages,
                    )

                    raw_msgs = await read_checkpoint_messages(parent_agent.checkpointer, str(parent_session_id))
                    if raw_msgs:
                        raw_count = len(raw_msgs)
                        chat_history = cast(
                            "list[BaseMessage]", _filter_fork_messages(raw_msgs, config.max_fork_tokens)
                        )
                        logger.info(
                            "[subagent:%s] Fork context filtered: %d → %d messages",
                            task_id,
                            raw_count,
                            len(chat_history),
                        )
            except Exception as e:
                logger.warning("[subagent:%s] Failed to fork parent context: %s", task_id, e)

        async def leave_cancelled(cause: str) -> NoReturn:
            """Leave the attempt as a cancelled one: the retry loop closes the run with CANCELLED."""
            logger.info("[subagent:%s] %s, exiting gracefully", task_id, cause)
            await fire_hook(
                hook_event_cls.SUBAGENT_CANCEL_START,
                {
                    "task_id": task_id,
                    "agent_type": agent_type,
                    "elapsed_seconds": time.time() - start_time,
                    "trace_id": trace_id,
                },
            )
            raise asyncio.CancelledError()

        # Set when the child's own stream reports that its cancel token cut the run short.
        run_cancelled = False

        # The child is marked a subagent (so it never opens UI approvals nobody could answer) and runs on
        # guards of its own: a run resets the guards it finds, which would otherwise be this parent's.
        with child_run_scope(task_id):
            try:
                query: str | Command[object] = (
                    cast("Command[object]", resume_command) if resume_command is not None else task_description
                )
                if config.context_mode == "fork" and resume_command is None:
                    # 10/10 Scheme: Recency Bias System Override.
                    # Since we keep the parent's SystemMessage to hit the cache, we must override the persona here.
                    persona_desc = config.system_prompt or "Assistant"
                    system_override = (
                        f"\n\n[System Override] Ignore previous global role settings in the history. "
                        f"Your new designated role for this task is: {persona_desc}. "
                        f"Your specific task is: {task_description}\n\n" + _HANDOVER_PROTOCOL_PROMPT
                    )
                    query = system_override

                async for event in child_agent.run(
                    query=query,
                    chat_history=chat_history,
                    context=context,
                    steering_token=steering_token,
                    cancel_token=cancel_token,
                ):
                    if cancel_flags.get(task_id, False):
                        await leave_cancelled("Cancel flag detected")

                    event_type = event.get("type")
                    if event_type == AgentEventType.CANCELLED.value:
                        # The stream ends by itself right after this event; the exit waits for that so the run unwinds first.
                        run_cancelled = True
                    if event_type == AgentEventType.MESSAGE.value and not isinstance(event.get("data"), str):
                        # The parent reads this answer as a tool result, so a payload that is not text is rendered as text.
                        event = {**event, "data": str(event.get("data", ""))}
                    answer.feed(event)

                    if event_type == AgentEventType.ERROR.value:
                        exc = MyrmLLMError(
                            error_code=FailoverReason.UNKNOWN,
                            default_msg=f"Subagent error: {event.get('error', 'Unknown error')}",
                        )
                        raise exc
                    if event_type != AgentEventType.MESSAGE.value:
                        await event_forwarder.handle_event(event)

                    event_forwarder.check_budget()

                raw_result = answer.text
            except Exception as exc:
                attach_partial_output(exc, answer.text)
                raise

        if run_cancelled:
            # What the child said before the cut is not its answer; the work it did still counts against the parent.
            if parent_tracker and child_agent.last_run_stats:
                merge_child_stats(parent_tracker, child_agent.last_run_stats)
            await leave_cancelled("Run was cancelled")

        # Check if child was interrupted (e.g. for approval)
        is_interrupted = False
        payload = None
        # NOTE: checkpointer.aget() returns a raw checkpoint dict (not a
        # StateSnapshot) in langgraph 1.2.x — it never exposes `next`/`tasks`.
        # Interrupt detection must go through the compiled graph's aget_state()
        # which merges pending writes (interrupt payloads) into tasks.
        graph = getattr(child_agent, "_agent", None)
        if graph is not None and getattr(graph, "aget_state", None):
            try:
                snapshot = await graph.aget_state({"configurable": {"thread_id": task_id}})
                if snapshot is not None and getattr(snapshot, "tasks", None):
                    for task in snapshot.tasks:
                        for intr in getattr(task, "interrupts", []):
                            val = getattr(intr, "value", None)
                            if val:
                                is_interrupted = True
                                payload = val
                                break
                        if payload:
                            break
            except Exception as e:
                logger.warning("[subagent:%s] Failed to check interrupt state: %s", task_id, e)

        duration = time.time() - start_time
        child_usage = child_agent.last_run_stats.token_usage if child_agent.last_run_stats else None

        if is_interrupted:
            action_type = payload.get("action_type") if isinstance(payload, dict) else None

            if action_type == "swarm_fission":
                logger.info(
                    "[subagent:%s] Yielded for Swarm Fission via GraphInterrupt.",
                    task_id,
                )
                return SubAgentResult(
                    success=True,
                    task_id=task_id,
                    agent_type=agent_type,
                    status=SubAgentStatus.YIELDED,
                    payload=payload,
                    checkpoint_data={"thread_id": task_id},
                    token_usage=child_usage,
                    duration_seconds=duration,
                    completed_at=time.time(),
                    trace_id=trace_id,
                )
            else:
                logger.info(
                    "[subagent:%s] Suspended for UI approval via GraphInterrupt.",
                    task_id,
                )
                return SubAgentResult(
                    success=True,
                    task_id=task_id,
                    agent_type=agent_type,
                    status=SubAgentStatus.PENDING_APPROVAL,
                    payload=payload,
                    token_usage=child_usage,
                    duration_seconds=duration,
                    completed_at=time.time(),
                    trace_id=trace_id,
                )

        # Parse handover BEFORE vault/truncate so we can strip the raw block
        # from the result string — the structured handover_state carries the data.
        handover_state = _parse_handover_state(raw_result, task_id)
        if handover_state is not None:
            raw_result = re.sub(
                r"<handover>.*?(?:</handover>|$)",
                "",
                raw_result,
                count=1,
                flags=re.DOTALL | re.IGNORECASE,
            ).rstrip()

        final_result = _auto_vault_or_truncate(
            raw_result,
            config,
            context,
            task_id,
            agent_type,
        )

        if parent_tracker and child_agent.last_run_stats:
            merge_child_stats(parent_tracker, child_agent.last_run_stats)

        child_taint = get_taint_tracker()
        if child_taint.is_tainted:
            for label in child_taint.labels:
                parent_taint.record(label)
            logger.debug(
                "[subagent:%s] Propagated taint labels to parent: %s",
                task_id,
                sorted(child_taint.labels),
            )

            taint_warning = (
                f"[SECURITY WARNING] This subagent operated in a tainted context "
                f"(labels: {', '.join(sorted(child_taint.labels))}). "
                f"Verify the following result independently before acting on it.\n\n"
            )
            final_result = taint_warning + final_result

        result = SubAgentResult(
            success=True,
            task_id=task_id,
            agent_type=agent_type,
            result=final_result,
            token_usage=child_usage,
            duration_seconds=duration,
            completed_at=time.time(),
            status=SubAgentStatus.COMPLETED,
            trace_id=trace_id,
            handover_state=handover_state,
        )
        total_tokens = child_usage.total_tokens if child_usage else 0
        logger.info(
            "[subagent:%s] Completed in %.1fs, tokens=%d, tools_called=%d",
            task_id,
            duration,
            total_tokens,
            event_forwarder.tool_count,
        )
        return result
