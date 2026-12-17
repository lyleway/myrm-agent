"""What a turn has spent against its goal budget, and what the stream says about the goal.

[INPUT]
- app.schemas.streaming::SSEEnvelope (POS: envelope every SSE chunk is serialised through)
- app.services.agent.goals.goal_registry::GoalRegistry (POS: finds the goal provider of a chat)
- app.services.agent.stream_session.stream_notices::budget_exhausted_notice (POS: the pause message in the chat's language)
- app.services.agent.stream_session.stream_session_types::AgentStreamSession (POS: per-turn session holding the goal provider, the cancel token and the collector)
- app.services.infra.system_notification::SystemNotificationService (POS: persists the budget-exhausted notification)
- myrm_agent_harness.agent.goals.types::GoalStatus (POS: lifecycle states of a goal)
- myrm_agent_harness.utils.runtime.cancellation::CancelReason (POS: why a turn was cancelled)

[OUTPUT]
- TurnMeter: running totals of a streaming turn (estimated tokens, cost) and whether its goal budget ran out
- live_goal_budget_chunks: re-read the active goal's budget mid-stream; on exhaustion cancel the turn and emit the goal card and the pause notice
- message_end_goal_chunks: attach the chat's latest goal to a ``message_end`` event and, if its budget ran out, emit the pause notice

[POS]
The goal-budget half of the stream loop: ``stream_loop`` feeds it every chunk and stops when it says the budget is spent.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass

from myrm_agent_harness.utils.runtime.cancellation import CancelReason

from app.schemas.streaming import SSEEnvelope
from app.services.agent.stream_session.stream_notices import budget_exhausted_notice
from app.services.agent.stream_session.stream_session_types import AgentStreamSession

logger = logging.getLogger(__name__)

# The goal budget is re-read once the turn has grown by this many characters / tokens since the last read.
_REPORT_EVERY_TOKENS = 20


@dataclass
class TurnMeter:
    """What the stream can tell a turn has used so far: the estimate behind the live goal budget."""

    estimated_tokens: int = 0
    last_reported_tokens: int = 0
    cost_usd: float = 0.0
    budget_exhausted: bool = False

    def observe(self, chunk: str | dict[str, object]) -> None:
        """Fold one streamed chunk into the running totals."""
        if not isinstance(chunk, dict):
            return
        kind = chunk.get("type")
        if kind == "message":
            text = chunk.get("data", "")
            if isinstance(text, str):
                self.estimated_tokens += len(text)
        elif kind == "token_usage":
            data_val = chunk.get("data", {})
            if isinstance(data_val, dict):
                cost_val = data_val.get("cost_usd")
                if isinstance(cost_val, (int, float)) and cost_val > 0:
                    self.cost_usd += cost_val
                usage = data_val.get("usage", {})
                if isinstance(usage, dict):
                    total = usage.get("total_tokens")
                    if isinstance(total, (int, float)):
                        self.estimated_tokens = max(self.estimated_tokens, int(total))

    def report_due(self) -> bool:
        """True once the turn has grown enough since the last goal read; the read then counts as taken."""
        if self.estimated_tokens - self.last_reported_tokens < _REPORT_EVERY_TOKENS:
            return False
        self.last_reported_tokens = self.estimated_tokens
        return True


async def live_goal_budget_chunks(session: AgentStreamSession, meter: TurnMeter) -> AsyncGenerator[str, None]:
    """Re-read the active goal's budget against the turn's running total.

    Once the budget is spent the turn is cancelled, the goal card and the pause notice are emitted and
    ``meter.budget_exhausted`` tells the loop to stop streaming.
    """
    provider = session.goal_provider
    chat_id = session.request.chat_id
    if provider is None or not chat_id:
        return

    active_goal = await provider.get_active_goal(chat_id)
    if active_goal and active_goal.budget:
        current_total = active_goal.tokens_used + meter.estimated_tokens
        max_tokens = active_goal.budget.max_tokens

        from myrm_agent_harness.agent.goals.types import GoalStatus

        if max_tokens is not None and current_total >= max_tokens and active_goal.status != GoalStatus.BUDGET_LIMITED:
            logger.warning(f"🎯 Real-time circuit breaker triggered! Estimated tokens: {current_total} >= {max_tokens}")
            await provider.update_status(active_goal.goal_id, GoalStatus.BUDGET_LIMITED)
            active_goal.status = GoalStatus.BUDGET_LIMITED
            session.cancel_token.cancel(CancelReason.USER_CANCELLED)  # Using USER_CANCELLED as a fallback

        incremental_goal_status = {
            "goal_id": active_goal.goal_id,
            "objective": active_goal.objective,
            "ui_summary": active_goal.ui_summary,
            "status": active_goal.status.value,
            "tokens_used": current_total,
            "time_used_seconds": active_goal.time_used_seconds,
            "turns_used": active_goal.turns_used,
            "constraints": active_goal.constraints or [],
            "acceptance_criteria": active_goal.acceptance_criteria or [],
            "budget": {
                "max_tokens": active_goal.budget.max_tokens,
                "max_usd": active_goal.budget.max_usd,
                "max_time_seconds": active_goal.budget.max_time_seconds,
                "max_turns": active_goal.budget.max_turns,
            },
        }

        yield SSEEnvelope.from_any(
            {
                "type": "goal_status",
                "messageId": session.params.message_id,
                "data": incremental_goal_status,
            }
        ).to_sse_chunk()

        if active_goal.status == GoalStatus.BUDGET_LIMITED:
            warning_msg = budget_exhausted_notice(session)
            yield SSEEnvelope.from_any(
                {
                    "type": "message",
                    "messageId": session.params.message_id,
                    "data": warning_msg,
                }
            ).to_sse_chunk()
            session.collector.feed_sse(warning_msg)

            try:
                from app.services.infra.system_notification import (
                    SystemNotificationService,
                )

                await SystemNotificationService.create_notification(
                    title="Goal budget exhausted",
                    message=f"The agent session paused after reaching its token budget ({active_goal.budget.max_tokens} tokens). Add budget in the chat to resume.",
                    type="warning",
                    source="goal_budget",
                    meta_data={
                        "chat_id": chat_id,
                        "goal_id": active_goal.goal_id,
                        "i18n_title_key": "notifications.goalBudgetLimited",
                        "i18n_message_key": "Goal.budgetExhaustedMessage",
                    },
                )
            except Exception as e:
                logger.error(f"Failed to create system notification: {e}")

            meter.budget_exhausted = True


async def message_end_goal_chunks(chunk: dict[str, object], session: AgentStreamSession) -> AsyncGenerator[str, None]:
    """Attach the chat's latest goal to the ``message_end`` event; a goal whose budget ran out also gets the pause notice."""
    chat_id = session.request.chat_id
    if not chat_id:
        return

    from app.services.agent.goals.goal_registry import (
        GoalRegistry,
    )

    provider = GoalRegistry.get_provider(chat_id)
    if provider:
        latest = await provider.get_latest_goal(chat_id)
        if latest:
            goal_payload: dict[str, object] = {
                "goal_id": latest.goal_id,
                "objective": latest.objective,
                "ui_summary": latest.ui_summary,
                "status": latest.status.value,
                "tokens_used": latest.tokens_used,
                "time_used_seconds": latest.time_used_seconds,
                "turns_used": latest.turns_used,
                "constraints": latest.constraints or [],
                "acceptance_criteria": latest.acceptance_criteria or [],
                "reason": latest.metadata.get("pause_reason"),
                "budget": (
                    {
                        "max_tokens": latest.budget.max_tokens,
                        "max_usd": latest.budget.max_usd,
                        "max_time_seconds": latest.budget.max_time_seconds,
                        "max_turns": latest.budget.max_turns,
                    }
                    if latest.budget
                    else None
                ),
            }
            deliverables = latest.metadata.get("deliverables")
            if deliverables:
                goal_payload["deliverables"] = deliverables
            chunk["goal_status"] = goal_payload
            if latest.status.value == "budget_limited":
                # 1. Yield a message chunk to the chat
                warning_msg = budget_exhausted_notice(session)
                yield SSEEnvelope.from_any(
                    {
                        "type": "message",
                        "messageId": session.params.message_id,
                        "data": warning_msg,
                    }
                ).to_sse_chunk()
                session.collector.feed_sse(warning_msg)

                # 2. Persist system notification
                try:
                    from app.services.infra.system_notification import (
                        SystemNotificationService,
                    )

                    await SystemNotificationService.create_notification(
                        title="Goal budget exhausted",
                        message="The task paused after exhausting its budget. Add budget to continue.",
                        type="warning",
                        source="goal_budget",
                        meta_data={
                            "chat_id": chat_id,
                            "goal_id": latest.goal_id,
                            "action_url": f"/{chat_id}",
                            "i18n_title_key": "notifications.goalBudgetLimited",
                            "i18n_message_key": "Goal.budgetExhaustedMessage",
                        },
                    )
                except Exception as e:
                    logger.error(f"Failed to create budget limit notification: {e}")
