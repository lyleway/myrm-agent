"""Format conversation search hits for agent tool output.

[INPUT]
- toolkits.memory.conversation_search.types::ConversationSearchHit, ConversationSearchResponse (POS: Conversation search DTOs)
- toolkits.memory.agent_surface.memory_recall_formatting (POS: Recall redact → sanitize/preamble helpers)
- toolkits.memory.agent_surface.memory_recall_no_result::describe_time_window (POS: renders an explicit since/until window, UTC to the minute, for the zero-hit replies)
- toolkits.memory.agent_surface.tool_result_sources::pack_tool_result_with_sources (POS: pack metadata.sources into memory_search results)

[OUTPUT]
- format_conversation_search_response: Render hits (a header ends with the hit's time when it has one, written in the requester's zone, in UTC when the request names none) with conversation_history sources in tool metadata; an empty result run under an explicit since/until window ends with a note naming that window.

[POS]
Agent-facing formatter for memory_search conversation corpus results.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from myrm_agent_harness.toolkits.memory.agent_surface.memory_recall_formatting import (
    finalize_recall_tool_output,
    recall_preamble_overhead_chars,
    sanitize_recalled_content,
)
from myrm_agent_harness.toolkits.memory.agent_surface.memory_recall_no_result import describe_time_window
from myrm_agent_harness.toolkits.memory.agent_surface.tool_result_sources import (
    pack_tool_result_with_sources,
)
from myrm_agent_harness.toolkits.memory.conversation_search.types import (
    MAX_EXPANDED_SNIPPET_CHARS,
    MAX_SNIPPET_CHARS,
    MAX_SUMMARY_CHARS,
    MAX_TOOL_OUTPUT_CHARS,
    ConversationIndexCoverage,
    ConversationSearchHit,
    ConversationSearchResponse,
)
from myrm_agent_harness.utils.time_utils import as_utc

# ConversationSearchRequest bounds a conversation by its most recent message, so one that continued past the window is
# left out even when part of it falls inside; the note says so, or a model reads the window as "when it was discussed".
_WINDOW_NOTE = (
    "This search was limited to conversations whose last message was sent {window}: "
    "other conversations are not returned, even if part of them falls inside that period. "
    "If what you need may be outside that period, retry without since/until."
)


def _format_coverage_notice(coverage: ConversationIndexCoverage | None) -> str | None:
    """Render honest notice when index coverage is partial or degraded."""
    if coverage is None:
        return None
    if coverage.indexing_degraded:
        return "[Notice: Conversation index is currently rebuilding or degraded; coverage may be partial]"
    if coverage.total_conversations > 0 and (coverage.coverage_ratio < 0.95 or coverage.unindexed_recent_count > 0):
        return (
            f"[Notice: Conversation search covered {coverage.indexed_conversations}/"
            f"{coverage.total_conversations} sessions ({coverage.coverage_ratio:.1%}); "
            f"{coverage.unindexed_recent_count} sessions pending index]"
        )
    return None


def _format_empty_reply(
    response: ConversationSearchResponse,
    notice: str | None,
    since: datetime | None,
    until: datetime | None,
) -> str:
    """Reply for a search that found nothing: coverage notice, the reason, then the since/until window it ran under."""
    if response.mode == "recent":
        message = "No previous conversations found."
    elif response.rejected_reason:
        message = response.rejected_reason
    elif notice:
        message = "No matching conversations found in indexed history."
    else:
        message = "No matching conversations found."
    window = describe_time_window(since, until)
    window_note = _WINDOW_NOTE.format(window=window) if window else None
    return "\n".join(part for part in (notice, message, window_note) if part)


async def format_conversation_search_response(
    response: ConversationSearchResponse,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    zone: str | None = None,
) -> dict[str, object]:
    """Format provider response with conversation_history sources in metadata.

    ``since`` and ``until`` are the explicit bounds the search ran under. A response does not say whether nothing
    matched or the window excluded the match, so an empty reply names the window itself. ``zone`` is the requester's
    IANA zone: each hit's time is written in it, in UTC when there is none.
    """
    notice = _format_coverage_notice(response.coverage)

    if not response.hits:
        return pack_tool_result_with_sources(_format_empty_reply(response, notice, since, until), [])

    max_output_chars = MAX_TOOL_OUTPUT_CHARS - recall_preamble_overhead_chars()
    lines: list[str] = []
    if notice:
        lines.append(notice)
    lines.append(
        "Recent conversations:"
        if response.mode == "recent"
        else f"Conversation search results for: {response.query or ''}"
    )
    output_chars = sum(len(line) + 1 for line in lines)
    sources: list[dict[str, object]] = []
    truncated = response.truncated
    is_expanded_view = (
        len(response.hits) == 1
        and response.mode != "recent"
        and bool(response.hits[0].message_id and not response.query)
    )

    for index, hit in enumerate(response.hits, start=1):
        block = format_conversation_hit(index, hit, is_expanded=is_expanded_view, zone=zone)
        block_cost = len(block) + 1
        if output_chars + block_cost > max_output_chars:
            truncated = True
            break
        lines.append(block)
        output_chars += block_cost
        sources.append(source_ref(hit, is_expanded=is_expanded_view))

    if truncated:
        lines.append("[conversation_search_budget] Results were truncated. Refine the query for more detail.")

    body = finalize_recall_tool_output("\n\n".join(lines))
    return pack_tool_result_with_sources(body, sources)


def format_conversation_hit(
    index: int, hit: ConversationSearchHit, *, is_expanded: bool = False, zone: str | None = None
) -> str:
    title = sanitize_recalled_content(hit.title or "Untitled conversation")
    when = format_time(hit.updated_at or hit.created_at, zone)
    header = f"{index}. {title} (conversation_id: {hit.conversation_id}, score: {hit.score:.2f}, source: {hit.source}"
    if hit.message_id:
        header += f", message_id: {hit.message_id}"
    if when:
        header += f", {when}"
    header += ")"
    snippet_limit = MAX_EXPANDED_SNIPPET_CHARS if is_expanded else MAX_SNIPPET_CHARS
    snippet = _safe_bounded(hit.snippet, snippet_limit)
    summary = _safe_bounded(hit.summary or "", MAX_SUMMARY_CHARS)
    parts = [header]
    if summary:
        parts.append(f"summary: {summary}")
    if snippet:
        parts.append(f"snippet: {snippet}")
    if not is_expanded and hit.message_id:
        parts.append(
            f"tip: pass expand_conversation_id='{hit.conversation_id}' and expand_message_id='{hit.message_id}' to view full surrounding context"
        )
    return "\n".join(parts)


def source_ref(hit: ConversationSearchHit, *, is_expanded: bool = False) -> dict[str, object]:
    snippet_limit = MAX_EXPANDED_SNIPPET_CHARS if is_expanded else MAX_SNIPPET_CHARS
    if hit.source_ref is not None:
        ref = hit.source_ref.model_dump(mode="json", exclude_none=True)
    else:
        ref = {
            "type": "conversation_history",
            "conversation_id": hit.conversation_id,
            "message_id": hit.message_id,
            "title": hit.title,
            "snippet": _safe_bounded(hit.snippet, snippet_limit),
            "summary": _safe_bounded(hit.summary or "", MAX_SUMMARY_CHARS) or None,
            "score": round(hit.score, 4),
            "created_at": hit.created_at.isoformat() if hit.created_at else None,
            "updated_at": hit.updated_at.isoformat() if hit.updated_at else None,
        }
    ref["source_key"] = f"conversation:{hit.conversation_id}:{hit.message_id or ''}"
    return {key: value for key, value in ref.items() if value is not None}


# The text is redacted with this much raw lookahead past the visible limit before it is cut, so a credential that
# starts before the limit and ends within the lookahead is seen whole. The rest is never read, so the cost does not
# grow with the text.
_REDACT_LOOKAHEAD_CHARS = 16_000
# The window edge can cut a credential as well, leaving its start unmasked at the end of the redacted window. That
# stretch is dropped unseen. A private key cut there is masked to the end of the window, whatever its length.
_WINDOW_EDGE_GUARD_CHARS = 8_000


def _safe_bounded(text: str, max_chars: int) -> str:
    """Redact a bounded window of the text, collapse its whitespace, then cut it to ``max_chars``.

    Redaction reads the text as stored, line breaks included, because some patterns are anchored to a line. The cut
    follows redaction, so a credential it would split is already masked. Truncation is decided on the redacted
    length: a block that redaction shrinks below the limit is shown whole.
    """
    window = text[: max_chars + _REDACT_LOOKAHEAD_CHARS]
    safe = sanitize_recalled_content(window)
    truncated = len(window) != len(text)
    if truncated:
        safe = safe[:-_WINDOW_EDGE_GUARD_CHARS]
    safe = " ".join(safe.split())
    clipped = safe[:max_chars]
    if truncated or len(clipped) != len(safe):
        return f"{clipped.rstrip()}..."
    return safe


def format_time(value: datetime | None, zone: str | None = None) -> str:
    """Write a hit time as ISO text: in ``zone`` when the request names one, as it came (UTC from the index) when not."""
    if value is None:
        return ""
    if zone is None:
        return value.isoformat()
    target = ZoneInfo(zone)
    try:
        return as_utc(value).astimezone(target).isoformat()
    except (OverflowError, ValueError):
        # At the edge of the calendar the instant has no UTC form, or no shift into the zone; it is named as it came.
        return value.isoformat()
