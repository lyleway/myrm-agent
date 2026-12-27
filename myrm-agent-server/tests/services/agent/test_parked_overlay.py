"""The security overlay a parked turn keeps for its chat: what is stored, what a resume reads, and which park replaces it."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.core.security.session_overlay import SecurityOverlaySpec
from app.database.models import ChatParkedOverlay
from app.platform_utils import get_session_factory
from app.services.agent.parked_overlay import continue_parked_security_overlay, park_security_overlay

_EXPLORE = SecurityOverlaySpec(preset="explore")
_REQUEST = SecurityOverlaySpec(trust_zone="local_trusted", approval_window_seconds=600)


def _chat_id() -> str:
    return f"chat-{uuid.uuid4().hex}"


async def test_a_resume_continues_the_overlay_parked_on_its_chat() -> None:
    """No chat row is written: a new chat's row is committed only at its first generation event, and a clarification
    can come before it."""
    chat_id = _chat_id()
    await park_security_overlay(chat_id, _EXPLORE)

    resumed = await continue_parked_security_overlay(chat_id, _REQUEST)

    assert resumed == _REQUEST.model_copy(update={"preset": "explore"})


async def test_a_resume_of_a_chat_with_nothing_parked_keeps_its_own_overlay() -> None:
    assert await continue_parked_security_overlay(_chat_id(), _REQUEST) == _REQUEST


async def test_a_resume_stricter_than_the_parked_turn_keeps_its_own_preset() -> None:
    chat_id = _chat_id()
    await park_security_overlay(chat_id, SecurityOverlaySpec(preset="accept_edits"))

    assert await continue_parked_security_overlay(chat_id, _EXPLORE) == _EXPLORE


async def test_a_later_park_replaces_the_overlay_kept_before() -> None:
    chat_id = _chat_id()
    await park_security_overlay(chat_id, _EXPLORE)
    await park_security_overlay(chat_id, SecurityOverlaySpec(preset="accept_edits"))

    assert await continue_parked_security_overlay(chat_id, _REQUEST) == _REQUEST.model_copy(update={"preset": "accept_edits"})


async def test_a_stored_overlay_that_does_not_read_back_fails_closed() -> None:
    chat_id = _chat_id()
    async with get_session_factory()() as db:
        db.add(ChatParkedOverlay(chat_id=chat_id, security_overlay={"preset": 7}))
        await db.commit()

    with pytest.raises(ValidationError):
        await continue_parked_security_overlay(chat_id, _REQUEST)
