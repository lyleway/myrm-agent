"""GET /chats/{chat_id}/messages and /export carry each message's time with an offset.

The application database is SQLite, which keeps no offset on a ``DateTime(timezone=True)`` column, so a message read back
holds the UTC wall clock it was written with. A client that reads a time without an offset as its own local time shows
the message a whole zone away from when it was sent; with an offset, the client converts the instant to its own clock.
These tests write messages through the real database, read them through the real routes, and run with the process clock
at UTC+8, so a time that is read as the host's local time comes back eight hours off, on a UTC host too.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from httpx import ASGITransport

from app.database.models.chat import Chat, Message
from app.platform_utils import get_session_factory
from tests.support.host_clock import pin_host_clock_to_utc_plus_8
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="chats")

_FIRST = datetime(2026, 4, 17, 12, 30, 45, tzinfo=UTC)
_WRITTEN_AT = {"user text": _FIRST, "assistant text": _FIRST + timedelta(seconds=7)}


@pytest.fixture(autouse=True)
def _host_clock_at_utc_plus_8() -> Iterator[None]:
    """Run every test here with the process clock at UTC+8, so a time read as the host's local time is eight hours off."""
    with pin_host_clock_to_utc_plus_8():
        yield


@pytest.fixture
async def async_client() -> httpx.AsyncClient:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Content-Type": "application/json"},
        timeout=60.0,
    ) as client:
        yield client


async def _seed_chat() -> str:
    """A chat holding a user and an assistant message written at the known instants in ``_WRITTEN_AT``."""
    chat_id = f"test-created-at-{uuid.uuid4().hex[:8]}"
    async with get_session_factory()() as db:
        db.add(Chat(id=chat_id, title="Time offset chat", action_mode="fast", source="web"))
        for role, instant in (("user", _WRITTEN_AT["user text"]), ("assistant", _WRITTEN_AT["assistant text"])):
            db.add(
                Message(
                    id=f"{chat_id}-{role}",
                    chat_id=chat_id,
                    role=role,
                    content=f"{role} text",
                    sent_at=instant,
                    sent_timezone="Asia/Shanghai",
                    created_at=instant,
                )
            )
        await db.commit()
    return chat_id


def _assert_written_instants(items: list[dict[str, object]]) -> None:
    assert {item["content"] for item in items} == set(_WRITTEN_AT)
    for item in items:
        parsed = datetime.fromisoformat(str(item["createdAt"]))
        assert parsed.utcoffset() == timedelta(0), f"{item['createdAt']!r} carries no UTC offset"
        assert parsed == _WRITTEN_AT[str(item["content"])]


@pytest.mark.asyncio
async def test_the_messages_route_gives_each_created_at_with_a_utc_offset(async_client: httpx.AsyncClient) -> None:
    chat_id = await _seed_chat()

    res = await async_client.get(f"/api/v1/chats/{chat_id}/messages")
    assert res.status_code == 200, res.text

    _assert_written_instants(res.json()["data"]["messages"])


@pytest.mark.asyncio
async def test_the_export_route_gives_each_created_at_with_a_utc_offset(async_client: httpx.AsyncClient) -> None:
    chat_id = await _seed_chat()

    res = await async_client.get(f"/api/v1/chats/{chat_id}/export")
    assert res.status_code == 200, res.text

    _assert_written_instants(res.json()["data"]["messages"])
