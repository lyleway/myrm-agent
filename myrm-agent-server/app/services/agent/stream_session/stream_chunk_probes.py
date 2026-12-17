"""Per-chunk checks of the stream loop: first visible text and hidden reasoning.

[INPUT]
- app.services.agent.stream_session.stream_session_types::AgentStreamSession (POS: per-turn session that records the first visible text and carries the reasoning display mode)

[OUTPUT]
- capture_stream_ttft_if_needed: stamp the session with the time from stream start to the first visible message or reasoning text
- has_visible_text_for_ttft: whether an event of a given type carries visible text
- is_reasoning_hidden: whether the user switched reasoning display off

[POS]
Small decisions ``stream_loop`` takes per chunk, kept out of the loop so each can be tested on its own.
"""

from __future__ import annotations

import logging
import time

from app.services.agent.stream_session.stream_session_types import AgentStreamSession

logger = logging.getLogger(__name__)
_TTFT_VISIBLE_EVENT_TYPES = frozenset({"message", "reasoning"})
_REASONING_DISPLAY_MODE_OFF = "off"


def has_visible_text_for_ttft(event_type: str, payload: object) -> bool:
    if event_type not in _TTFT_VISIBLE_EVENT_TYPES:
        return False
    return _payload_contains_visible_text(payload)


def _payload_contains_visible_text(payload: object) -> bool:
    if isinstance(payload, str):
        return bool(payload.strip())
    if isinstance(payload, list):
        return any(_payload_contains_visible_text(item) for item in payload)
    if isinstance(payload, dict):
        content = payload.get("content")
        if _payload_contains_visible_text(content):
            return True
        text = payload.get("text")
        if _payload_contains_visible_text(text):
            return True
    return False


def capture_stream_ttft_if_needed(
    *,
    session: AgentStreamSession,
    chunk: dict[str, object],
) -> None:
    if session.stream_ttft_ms is not None:
        return
    if session.stream_started_at_monotonic <= 0:
        return

    event_type = chunk.get("type")
    if not isinstance(event_type, str) or event_type not in _TTFT_VISIBLE_EVENT_TYPES:
        return
    if not has_visible_text_for_ttft(event_type, chunk.get("data")):
        return

    elapsed_ms = int(max((time.perf_counter() - session.stream_started_at_monotonic) * 1000.0, 0.0))
    session.stream_ttft_ms = elapsed_ms
    logger.info(
        "stream_ttft_captured message_id=%s ttft_ms=%d event_type=%s",
        session.params.message_id,
        elapsed_ms,
        event_type,
    )


def is_reasoning_hidden(session: AgentStreamSession) -> bool:
    raw_mode = getattr(session.params, "reasoning_display_mode", None)
    if not isinstance(raw_mode, str):
        return False
    return raw_mode.strip().lower() == _REASONING_DISPLAY_MODE_OFF
