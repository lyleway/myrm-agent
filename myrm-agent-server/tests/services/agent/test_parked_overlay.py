"""The security overlay a parked turn keeps for its chat: what is stored, what a resume reads, and which park replaces it."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, func, select, update

from app.core.security.session_overlay import SecurityOverlaySpec
from app.database.models import Chat, ChatParkedOverlay
from app.platform_utils import get_session_factory
from app.services.agent.parked_overlay import continue_parked_security_overlay, park_security_overlay

_EXPLORE = SecurityOverlaySpec(preset="explore")
_REQUEST = SecurityOverlaySpec(trust_zone="local_trusted", approval_window_seconds=600)


def _chat_id() -> str:
    return f"chat-{uuid.uuid4().hex}"


async def _insert_chat(chat_id: str) -> None:
    async with get_session_factory()() as db:
        db.add(Chat(id=chat_id))
        await db.commit()


async def _delete_chat(chat_id: str) -> None:
    async with get_session_factory()() as db:
        await db.execute(delete(Chat).where(Chat.id == chat_id))
        await db.commit()


async def _set_trashed(chat_id: str, trashed: bool) -> None:
    """Trash and restore are soft: the chat row stays and only its ``deleted_at`` changes."""
    async with get_session_factory()() as db:
        await db.execute(update(Chat).where(Chat.id == chat_id).values(deleted_at=func.now() if trashed else None))
        await db.commit()


async def _kept_overlay_count(chat_id: str) -> int:
    async with get_session_factory()() as db:
        return int(await db.scalar(select(func.count()).where(ChatParkedOverlay.chat_id == chat_id)) or 0)


async def test_a_resume_continues_the_overlay_parked_on_its_chat() -> None:
    chat_id = _chat_id()
    await _insert_chat(chat_id)
    await park_security_overlay(chat_id, _EXPLORE)

    resumed = await continue_parked_security_overlay(chat_id, _REQUEST)

    assert resumed == _REQUEST.model_copy(update={"preset": "explore"})


async def test_a_park_of_a_chat_without_a_row_keeps_nothing() -> None:
    """A run whose id has no chat row (a board task runs under its task id) has no row to keep an overlay for."""
    chat_id = _chat_id()

    await park_security_overlay(chat_id, _EXPLORE)

    assert await _kept_overlay_count(chat_id) == 0
    assert await continue_parked_security_overlay(chat_id, _REQUEST) == _REQUEST


async def test_a_park_after_the_chat_is_permanently_deleted_keeps_nothing() -> None:
    chat_id = _chat_id()
    await _insert_chat(chat_id)
    await _delete_chat(chat_id)

    await park_security_overlay(chat_id, _EXPLORE)

    assert await _kept_overlay_count(chat_id) == 0


async def test_permanently_deleting_the_chat_removes_the_overlay_it_kept() -> None:
    chat_id = _chat_id()
    await _insert_chat(chat_id)
    await park_security_overlay(chat_id, _EXPLORE)

    await _delete_chat(chat_id)

    assert await _kept_overlay_count(chat_id) == 0


async def test_a_trashed_chat_keeps_its_parked_overlay_through_a_restore() -> None:
    chat_id = _chat_id()
    await _insert_chat(chat_id)
    await park_security_overlay(chat_id, _EXPLORE)
    resumed = _REQUEST.model_copy(update={"preset": "explore"})

    await _set_trashed(chat_id, trashed=True)
    assert await _kept_overlay_count(chat_id) == 1
    assert await continue_parked_security_overlay(chat_id, _REQUEST) == resumed

    await _set_trashed(chat_id, trashed=False)
    assert await continue_parked_security_overlay(chat_id, _REQUEST) == resumed


async def test_a_resume_of_a_chat_with_nothing_parked_keeps_its_own_overlay() -> None:
    assert await continue_parked_security_overlay(_chat_id(), _REQUEST) == _REQUEST


async def test_a_resume_stricter_than_the_parked_turn_keeps_its_own_preset() -> None:
    chat_id = _chat_id()
    await _insert_chat(chat_id)
    await park_security_overlay(chat_id, SecurityOverlaySpec(preset="accept_edits"))

    assert await continue_parked_security_overlay(chat_id, _EXPLORE) == _EXPLORE


async def test_a_later_park_replaces_the_overlay_kept_before() -> None:
    chat_id = _chat_id()
    await _insert_chat(chat_id)
    await park_security_overlay(chat_id, _EXPLORE)
    await park_security_overlay(chat_id, SecurityOverlaySpec(preset="accept_edits"))

    assert await continue_parked_security_overlay(chat_id, _REQUEST) == _REQUEST.model_copy(update={"preset": "accept_edits"})


async def test_a_stored_overlay_that_does_not_read_back_fails_closed() -> None:
    chat_id = _chat_id()
    await _insert_chat(chat_id)
    async with get_session_factory()() as db:
        db.add(ChatParkedOverlay(chat_id=chat_id, security_overlay={"preset": 7}))
        await db.commit()

    with pytest.raises(ValidationError):
        await continue_parked_security_overlay(chat_id, _REQUEST)
