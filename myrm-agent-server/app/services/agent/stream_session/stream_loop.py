"""Main agent SSE stream loop.

[INPUT]
- app.services.agent.stream_session.stream_session_types::AgentStreamSession
- app.services.agent.stream_session.stream_lane_factory (POS: lane constructors)
- app.services.agent.stream_session.stream_chunk_probes (POS: first-visible-text and hidden-reasoning checks)
- app.services.agent.stream_session.stream_goal_budget (POS: running totals of the turn and the goal-budget stop)
- app.services.agent.stream_session.stream_message_end (POS: fields the stream adds to a turn's message_end)
- app.services.agent.stream_session.stream_notices (POS: what a turn stopped by the privacy ladder or the semantics gate tells the reader)

[OUTPUT]
- iter_agent_stream_chunks(): async SSE chunk generator with routing, approval/clarification timeout detection, compression, and end-to-end TTFT sampling

[POS]
Core streaming loop: routes to fast / reasoning / wiki-knowledge lanes, handles approval
timeouts, compression exhaustion, workflow escalation, and context overflow reset.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import AsyncGenerator, AsyncIterable
from dataclasses import dataclass
from functools import partial

from myrm_agent_harness.api.security import (
    MissingSemanticsBlockedError,
    PrivacyFailClosedViolationError,
)

from app.schemas.streaming import SSEEnvelope
from app.services.agent.stream_session.lanes.wiki_knowledge_lane import (
    create_wiki_knowledge_lane_stream,
)
from app.services.agent.stream_session.lazy_session_gate import (
    commit_lazy_session_barrier,
    is_active_generation_chunk,
)
from app.services.agent.stream_session.stream_chunk_probes import (
    capture_stream_ttft_if_needed,
    is_reasoning_hidden,
)
from app.services.agent.stream_session.stream_goal_budget import (
    TurnMeter,
    live_goal_budget_chunks,
    message_end_goal_chunks,
)
from app.services.agent.stream_session.stream_lane_factory import (
    create_fast_lane_stream,
)
from app.services.agent.stream_session.stream_message_end import stamp_message_end
from app.services.agent.stream_session.stream_notices import (
    missing_semantics_blocked_chunks,
    privacy_blocked_chunks,
)
from app.services.agent.stream_session.stream_session_types import AgentStreamSession
from app.services.agent.stream_session.workflow_escalation import (
    should_auto_escalate_workflow_for_session,
    should_bypass_dw_for_admission,
    should_suggest_workflow_for_session,
)
from app.services.agent.streaming import ai_agent_service_stream
from app.services.agent.streaming_support.sse_helpers import (
    extract_approval_timeout,
    extract_clarification_required,
    is_compression_exhausted,
)
from app.services.wiki.wiki_query_intent import should_use_wiki_knowledge_lane

logger = logging.getLogger(__name__)


def _dynamic_workflow_unattended(params: object) -> bool:
    """Auto-approve DW plan_confirm when YOLO or plan confirm is disabled in security config."""
    raw = getattr(params, "security_config_raw", None)
    if not isinstance(raw, dict):
        return False
    yolo_enabled = bool(raw.get("yolo_mode_enabled") or raw.get("yoloModeEnabled"))
    plan_confirm_enabled = bool(raw.get("plan_confirm_enabled") or raw.get("planConfirmEnabled"))
    return yolo_enabled or not plan_confirm_enabled


@dataclass
class ApprovalTimeoutHolder:
    value: dict[str, object] | None = None


@dataclass
class ClarificationTimeoutHolder:
    """Tracks a pending Web HITL clarification interrupt."""

    pending: bool = False


def _cancelled_chunk(session: AgentStreamSession) -> str:
    """Wind a cancelled turn down and return its ``agent_cancelled`` chunk, which the collector has seen.

    The collector builds the stored turn: without the event a stopped reply is stored as if it had finished. The
    background jobs of the chat keep running through a Stop; only deleting the chat ends them.
    """
    logger.warning(
        "Agent cancelled: message_id=%s, reason=%s",
        session.params.message_id,
        session.cancel_token.cancel_reason,
    )
    cancel_event = {
        "type": "agent_cancelled",
        "messageId": session.params.message_id,
        "data": {"reason": str(session.cancel_token.cancel_reason)},
    }
    cancel_chunk = SSEEnvelope.from_any(cancel_event).to_sse_chunk()
    session.collector.feed_sse(cancel_chunk)
    return cancel_chunk


async def iter_agent_stream_chunks(
    session: AgentStreamSession,
    approval: ApprovalTimeoutHolder,
    clarification: ClarificationTimeoutHolder,
) -> AsyncGenerator[str, None]:
    if session.request.resume_value is None:
        preview = session.extra_context.get("memory_brief_preview") if isinstance(session.extra_context, dict) else None
        if isinstance(preview, dict):
            yield SSEEnvelope.from_any(
                {
                    "type": "memory_brief",
                    "messageId": session.params.message_id,
                    "data": preview,
                }
            ).to_sse_chunk()

    stream: AsyncIterable[str | dict[str, object]]
    agent_config = getattr(session.request, "agent_config", None)
    orchestration_mode = getattr(agent_config, "orchestration_mode", None) if agent_config else None
    use_workflow_requested = bool(
        getattr(session.request, "use_workflow", False) or (agent_config is not None and orchestration_mode == "orchestrated")
    )
    if (use_workflow_requested or getattr(session.request, "workflow_template_id", None)) and not should_bypass_dw_for_admission(
        session
    ):
        from app.services.agent.stream_session.stream_lane_factory import (
            create_dynamic_workflow_stream,
        )

        logger.info(
            "Dynamic Workflow Engine activated for message_id=%s template_id=%s orchestration_mode=%s",
            session.params.message_id,
            getattr(session.request, "workflow_template_id", None),
            orchestration_mode,
        )
        dw_stream = create_dynamic_workflow_stream(
            session.params,
            session.cancel_token,
            (session.request.resume_value if isinstance(getattr(session.request, "resume_value", None), dict) else None),
            workflow_template_id=getattr(session.request, "workflow_template_id", None),
            workflow_template_args=getattr(session.request, "workflow_template_args", None),
            unattended=_dynamic_workflow_unattended(session.params),
        )
        stream = await dw_stream if inspect.iscoroutine(dw_stream) else dw_stream
    elif (
        session.request.resume_value is None
        and not use_workflow_requested
        and not session.request.workflow_template_id
        and should_auto_escalate_workflow_for_session(session)
    ):
        from app.services.agent.stream_session.stream_lane_factory import (
            create_dynamic_workflow_stream,
        )

        logger.info(
            "Dynamic Workflow Engine auto-escalated for message_id=%s",
            session.params.message_id,
        )
        dw_stream = create_dynamic_workflow_stream(
            session.params,
            session.cancel_token,
            None,
            workflow_template_id=None,
            workflow_template_args=None,
            unattended=_dynamic_workflow_unattended(session.params),
        )
        stream = await dw_stream if inspect.iscoroutine(dw_stream) else dw_stream
    elif (
        session.routing_tier == "simple"
        and session.request.blueprint_id is None
        and not session.request.mention_references
        and session.request.resume_value is None
        and session.request.action_mode == "fast"
        and not session.request.ephemeral_subagents
        and not session.params.enable_web_search
    ):
        logger.info(f"🚀 Fast Lane activated for message_id={session.params.message_id}")
        stream = create_fast_lane_stream(session.params, session.cancel_token)
    elif should_use_wiki_knowledge_lane(session):
        logger.info(
            "Wiki Knowledge Lane activated for message_id=%s",
            session.params.message_id,
        )
        stream = create_wiki_knowledge_lane_stream(session.params, session.cancel_token)
    else:
        if (
            session.request.resume_value is None
            and not session.request.use_workflow
            and should_suggest_workflow_for_session(session)
        ):
            logger.info(f"💡 Workflow suggestion emitted for message_id={session.params.message_id}")
            yield SSEEnvelope.from_any(
                {
                    "type": "status",
                    "messageId": session.params.message_id,
                    "step_key": "workflow_suggestion",
                    "data": {
                        "phase": "workflow_suggestion",
                        "status": "suggested",
                        "routing_tier": session.routing_tier,
                    },
                }
            ).to_sse_chunk()

        stream = ai_agent_service_stream(
            params=session.params,
            cancel_token=session.cancel_token,
            steering_token=session.steering_token,
            extra_context=session.extra_context,
            commit_pending_session=partial(commit_lazy_session_barrier, session),
        )

    meter = TurnMeter()

    from app.services.agent.stream_session.phase_stepper import PhaseTransitionTracker

    phase_tracker = PhaseTransitionTracker(message_id=session.params.message_id, locale=getattr(session.params, "locale", None))
    initial_phase_event = phase_tracker.emit_initial_if_needed()
    if initial_phase_event:
        yield SSEEnvelope.from_any(initial_phase_event).to_sse_chunk()

    try:
        async for chunk in stream:
            transition_event = phase_tracker.on_chunk(chunk)
            if transition_event:
                yield SSEEnvelope.from_any(transition_event).to_sse_chunk()

            if isinstance(chunk, dict):
                if chunk.get("type") == "reasoning" and is_reasoning_hidden(session):
                    continue
                capture_stream_ttft_if_needed(session=session, chunk=chunk)

            if (
                session.pending_session_draft is not None
                and not session.pending_session_draft.committed
                and is_active_generation_chunk(chunk)
            ):
                await commit_lazy_session_barrier(session)

            if session.cancel_token.is_cancelled:
                yield _cancelled_chunk(session)
                break

            meter.observe(chunk)

            if session.goal_provider and session.request.chat_id and meter.report_due():
                async for goal_chunk in live_goal_budget_chunks(session, meter):
                    yield goal_chunk
                if meter.budget_exhausted:
                    break

            if isinstance(chunk, str):
                sse_chunk = chunk if chunk.startswith("data: ") else f"data: {chunk}\n\n"
            else:
                try:
                    # Forward rate_limit_warning directly
                    if isinstance(chunk, dict) and chunk.get("type") == "rate_limit_warning":
                        chunk["messageId"] = session.params.message_id

                    if isinstance(chunk, dict) and chunk.get("messageId") is None:
                        chunk["messageId"] = session.params.message_id

                    # Inject goal_status into message_end and handle budget exhausted
                    if isinstance(chunk, dict) and chunk.get("type") == "message_end":
                        stamp_message_end(chunk=chunk, session=session, cost_usd=meter.cost_usd)
                        async for goal_chunk in message_end_goal_chunks(chunk, session):
                            yield goal_chunk

                    envelope = SSEEnvelope.from_any(chunk)
                    sse_chunk = envelope.to_sse_chunk()
                except Exception as e:
                    logger.error("SSEEnvelope serialization failed: %s", e, exc_info=True)
                    sse_chunk = f"data: {str(chunk)}\n\n"

            session.collector.feed_sse(sse_chunk)
            if extract_clarification_required(sse_chunk):
                clarification.pending = True
            updated = extract_approval_timeout(sse_chunk)
            if updated is not None:
                approval.value = updated
                if session.request.chat_id:
                    from app.services.agent.streaming_support.multiplexer import (
                        WorkspaceMultiplexer,
                    )

                    WorkspaceMultiplexer.get().publish_session_status(session.request.chat_id, "awaiting_approval")

            if is_compression_exhausted(sse_chunk) and session.request.chat_id and session.request.resume_value is None:
                from app.platform_utils import get_session_factory
                from app.services.chat.chat_service import ChatService

                try:
                    session_factory = get_session_factory()
                    async with session_factory() as _db:
                        result = await ChatService.undo_last_turn(session.request.chat_id)
                        if result.success and result.deleted_count > 0:
                            logger.warning(
                                "🧹 Compression exhausted: removed %d message(s) from chat %s to prevent death loop",
                                result.deleted_count,
                                session.request.chat_id,
                            )
                except Exception as undo_err:
                    logger.error(
                        "Failed to undo last turn after compression exhaustion: %s",
                        undo_err,
                    )

                reset_event = {
                    "type": "context_overflow_reset",
                    "messageId": session.params.message_id,
                    "data": {"chat_id": session.request.chat_id},
                    "terminal_code": "context_overflow_after_compaction",
                }
                yield SSEEnvelope.from_any(reset_event).to_sse_chunk()

            yield sse_chunk
        else:
            # The stream ended without handing over a chunk after the Stop, so the check above never ran. A turn that said
            # how it ended (``message_end``) stays as it said.
            if session.cancel_token.is_cancelled and session.collector.completion_status is None:
                yield _cancelled_chunk(session)
    except Exception as stream_err:
        if isinstance(stream_err, PrivacyFailClosedViolationError):
            for notice in privacy_blocked_chunks(session, stream_err):
                yield notice
            return
        if isinstance(stream_err, MissingSemanticsBlockedError):
            for notice in missing_semantics_blocked_chunks(session, stream_err):
                yield notice
            return
        raise
