"""Chat message → Wiki pending compound SSOT (server business layer).

[INPUT]
- app.services.chat.chat_service::ChatService (POS: chat message persistence)
- myrm_agent_harness.toolkits.wiki.pipeline.chat_compound (POS: pending draft staging)
- myrm_agent_harness.toolkits.wiki.retrieval.source_citations::strip_unread_pages_note (POS: takes the quick lane's unread-pages note off a message)
- app.services.wiki.memory_to_wiki::MemoryToWikiArchiver (POS: vault + pending manager)

[OUTPUT]
- stage_chat_compound_from_message(): resolve the named reply from DB and stage pending edit
- ChatCompoundServiceError: structured failures for REST mapping
- load_compound_source(): resolve the named message to its persisted assistant rows; reject missing/inactive/incognito/non-assistant messages
- normalize_assistant_content(): the message text a draft is built from, without think blocks or the unread-pages note

[POS]
Server-side SSOT for POST /wiki/compound. Hydrates Q&A and trust signals from persisted
messages; REST callers must not supply assistant body or trust hints.
"""

from __future__ import annotations

from dataclasses import dataclass

from myrm_agent_harness.toolkits.wiki.pipeline.chat_compound import (
    ChatCompoundError,
    ChatCompoundRequest,
    ChatCompoundResult,
    ChatCompoundTrustContext,
    stage_chat_compound,
)
from myrm_agent_harness.toolkits.wiki.retrieval.source_citations import strip_unread_pages_note
from myrm_agent_harness.utils.text_sanitizer import extract_and_strip_think_blocks

from app.database.dto import MessageDTO
from app.services.chat.chat_service import ChatService
from app.services.wiki.memory_to_wiki import MemoryToWikiArchiver

_NO_PRECEDING_USER = "(No preceding user message captured)"


class ChatCompoundServiceError(Exception):
    """Structured chat compound failure for REST callers.

    A plain exception: a frozen slotted dataclass rejects the ``__traceback__`` assignment contextlib makes when an
    error passes through a context manager, and that rejection replaces the error with a TypeError.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _extract_knowledge_sources(
    extra_data: dict[str, object] | None,
) -> list[dict[str, object]]:
    if not extra_data:
        return []
    raw_sources = extra_data.get("sources")
    if not isinstance(raw_sources, list):
        return []
    knowledge: list[dict[str, object]] = []
    for item in raw_sources:
        if isinstance(item, dict) and str(item.get("type") or "").strip() == "knowledge":
            knowledge.append(item)
    return knowledge


def build_trust_context(
    extra_data: dict[str, object] | None,
) -> ChatCompoundTrustContext:
    """Derive wiki trust signals from persisted message citation metadata."""
    knowledge_sources = _extract_knowledge_sources(extra_data)
    has_verified = any(str(source.get("snapshot_status") or "").strip() == "verified" for source in knowledge_sources)
    return ChatCompoundTrustContext(
        has_knowledge_sources=bool(knowledge_sources),
        has_verified_snapshot=has_verified,
    )


def resolve_preceding_user_question(
    messages: list[MessageDTO],
    assistant_message_id: str,
) -> str:
    """Return the nearest preceding non-empty user message before the assistant reply."""
    assistant_index = next(
        (index for index, message in enumerate(messages) if message.id == assistant_message_id),
        None,
    )
    if assistant_index is None:
        return _NO_PRECEDING_USER
    for index in range(assistant_index - 1, -1, -1):
        candidate = messages[index]
        if candidate.role == "user" and candidate.content.strip():
            return candidate.content.strip()
    return _NO_PRECEDING_USER


def normalize_assistant_content(content: str) -> str:
    """Strip think blocks using the same sanitizer as chat message APIs, then the quick lane's unread-pages note.

    The note is not part of the answer a draft records: it names pages the answer was not built from, and its `[[page]]`
    links would tie the draft to them.
    """
    normalized, _ = extract_and_strip_think_blocks(content)
    return strip_unread_pages_note(normalized.strip())


@dataclass(frozen=True, slots=True)
class CompoundSource:
    """The persisted reply a compound request names: the row a draft records, its answer text and trust signals."""

    message_id: str
    answer: str
    trust: ChatCompoundTrustContext


async def load_compound_source(chat_id: str, message_ref: str) -> CompoundSource:
    """Resolve the message a compound request names to the persisted assistant rows that answer it.

    A reply on screen before any reload is named by its request id, which its user row also holds as the row id, so
    reply rows are looked up by request id first. A turn stored across a pause and a resume is one row per stream, and
    its answer is all of them in stream order. A reloaded reply is named by its own row id.
    """
    chat = await ChatService.get_chat_metadata(chat_id)
    if chat is None:
        raise ChatCompoundServiceError("message_not_found", "Chat session not found")
    if chat.is_incognito:
        raise ChatCompoundServiceError(
            "incognito_forbidden",
            "Incognito chats cannot be compounded into the wiki",
        )

    rows = await ChatService.get_reply_rows_for_request(chat_id, message_ref)
    if not rows:
        message = await ChatService.get_message_by_id(chat_id, message_ref)
        if message is None:
            raise ChatCompoundServiceError("message_not_found", "Chat message not found")
        if not message.is_active:
            raise ChatCompoundServiceError(
                "message_not_found",
                "Chat message is no longer active",
            )
        if message.role != "assistant":
            raise ChatCompoundServiceError(
                "invalid_role",
                "Only assistant messages can be compounded into wiki pending edits",
            )
        rows = [message]

    segments = [text for text in (normalize_assistant_content(row.content) for row in rows) if text]
    if not segments:
        raise ChatCompoundServiceError(
            "invalid_request",
            "Assistant message has no compoundable content",
        )
    trusts = [build_trust_context(row.extra_data) for row in rows]
    return CompoundSource(
        message_id=rows[0].id,
        answer="\n\n".join(segments),
        trust=ChatCompoundTrustContext(
            has_knowledge_sources=any(trust.has_knowledge_sources for trust in trusts),
            has_verified_snapshot=any(trust.has_verified_snapshot for trust in trusts),
        ),
    )


async def stage_chat_compound_from_message(
    archiver: MemoryToWikiArchiver,
    *,
    concept_name: str,
    source_chat: str,
    source_message: str,
) -> ChatCompoundResult:
    """Stage a chat assistant message into wiki pending edits using DB SSOT.

    The draft records the persisted row id, whichever id the request named the reply by, so one reply always dedupes
    to one draft.
    """
    chat_id = source_chat.strip()
    source = await load_compound_source(chat_id, source_message.strip())
    all_messages = await ChatService.get_all_messages(chat_id)
    user_question = resolve_preceding_user_question(all_messages, source.message_id)

    compound_request = ChatCompoundRequest(
        concept_name=concept_name.strip(),
        user_question=user_question,
        assistant_answer=source.answer,
        source_chat=chat_id,
        source_message=source.message_id,
        trust=source.trust,
    )
    try:
        return await stage_chat_compound(
            archiver._structure,
            archiver._query_engine._indexer,
            archiver._pending_mgr,
            compound_request,
        )
    except ChatCompoundError as exc:
        raise ChatCompoundServiceError(exc.code, exc.message) from exc
