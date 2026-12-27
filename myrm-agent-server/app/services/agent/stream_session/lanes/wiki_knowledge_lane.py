"""Chat Wiki Knowledge Quick Lane — zero-LLM wiki retrieval stream.

[INPUT]
- app.services.wiki.knowledge_query_service::execute_wiki_knowledge_query, WikiKnowledgeQueryResult
- app.services.agent.params.helpers::_extract_text_from_query
- myrm_agent_harness.toolkits.wiki.retrieval.source_citations::format_unread_pages_note

[OUTPUT]
- create_wiki_knowledge_lane_stream(): SSE dict generator (SOURCES + MESSAGE + MESSAGE_END); the MESSAGE is the answer, then the note naming the retrieved pages it was not built from; the MESSAGE_END carries no `usage` because no model ran (the chat page reads any `usage` it gets as a complete token tally)

[POS]
Peer to Fast Lane; bypasses GeneralAgent for read-only wiki Q&A in Chat.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterable
from typing import TYPE_CHECKING, cast

from myrm_agent_harness.api import AgentEventType
from myrm_agent_harness.toolkits.wiki.retrieval.source_citations import format_unread_pages_note

from app.ai_agents.agents import GeneralAgentParams
from app.services.agent.params import MultimodalQuery, _extract_text_from_query
from app.services.wiki.knowledge_query_service import WikiKnowledgeQueryResult, execute_wiki_knowledge_query

if TYPE_CHECKING:
    from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

logger = logging.getLogger(__name__)
_EXECUTION_LANE = "wiki_knowledge"


def _extract_lane_question(params: GeneralAgentParams) -> str:
    return _extract_text_from_query(cast(MultimodalQuery, params.query)).strip()


def _lane_message(result: WikiKnowledgeQueryResult) -> str:
    """The answer, then the retrieved pages it was not built from, so a reader can tell an unread page from an absent fact.

    A refusal says the knowledge base has no basis for the question, so it carries no note.
    """
    if result.refused:
        return result.answer
    note = format_unread_pages_note(result.retrieval_result.coverage)
    return f"{result.answer}\n\n{note}" if note else result.answer


async def create_wiki_knowledge_lane_stream(
    params: GeneralAgentParams,
    cancel_token: CancellationToken | None,
) -> AsyncIterable[dict[str, object]]:
    """Build zero-LLM wiki retrieval SSE stream for eligible chat turns."""
    message_id = params.message_id or ""
    question = _extract_lane_question(params)

    yield {
        "type": AgentEventType.STATUS.value,
        "messageId": message_id,
        "step_key": "wiki_knowledge_lane",
        "status": "active",
        "data": {"phase": "query"},
    }

    try:
        context_name_map: dict[str, str] = dict(getattr(params, "memory_shared_context_names", None) or {})
        if not context_name_map and params.memory_shared_context_ids:
            try:
                from app.database.connection import get_session
                from app.services.memory.shared_context.shared_context import (
                    SharedContextService,
                )

                async with get_session() as session:
                    context_name_map = await SharedContextService(session).get_context_names(params.memory_shared_context_ids)
            except Exception as name_map_err:
                logger.warning("Could not resolve context names for wiki lane: %s", name_map_err)

        query_result = await execute_wiki_knowledge_query(
            agent_id=params.agent_id,
            question=question,
            lite_model_cfg=params.lite_model_cfg,
            model_cfg=params.model_cfg,
            shared_context_ids=params.memory_shared_context_ids or None,
            context_name_map=context_name_map,
        )
    except Exception as exc:
        logger.error("Wiki knowledge lane query failed: %s", exc, exc_info=True)
        yield {
            "type": AgentEventType.STATUS.value,
            "messageId": message_id,
            "step_key": "wiki_knowledge_lane_clear",
            "status": "failed",
            "data": {"error": "Wiki knowledge query failed"},
        }
        yield {
            "type": AgentEventType.MESSAGE.value,
            "messageId": message_id,
            "data": "Wiki query failed. Please retry or switch to full agent mode.",
        }
        yield {
            "type": AgentEventType.MESSAGE_END.value,
            "messageId": message_id,
            "completion_status": "failed",
            "execution_lane": _EXECUTION_LANE,
        }
        return

    if cancel_token and cancel_token.is_cancelled:
        return

    indexed_sources: list[dict[str, object]] = []
    for index, source in enumerate(query_result.sources, start=1):
        entry = {**source, "index": index}
        if params.agent_id:
            entry["agent_id"] = params.agent_id
        indexed_sources.append(entry)

    if indexed_sources:
        yield {
            "type": AgentEventType.SOURCES.value,
            "messageId": message_id,
            "data": indexed_sources,
        }

    yield {
        "type": AgentEventType.MESSAGE.value,
        "messageId": message_id,
        "data": _lane_message(query_result),
    }

    yield {
        "type": AgentEventType.STATUS.value,
        "messageId": message_id,
        "step_key": "wiki_knowledge_lane_clear",
        "status": "done",
        "data": {
            "confidence_score": query_result.confidence_score,
            "source_count": len(indexed_sources),
        },
    }

    yield {
        "type": AgentEventType.MESSAGE_END.value,
        "messageId": message_id,
        "completion_status": "success",
        "execution_lane": _EXECUTION_LANE,
        "wiki_confidence_score": query_result.confidence_score,
        "wiki_source_count": len(indexed_sources),
    }
