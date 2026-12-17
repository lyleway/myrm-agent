"""Memory search execution helpers for memory_search_tool.

[INPUT]
- toolkits.memory.manager::MemoryManager (POS: Memory store orchestrator)
- toolkits.memory.types::ClaimMemory, MemorySearchResult, MemoryType, SemanticMemory (POS: single facade of memory enums, records and search results)
- toolkits.memory.domain_types::infer_domain_and_category (POS: memory domain ontology and categorization heuristics)
- toolkits.memory.conversation_search.types::{ConversationSearchRequest, DEFAULT_CONVERSATION_SEARCH_LIMIT, MAX_CONVERSATION_SEARCH_LIMIT} (POS: Conversation search request DTO and its result-count default and cap)
- toolkits.memory.agent_surface.memory_citations::cited_memory_ref, emit_cited_memory_ids (POS: cited_memory_ids SSE bridge for recalled memories)
- toolkits.memory.agent_surface.memory_recall_budget::MAX_RECALL_OUTPUT_CHARS, budget_recall_line, line_cost, normalize_recall_limit (POS: recall output budget guardrails)
- toolkits.memory.agent_surface.memory_recall_formatting::finalize_recall_tool_output, format_drill_down_output, memory_age_label, channel_label, is_stale (POS: recall sanitize SSOT, line labels, since/until bounds and the by-id read-back output)
- toolkits.memory.agent_surface.memory_recall_no_result::no_result_reply (POS: the reply to a search that finds nothing)
- toolkits.memory.agent_surface.memory_search_policy::MemorySearchBackends (POS: corpus ACL with the optional wiki and sessions backends)
- toolkits.memory.agent_surface.tool_result_sources::pack_tool_result_with_sources (POS: pack/unpack metadata.sources for corpus results)
- toolkits.memory.conversation_search.format_output::format_conversation_search_response (POS: renders sessions hits and the empty-result reply, window note included)
- toolkits.wiki.retrieval.source_citations::build_wiki_query_sources, format_unread_pages_note (POS: shared citation builder and unread-pages note of the wiki query tool and the wiki corpus)
- utils.context_format::wrap_with_external_sources_tag (POS: security boundary around external source text)

[OUTPUT]
- search_memory_corpus, search_wiki_corpus, search_sessions_corpus, drill_down_single_memory: Corpus-specific recall execution and by-id single-memory drill-down.

[POS]
Runtime execution layer for memory_search_tool corpus routing and formatting; an empty search explains rule matching and names the explicit time window it ran under, and a sessions search writes its hit times in the requester's zone.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable
from datetime import datetime
from typing import Literal

from myrm_agent_harness.toolkits.memory.agent_surface.memory_citations import (
    cited_memory_ref,
    emit_cited_memory_ids,
)
from myrm_agent_harness.toolkits.memory.agent_surface.memory_recall_budget import (
    MAX_RECALL_OUTPUT_CHARS,
    budget_recall_line,
    line_cost,
    normalize_recall_limit,
)
from myrm_agent_harness.toolkits.memory.agent_surface.memory_recall_formatting import (
    RECALL_DRIFT_DEFENSE_FOOTER,
    channel_label,
    finalize_recall_tool_output,
    format_drill_down_output,
    format_recall_source_error_suffix,
    is_stale,
    memory_age_label,
    recall_drift_defense_footer_chars,
    recall_preamble_overhead_chars,
)
from myrm_agent_harness.toolkits.memory.agent_surface.memory_recall_no_result import no_result_reply
from myrm_agent_harness.toolkits.memory.agent_surface.memory_search_policy import MemorySearchBackends
from myrm_agent_harness.toolkits.memory.agent_surface.tool_result_sources import (
    pack_tool_result_with_sources,
)
from myrm_agent_harness.toolkits.memory.conversation_search.format_output import (
    format_conversation_search_response,
)
from myrm_agent_harness.toolkits.memory.conversation_search.types import (
    DEFAULT_CONVERSATION_SEARCH_LIMIT,
    MAX_CONVERSATION_SEARCH_LIMIT,
    ConversationSearchRequest,
)
from myrm_agent_harness.toolkits.memory.domain_types import infer_domain_and_category
from myrm_agent_harness.toolkits.memory.manager import MemoryManager
from myrm_agent_harness.toolkits.memory.types import (
    ClaimMemory,
    MemorySearchResult,
    MemoryType,
    SemanticMemory,
)

logger = logging.getLogger(__name__)

_NO_WIKI_CONTENT = "No relevant wiki content found."


async def _run_with_timeout[T](
    coro: Awaitable[T],
    timeout_seconds: float | None,
    *,
    corpus: str,
) -> T | None:
    """Await a corpus backend under a wall-clock ceiling; None signals a timeout.

    Every memory_search_tool corpus path funnels through this helper so new
    corpora inherit the recall timeout guarantee without per-corpus boilerplate.
    """
    try:
        return await asyncio.wait_for(coro, timeout=timeout_seconds)
    except TimeoutError:
        logger.warning(
            "%s search timed out after %.1fs; failing open",
            corpus,
            timeout_seconds or 0.0,
        )
        return None


_CODE_PATH_PATTERN = re.compile(
    r"(\/[a-zA-Z0-9_\-\.]+)+\/?|[a-zA-Z0-9_\-\.]+\.(py|ts|tsx|js|jsx|json|yaml|yml|md|rs|go|java|c|cpp|h|hpp)"
)


async def search_memory_corpus(
    manager: MemoryManager,
    *,
    query: str,
    category_to_type: dict[str, MemoryType],
    categories: list[str] | None,
    limit: int | str | None,
    since: datetime | None,
    until: datetime | None,
    detail_level: str = "overview",
    domain: str | None = None,
) -> str:
    """Search long-term memory corpus (includes active session buffer).

    ``since`` and ``until`` are the inclusive bounds on when a memory was saved, parsed by the caller; None leaves a
    side open.
    """
    recall_limit = normalize_recall_limit(limit)
    types: list[MemoryType] | None = None
    if categories:
        valid = [category_to_type[c] for c in categories if c in category_to_type]
        types = valid or None

    results = await manager.search(
        query,
        memory_types=types,
        limit=recall_limit,
        since=since,
        until=until,
    )
    output: list[str] = []
    displayed_results: list[MemorySearchResult] = []
    max_body_chars = MAX_RECALL_OUTPUT_CHARS - recall_drift_defense_footer_chars() - recall_preamble_overhead_chars()
    output_chars = 0
    truncated_by_budget = False

    session = manager.active_session
    if session and session.buffer_size > 0 and query and not domain:
        for buffered in session.search_buffer(query):
            budgeted = budget_recall_line(
                prefix="[buffered] ",
                content=buffered.content,
                suffix="",
                output_chars=output_chars,
                max_body_chars=max_body_chars,
            )
            if budgeted.line is None:
                truncated_by_budget = True
                break
            output.append(budgeted.line)
            output_chars = budgeted.next_chars
            truncated_by_budget = truncated_by_budget or budgeted.truncated

    if not results and not output:
        if manager.last_retrieval_trace is not None:
            await emit_cited_memory_ids(
                [],
                [],
                tool_name="memory_search_tool",
                retrieval_trace=manager.last_retrieval_trace,
            )
            if manager.last_retrieval_trace.degraded:
                codes = manager.last_retrieval_trace.warning_codes
                code_suffix = f" ({', '.join(codes)})" if codes else ""
                return f"Memory search degraded due to timeout or internal store error{code_suffix}. Try a more specific query or retry."
        return no_result_reply(types, since=since, until=until)

    for result in results:
        memory = result.memory
        if domain:
            dom = getattr(memory, "domain", None)
            dom_str = str(getattr(dom, "value", dom) or "")
            if not dom_str:
                m_type = getattr(memory, "memory_type", "")
                m_type_str = str(getattr(m_type, "value", m_type))
                inferred_dom, _ = infer_domain_and_category(
                    memory_type=m_type_str,
                    content=getattr(memory, "content", ""),
                    event_type=getattr(memory, "event_type", ""),
                    tags=getattr(memory, "tags", None),
                )
                dom_str = inferred_dom.value
            if dom_str.lower() != domain.lower():
                continue
        cat = next(
            (key for key, value in category_to_type.items() if value == result.memory_type),
            result.memory_type.value,
        )
        effective_time = max(memory.created_at, memory.updated_at)
        age = memory_age_label(effective_time)
        provenance = channel_label(memory.scope.channel_id)
        prefix = f"{provenance}[{cat}] (id: {memory.id}, score: {result.score:.2f}, {age}) "
        suffix = ""
        if isinstance(memory, ClaimMemory):
            relation_type = str(memory.metadata.get("latest_relationship_type", "")).strip().lower()
            relation_suffix = f" relation={relation_type}" if relation_type else ""
            suffix += (
                f" [claim_graph freshness={memory.freshness} contradiction={memory.contradiction_status} "
                f"evidence={memory.evidence_count}{relation_suffix}]"
            )
        if isinstance(memory, SemanticMemory) and memory.source_error:
            suffix += format_recall_source_error_suffix(memory.source_error)
        if result.memory_type in (
            MemoryType.SEMANTIC,
            MemoryType.EPISODIC,
            MemoryType.CLAIM,
        ) and is_stale(effective_time):
            if _CODE_PATH_PATTERN.search(memory.content):
                suffix += (
                    "\n[CRITICAL: Outdated memory referencing potential paths. "
                    "YOU MUST USE Read/Grep TOOLS TO VERIFY BEFORE CITING IF AVAILABLE, OR DO NOT BLINDLY TRUST]"
                )
            else:
                suffix += " (may be outdated — verify before citing)"
        if detail_level == "overview" and memory.overview_l1:
            content_to_render = f"[L1] {memory.overview_l1}"
            if len(result.content) > len(memory.overview_l1) + 40:
                suffix += (
                    f" [id: {memory.id} | Drill-down: memory_search_tool(memory_id='{memory.id}', detail_level='full')]"
                )
        else:
            content_to_render = result.content
        budgeted = budget_recall_line(
            prefix=prefix,
            content=content_to_render,
            suffix=suffix,
            output_chars=output_chars,
            max_body_chars=max_body_chars,
        )
        if budgeted.line is None:
            truncated_by_budget = True
            break
        output.append(budgeted.line)
        displayed_results.append(result)
        output_chars = budgeted.next_chars
        truncated_by_budget = truncated_by_budget or budgeted.truncated

    if truncated_by_budget:
        notice = (
            "[recall_budget] Some recalled content was truncated to keep this tool result within "
            f"{MAX_RECALL_OUTPUT_CHARS} chars. Refine the query or lower limit for more detail."
        )
        if output_chars + line_cost(notice) <= max_body_chars:
            output.append(notice)

    if displayed_results:
        ratable_types = (MemoryType.SEMANTIC, MemoryType.EPISODIC)
        cited_ids = [r.memory.id for r in displayed_results if r.memory.id and r.memory_type in ratable_types]
        cited_refs = [
            cited_memory_ref(r.memory, r.memory_type, r.score)
            for r in displayed_results
            if r.memory.id and r.memory_type in ratable_types
        ]
        if cited_ids:
            manager.set_last_cited_memory_ids(cited_ids)
        if cited_ids or manager.last_retrieval_trace is not None:
            await emit_cited_memory_ids(
                cited_ids,
                cited_refs,
                tool_name="memory_search_tool",
                retrieval_trace=manager.last_retrieval_trace,
            )
    elif manager.last_retrieval_trace is not None:
        await emit_cited_memory_ids(
            [],
            [],
            tool_name="memory_search_tool",
            retrieval_trace=manager.last_retrieval_trace,
        )

    if not output:
        return no_result_reply(types, since=since, until=until)

    text = finalize_recall_tool_output("\n".join(output))
    text += RECALL_DRIFT_DEFENSE_FOOTER
    return text


async def search_wiki_corpus(
    backends: MemorySearchBackends,
    query: str,
    *,
    timeout_seconds: float | None = None,
) -> str | dict[str, object]:
    if backends.query_wiki is None:
        return "Wiki search is not available."
    from myrm_agent_harness.toolkits.wiki.retrieval.source_citations import (
        build_wiki_query_sources,
        format_unread_pages_note,
    )

    result = await _run_with_timeout(
        backends.query_wiki(query),
        timeout_seconds,
        corpus="Wiki",
    )
    if result is None:
        return "Wiki search timed out (GATHER_WIKI_TIMEOUT). Try a more specific query or retry."
    # Context the engine refused for low confidence is no evidence (wiki_query_tool refuses it too), and an
    # answer with no text has nothing to cite: both reach the agent as "no content" with no source card.
    answer = (result.answer or "").strip()
    if result.refused or not answer:
        return pack_tool_result_with_sources(_NO_WIKI_CONTENT, [])
    wiki_sources: list[dict[str, object]] = []
    for source in build_wiki_query_sources(result, structure=backends.wiki_structure):
        entry = dict(source)
        if backends.wiki_agent_id:
            entry["agent_id"] = backends.wiki_agent_id
        wiki_sources.append(entry)
    from myrm_agent_harness.utils.context_format import (
        wrap_with_external_sources_tag,
    )

    unread_note = format_unread_pages_note(result.coverage)
    context = f"{answer}\n\n{unread_note}" if unread_note else answer
    return pack_tool_result_with_sources(wrap_with_external_sources_tag(context, source="LLM-Wiki"), wiki_sources)


async def search_sessions_corpus(
    backends: MemorySearchBackends,
    *,
    query: str,
    limit: int | None,
    since: datetime | None,
    until: datetime | None,
    expand_conversation_id: str | None = None,
    expand_message_id: str | None = None,
    expand_window: int = 5,
    timeout_seconds: float | None = None,
    zone: str | None = None,
) -> str | dict[str, object]:
    """Search past conversations; the hit times are written in ``zone``, the requester's IANA zone (UTC when None).

    ``limit`` None takes the conversation default; a number is clamped to the conversation cap, which is lower than
    the memory cap.
    """
    provider = backends.conversation_provider
    if provider is None:
        return "Conversation history search is not available."

    query_text = query.strip()
    requested_mode: Literal["recent"] | None = "recent" if query_text in ("", "*") else None
    request = ConversationSearchRequest(
        query="" if query_text == "*" else query_text,
        mode=requested_mode,
        scope="current_agent",
        lineage="all",
        limit=DEFAULT_CONVERSATION_SEARCH_LIMIT if limit is None else min(max(limit, 1), MAX_CONVERSATION_SEARCH_LIMIT),
        min_score=0.2,
        since=since,
        until=until,
        expand_conversation_id=expand_conversation_id,
        expand_message_id=expand_message_id,
        expand_window=expand_window,
    )
    response = await _run_with_timeout(
        provider.search(request),
        timeout_seconds,
        corpus="Conversation",
    )
    if response is None:
        return "Conversation history search timed out (GATHER_SESSIONS_TIMEOUT). Try a more specific query or retry."
    # Expanding a message window ignores since/until, so no window limited that reply.
    expanding = bool(expand_conversation_id and expand_message_id)
    return await format_conversation_search_response(
        response,
        since=None if expanding else since,
        until=None if expanding else until,
        zone=zone,
    )


async def drill_down_single_memory(
    manager: MemoryManager,
    memory_id: str,
    *,
    detail_level: str = "full",
) -> str:
    """Direct single-memory drill-down retrieval by ID with full L2 verbatim details or L1 overview."""
    clean_id = memory_id.strip()
    memory = await manager.get_memory(clean_id)
    if memory is None:
        return f"Memory with id '{clean_id}' not found."
    return format_drill_down_output(memory, detail_level=detail_level)
