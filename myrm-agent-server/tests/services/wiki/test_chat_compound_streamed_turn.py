"""Compound requests for a streamed reply: named by its request id, and a turn stored across a pause and a resume."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from myrm_agent_harness.toolkits.wiki.core.claims_contract import parse_claims_from_content
from myrm_agent_harness.toolkits.wiki.core.frontmatter_contract import load_frontmatter_metadata
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.dto import MessageDTO
from app.database.models import Chat
from app.database.repositories.chat_repo import ChatRepository
from app.services.wiki.chat_compound_service import ChatCompoundServiceError, stage_chat_compound_from_message
from app.services.wiki.memory_to_wiki import MemoryToWikiArchiver

_TURN_START = datetime(2026, 8, 1, 12, 0, 0)


def _user_row(chat_id: str, msg_id: str, content: str) -> MessageDTO:
    return MessageDTO(
        id=msg_id,
        chat_id=chat_id,
        role="user",
        content=content,
        sent_at=_TURN_START,
        sent_timezone="UTC",
        created_at=_TURN_START,
    )


def _reply_segment(
    chat_id: str,
    msg_id: str,
    content: str,
    *,
    request_id: str,
    at: datetime,
    is_active: bool = True,
    extra_data: dict[str, object] | None = None,
) -> MessageDTO:
    """An assistant row a stream stored, with the stream's request id in extra_data.

    The transcript orders rows by created_at, so the segments of a turn are told apart by it.
    """
    return MessageDTO(
        id=msg_id,
        chat_id=chat_id,
        role="assistant",
        content=content,
        sent_at=at,
        sent_timezone="UTC",
        created_at=at,
        extra_data={"request_message_id": request_id, **(extra_data or {})},
        is_active=is_active,
    )


async def _seed_chat(db_session: AsyncSession, chat_id: str, rows: list[MessageDTO]) -> None:
    db_session.add(Chat(id=chat_id, title=chat_id, source="web"))
    await db_session.flush()
    await ChatRepository.add_messages(db_session, rows)
    await db_session.commit()


async def _stage_draft(archiver: MemoryToWikiArchiver, *, chat_id: str, source_message: str) -> str:
    result = await stage_chat_compound_from_message(
        archiver,
        concept_name=f"ChatCompounds/2026-08/{source_message}",
        source_chat=chat_id,
        source_message=source_message,
    )
    pending = archiver._pending_mgr.get_pending_edits(limit=10)
    draft = next(item for item in pending if item["id"] == result.pending_edit_id)
    return str(draft["proposed_content"])


@pytest.mark.asyncio
async def test_a_streamed_reply_is_compounded_by_its_request_id_before_any_reload(
    db_session: AsyncSession,
    wiki_archiver: MemoryToWikiArchiver,
) -> None:
    """The reply on screen is named by the request id, which its user row also holds as the row id."""
    chat_id = "streamed-reply-chat"
    await _seed_chat(
        db_session,
        chat_id,
        [
            _user_row(chat_id, "r-streamed", "What is continuous integration?"),
            _reply_segment(
                chat_id,
                "asst-streamed",
                "Continuous integration automates testing on every change.",
                request_id="r-streamed",
                at=_TURN_START + timedelta(seconds=1),
            ),
        ],
    )

    proposed = await _stage_draft(wiki_archiver, chat_id=chat_id, source_message="r-streamed")

    metadata, body = load_frontmatter_metadata(proposed)
    assert metadata["source_message"] == "asst-streamed"
    assert "What is continuous integration?" in body
    assert "Continuous integration automates testing on every change." in body


@pytest.mark.asyncio
async def test_a_turn_stored_across_a_pause_is_compounded_whole_in_stream_order(
    db_session: AsyncSession,
    wiki_archiver: MemoryToWikiArchiver,
) -> None:
    """A pause and a resume store one row per stream: the draft keeps every stream in order and skips a superseded row."""
    chat_id = "paused-turn-chat"
    await _seed_chat(
        db_session,
        chat_id,
        [
            _user_row(chat_id, "r-paused", "Plan the release."),
            _reply_segment(
                chat_id,
                "zz-before-pause",
                "Cut the branch first.",
                request_id="r-paused",
                at=_TURN_START + timedelta(seconds=1),
            ),
            _reply_segment(
                chat_id,
                "aa-after-resume",
                "Then tag and publish.",
                request_id="r-paused",
                at=_TURN_START + timedelta(seconds=2),
            ),
            _reply_segment(
                chat_id,
                "mm-superseded",
                "A regenerated answer.",
                request_id="r-paused",
                at=_TURN_START + timedelta(seconds=3),
                is_active=False,
            ),
        ],
    )

    proposed = await _stage_draft(wiki_archiver, chat_id=chat_id, source_message="r-paused")

    metadata, body = load_frontmatter_metadata(proposed)
    assert metadata["source_message"] == "zz-before-pause"
    assert "Cut the branch first.\n\nThen tag and publish." in body
    assert "regenerated answer" not in body


@pytest.mark.asyncio
async def test_a_turn_is_trusted_when_one_of_its_segments_cites_a_verified_snapshot(
    db_session: AsyncSession,
    wiki_archiver: MemoryToWikiArchiver,
) -> None:
    chat_id = "trusted-turn-chat"
    verified_sources = {"sources": [{"type": "knowledge", "snapshot_status": "verified", "title": "CI Guide"}]}
    await _seed_chat(
        db_session,
        chat_id,
        [
            _user_row(chat_id, "r-trusted", "What is continuous integration?"),
            _reply_segment(
                chat_id,
                "aa-plain",
                "Continuous integration automates testing.",
                request_id="r-trusted",
                at=_TURN_START + timedelta(seconds=1),
            ),
            _reply_segment(
                chat_id,
                "zz-cited",
                "Every change is built and tested.",
                request_id="r-trusted",
                at=_TURN_START + timedelta(seconds=2),
                extra_data=verified_sources,
            ),
        ],
    )

    proposed = await _stage_draft(wiki_archiver, chat_id=chat_id, source_message="r-trusted")

    claims = parse_claims_from_content(proposed)
    assert claims
    assert claims[0].status == "supported"


@pytest.mark.asyncio
async def test_a_request_id_names_a_reply_only_inside_its_own_chat(
    db_session: AsyncSession,
    wiki_archiver: MemoryToWikiArchiver,
) -> None:
    await _seed_chat(
        db_session,
        "request-id-owner",
        [
            _user_row("request-id-owner", "r-foreign", "Elsewhere?"),
            _reply_segment(
                "request-id-owner",
                "asst-foreign",
                "Elsewhere.",
                request_id="r-foreign",
                at=_TURN_START + timedelta(seconds=1),
            ),
        ],
    )
    await _seed_chat(db_session, "request-id-other", [])

    with pytest.raises(ChatCompoundServiceError) as exc_info:
        await stage_chat_compound_from_message(
            wiki_archiver,
            concept_name="ChatCompounds/2026-08/foreign",
            source_chat="request-id-other",
            source_message="r-foreign",
        )
    assert exc_info.value.code == "message_not_found"
