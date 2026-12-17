"""Fields the stream adds to a turn's ``message_end`` event.

[INPUT]
- app.services.agent.memory_brief_telemetry::enqueue_memory_brief_status_telemetry (POS: queues the memory brief status for telemetry)
- app.services.agent.stream_session._memory_status_helpers (POS: builds, enriches and observes the memory brief status payload)
- app.services.agent.stream_session.stream_lane_factory::_inject_wu_consumed (POS: adds the work units the turn consumed)
- app.services.agent.stream_session.stream_session_types::AgentStreamSession (POS: per-turn session holding the collector, the extra context and the first-text latency)
- myrm_agent_harness.api.hooks::get_memory_runtime_budget, get_memory_runtime_injection (POS: memory budget and injection the finished turn used)

[OUTPUT]
- stamp_message_end: put the cost, first-text latency, work units, citations, memory brief status and prewarm outcome on the event

[POS]
Everything the stream knows about a finished turn that the agent's own ``message_end`` does not carry.
"""

from __future__ import annotations

import logging
import re

from app.services.agent.memory_brief_telemetry import (
    enqueue_memory_brief_status_telemetry,
)
from app.services.agent.stream_session._memory_status_helpers import (
    build_memory_brief_status_payload,
    enrich_memory_brief_status_with_session_ephemeral_deltas,
    observe_memory_brief_status_payload,
)
from app.services.agent.stream_session.stream_session_types import AgentStreamSession

logger = logging.getLogger(__name__)
_CITATION_PATTERN = re.compile(r"<cite:([^>]+)>")


def _inject_message_end_memory_insights(
    *,
    chunk: dict[str, object],
    session: AgentStreamSession,
) -> None:
    citations: list[str] = []
    try:
        content = session.collector.content
        if isinstance(content, str):
            matches = _CITATION_PATTERN.findall(content)
            if matches:
                citations = list(dict.fromkeys(matches))
    except Exception as e:
        logger.warning("Failed to extract citations: %s", e)
    if citations:
        chunk["citations"] = citations

    preview = session.extra_context.get("memory_brief_preview") if isinstance(session.extra_context, dict) else None
    if isinstance(preview, dict):
        snapshot_id = preview.get("snapshot_id")
        if isinstance(snapshot_id, str) and snapshot_id.strip():
            chunk["memory_brief_snapshot_id"] = snapshot_id.strip()
    brief_status = session.extra_context.get("memory_brief_status") if isinstance(session.extra_context, dict) else None

    budget = None
    injection = None
    try:
        from myrm_agent_harness.api.hooks import (
            get_memory_runtime_budget,
            get_memory_runtime_injection,
        )
    except Exception as e:
        logger.warning("Failed to import memory runtime hooks: %s", e)
    else:
        try:
            budget = get_memory_runtime_budget()
        except Exception as e:
            logger.warning("Failed to read memory budget: %s", e)
            budget = None
        if budget is not None:
            chunk["memoryBudget"] = budget

        try:
            injection = get_memory_runtime_injection()
        except Exception as e:
            logger.warning("Failed to read memory injection: %s", e)
            injection = None

    try:
        status_payload = build_memory_brief_status_payload(brief_status, injection)
        status_payload = enrich_memory_brief_status_with_session_ephemeral_deltas(
            status_payload,
            session.request.chat_id,
        )
    except Exception as e:
        logger.warning("Failed to build memory brief status payload: %s", e)
        return
    if status_payload is None:
        return

    chunk["memory_brief_status"] = status_payload

    try:
        observe_memory_brief_status_payload(phase="stream", payload=status_payload)
    except Exception as e:
        logger.warning("Failed to observe stream memory brief status payload: %s", e)

    try:
        enqueue_memory_brief_status_telemetry(
            phase="stream",
            payload=status_payload,
        )
    except Exception as e:
        logger.warning("Failed to enqueue stream memory brief status telemetry: %s", e)


def stamp_message_end(*, chunk: dict[str, object], session: AgentStreamSession, cost_usd: float) -> None:
    """Add what the stream measured over the turn to its ``message_end`` event."""
    if cost_usd > 0 and "cost_usd" not in chunk:
        chunk["cost_usd"] = round(cost_usd, 6)
    if session.stream_ttft_ms is not None and "stream_ttft_ms" not in chunk:
        chunk["stream_ttft_ms"] = session.stream_ttft_ms
    from app.services.agent.stream_session.stream_lane_factory import (
        _inject_wu_consumed,
    )

    _inject_wu_consumed(chunk)
    _inject_message_end_memory_insights(chunk=chunk, session=session)
    if isinstance(session.extra_context, dict):
        if "turn_prewarm_hit" in session.extra_context:
            chunk["turn_prewarm_hit"] = session.extra_context["turn_prewarm_hit"]
        prewarm_ms = session.extra_context.get("turn_prewarm_ms")
        if isinstance(prewarm_ms, int):
            chunk["turn_prewarm_ms"] = prewarm_ms
