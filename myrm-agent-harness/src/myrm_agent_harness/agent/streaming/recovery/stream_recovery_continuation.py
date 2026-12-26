"""Streaming steering, subagent, and goal continuation mixin.

[INPUT]
- agent.goals.continuation::check_continuation (POS: goal continuation verdict builder)
- agent.streaming.recovery.goal_session::goal_session_id (POS: goal lookup key of a run)
- agent.streaming.recovery.stream_recovery_redrive::StreamRedriveMixin (POS: the re-run input shared by fresh and resumed turns)
- agent.streaming.types::AgentEventType (POS: streaming event type constants)

[OUTPUT]
- StreamContinuationRecoveryMixin: handles steering/redirect on fresh and resumed turns (with partial AIMessage preservation), subagent completion events, and goal continuation.

[POS]
Streaming continuation layer. Handles external steering/redirect, subagent notifications, and goal lifecycle continuation without changing prompt-cache behavior.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

from langchain_core.messages import HumanMessage
from langgraph.types import Command

from myrm_agent_harness.agent.streaming.recovery.goal_session import goal_session_id
from myrm_agent_harness.agent.streaming.recovery.stream_recovery_redrive import StreamRedriveMixin
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.utils.logger_utils import get_agent_logger

if TYPE_CHECKING:
    from langchain_core.messages import AIMessage, AnyMessage, BaseMessage

    from myrm_agent_harness.agent.goals.types import Goal, GoalExecutionSummary
    from myrm_agent_harness.agent.streaming.stream_compactor import StreamCompactor
    from myrm_agent_harness.agent.streaming.stream_executor import StreamContext

logger = get_agent_logger(__name__)

_BACKGROUND_RECOVERY_TASKS: set[asyncio.Future[None]] = set()


def _track_background_recovery_task(task: asyncio.Future[None]) -> None:
    """Keep recovery side-effect tasks alive and report their failures."""
    _BACKGROUND_RECOVERY_TASKS.add(task)
    task.add_done_callback(_handle_background_recovery_task_done)


def _handle_background_recovery_task_done(task: asyncio.Future[None]) -> None:
    _BACKGROUND_RECOVERY_TASKS.discard(task)
    try:
        task.result()
    except asyncio.CancelledError:
        return
    except Exception:
        logger.exception("Stream recovery background task failed")


class StreamContinuationRecoveryMixin(StreamRedriveMixin):
    """Continuation-related stream recovery handlers."""

    _ctx: StreamContext
    _compactor: StreamCompactor
    streaming_final_answer: bool
    _partial_text_buffer: str
    _redirect_partial: AIMessage | None

    async def _handle_steering(self, collected_messages: list[BaseMessage]) -> bool:
        """Handle steering injection and trigger a new turn when needed.

        For redirect scenarios (mid-stream interruption), preserves the partial
        AI response text as an AIMessage so that the LLM context remains consistent
        with what the user has already seen. A resumed turn continues from its thread, which already holds what
        the turn produced; the cut partial reply is the one message it does not, so that alone is carried.
        """
        ctx = self._ctx
        if ctx.stats.was_cancelled or ctx.steering_token is None:
            return False

        if not (ctx.steering_token.steering_applied or ctx.steering_token.has_pending):
            return False

        all_steering = ctx.steering_token.collect_all_steering_messages()
        if not all_steering:
            return False

        is_redirect = ctx.steering_token.redirect_requested
        partial = self._redirect_partial
        self._redirect_partial = None

        logger.warning(
            " %s: injecting %d message(s) for new turn",
            "Redirect" if is_redirect else "Steering",
            len(all_steering),
        )
        if isinstance(ctx.agent_input, Command):
            carried: list[BaseMessage] = [partial] if partial is not None else []
        else:
            carried = collected_messages
        self._redrive_with_messages(carried, [HumanMessage(content=text) for text in all_steering])

        event_type = AgentEventType.REDIRECTED if is_redirect else AgentEventType.STEERING
        await self._compactor.put(
            {
                "type": event_type.value,
                "data": {
                    "count": len(all_steering),
                    "messages": [text[:200] for text in all_steering],
                    "partial_preserved": is_redirect and partial is not None,
                },
                "messageId": ctx.message_id,
            }
        )
        return True

    async def _close_steering(self, collected_messages: list[BaseMessage]) -> bool:
        """The turn's last steering check: close the token to new messages unless one is already waiting.

        A message accepted after the handlers looked would otherwise be reported as taken and never read. Returns
        True when one got in first: it is injected and the turn runs once more.
        """
        token = self._ctx.steering_token
        if token is None or token.close_if_idle():
            return False
        return await self._handle_steering(collected_messages)

    async def _handle_subagent_notifications(self, collected_messages: list[BaseMessage]) -> bool:
        """Drain subagent completion notifications and emit SSE event."""
        ctx = self._ctx
        if ctx.stats.was_cancelled or ctx.drain_subagent_notifications is None:
            return False

        if isinstance(ctx.agent_input, Command):
            return False

        merged_text = ctx.drain_subagent_notifications()
        if not merged_text:
            return False

        logger.info(
            " Subagent completion detected - emitting SSE event only",
            extra={"notification_preview": merged_text[:100]},
        )

        await self._compactor.put(
            {
                "type": AgentEventType.SUBAGENT_COMPLETION.value,
                "data": merged_text,
                "messageId": ctx.message_id,
            }
        )
        return False

    async def _handle_goal_continuation(
        self,
        collected_messages: list[BaseMessage],
        tools_called_this_turn: bool,
        net_tokens_this_turn: int,
        cost_this_turn: float,
        time_this_turn_seconds: int,
        *,
        segment_round_capped: bool = False,
    ) -> bool:
        """Check if the active goal should automatically continue to the next turn."""
        ctx = self._ctx
        goal_provider = ctx.goal_provider

        if not goal_provider:
            return False

        if isinstance(ctx.agent_input, Command):
            return False

        from myrm_agent_harness.agent.goals.continuation import check_continuation

        session_id = goal_session_id(ctx)
        decision = await check_continuation(
            goal_provider=goal_provider,
            session_id=session_id,
            cancel_token=ctx.cancel_token,
            steering_token=ctx.steering_token,
            collected_messages=collected_messages,
            tools_called_this_turn=tools_called_this_turn,
            net_tokens_this_turn=net_tokens_this_turn,
            cost_this_turn=cost_this_turn,
            time_this_turn_seconds=time_this_turn_seconds,
            segment_round_capped=segment_round_capped,
        )

        goal = None
        if decision.verdict != "no_goal":
            goal = await goal_provider.get_latest_goal(session_id)
            goal_data: dict[str, object] = {}
            summary: GoalExecutionSummary | None = None
            if goal:
                if decision.verdict in ("done", "budget", "convergence"):
                    summary = self._assemble_execution_summary(goal)
                    goal.metadata["execution_summary"] = summary.to_dict()
                goal_data = goal.to_dict()
            goal_data["verdict"] = decision.verdict
            goal_data["reason"] = decision.reason
            goal_data["should_continue"] = decision.should_continue

            await self._compactor.put(
                {
                    "type": AgentEventType.GOAL_STATUS.value,
                    "data": goal_data,
                    "messageId": ctx.message_id,
                }
            )

        if decision.should_continue:
            messages_dict = ctx.agent_input
            messages = cast(list["BaseMessage"], messages_dict.get("messages", []))
            messages.clear()
            messages.extend(collected_messages)
            messages_dict["messages"] = cast("list[AnyMessage]", messages)
            self.streaming_final_answer = False
            return True

        if decision.verdict in ("done", "budget", "convergence") and ctx.on_goal_terminal and goal and summary:
            _track_background_recovery_task(
                asyncio.ensure_future(ctx.on_goal_terminal(goal, list(collected_messages), summary))
            )

        # loop_restart: trigger a new agent stream with fresh context
        if decision.verdict == "loop_restart" and goal and ctx.on_loop_restart:
            _track_background_recovery_task(asyncio.ensure_future(ctx.on_loop_restart(session_id, goal)))

        return False

    def _assemble_execution_summary(self, goal: Goal) -> GoalExecutionSummary:
        """Assemble GoalExecutionSummary from LoopGuard records and Goal accounting."""
        from myrm_agent_harness.agent.goals.types import GoalExecutionSummary
        from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import (
            get_loop_guard,
        )
        from myrm_agent_harness.agent.security.guards.loop_guard import (
            SuccessLevel,
            ToolGroup,
            VerificationCategory,
        )
        from myrm_agent_harness.agent.security.guards.loop_guard.types import (
            TOOL_SEMANTIC_MAP,
        )

        guard = get_loop_guard()
        records = guard.recorded_calls()

        files: set[str] = set()
        verifications: list[dict[str, object]] = []
        browser_checks = 0

        for rec in records:
            group = TOOL_SEMANTIC_MAP.get(rec.tool_name, ToolGroup.OTHER)

            if group == ToolGroup.WRITE:
                path = str(rec.args.get("path", ""))
                if path:
                    files.add(path)
            elif group == ToolGroup.BROWSER:
                browser_checks += 1
            elif rec.verification_type is not None:
                cmd = str(rec.args.get("command", rec.tool_name))
                if rec.success_level == SuccessLevel.EMPTY_OK and rec.verification_type == VerificationCategory.TEST:
                    passed = False
                    cmd += " (empty: no tests executed)"
                else:
                    passed = rec.success_level is not None and rec.success_level != SuccessLevel.FAILURE
                verifications.append({"cmd": cmd, "passed": passed})

        return GoalExecutionSummary(
            files_modified=tuple(sorted(files)),
            verifications=tuple(verifications),
            browser_checks=browser_checks,
            total_tokens=goal.tokens_used,
            total_cost_usd=goal.cost_usd,
            execution_duration_s=float(goal.time_used_seconds),
            turns_used=goal.turns_used,
        )


__all__ = ["StreamContinuationRecoveryMixin"]
