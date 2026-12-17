"""Chat message routes: cursor-paginated reads, focus flush, export reasoning and the failure answers.

``GET /chats/{chat_id}/messages`` and the export shape what the client renders from each stored message: an assistant
reply's reasoning leaves its content and rides in ``metadata.reasoning_content``, whichever of the two forms it was
stored in. These tests write messages through the real database and read them through the real routes; a service that
raises is injected only where the route's own error answer is the thing under test.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport

from app.database.models.chat import Chat, Message
from app.platform_utils import get_session_factory
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="chats")

_CHAT_SERVICE = "app.services.chat.chat_service.ChatService"
_FIRST = datetime(2026, 4, 17, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
async def async_client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Content-Type": "application/json"},
        timeout=60.0,
    ) as client:
        yield client


async def _seed_chat(*messages: tuple[str, str, dict[str, object] | None]) -> tuple[str, list[str]]:
    """A chat holding ``(role, content, extra_data)`` messages written one second apart; returns its id and message ids."""
    chat_id = f"test-messages-api-{uuid.uuid4().hex[:8]}"
    message_ids = [f"{chat_id}-m{index}" for index in range(len(messages))]
    async with get_session_factory()() as db:
        db.add(Chat(id=chat_id, title="Messages API chat", action_mode="fast", source="web"))
        for index, (role, content, extra_data) in enumerate(messages):
            instant = _FIRST + timedelta(seconds=index)
            db.add(
                Message(
                    id=message_ids[index],
                    chat_id=chat_id,
                    role=role,
                    content=content,
                    sent_at=instant,
                    sent_timezone="UTC",
                    created_at=instant,
                    extra_data=extra_data,
                )
            )
        await db.commit()
    return chat_id, message_ids


async def _read_page(client: httpx.AsyncClient, chat_id: str, query: str = "") -> dict[str, object]:
    res = await client.get(f"/api/v1/chats/{chat_id}/messages{query}")
    assert res.status_code == 200, res.text
    return res.json()["data"]


def _assert_internal_error(res: httpx.Response, operation: str, failing_call: AsyncMock) -> None:
    """The 500 comes from the injected failure, names the failed operation and keeps the exception text server-side."""
    failing_call.assert_awaited_once()
    assert res.status_code == 500
    assert f"{operation} failed" in res.text
    assert "boom" not in res.text


@pytest.mark.asyncio
async def test_reading_the_messages_of_an_unknown_chat_is_404(async_client: httpx.AsyncClient) -> None:
    res = await async_client.get("/api/v1/chats/no-such-chat/messages")

    assert res.status_code == 404


@pytest.mark.asyncio
async def test_a_think_block_in_a_reply_becomes_its_reasoning_content(async_client: httpx.AsyncClient) -> None:
    chat_id, _ = await _seed_chat(
        ("user", "<think>typed by the user</think>Which one?", None),
        ("assistant", "<think>weigh the options</think>Go with B.", {"model": "m-1"}),
    )

    page = await _read_page(async_client, chat_id)

    user, assistant = page["messages"]
    assert user["content"] == "<think>typed by the user</think>Which one?"
    assert user["metadata"] == {}
    assert assistant["content"] == "Go with B."
    assert assistant["metadata"] == {"model": "m-1", "reasoning_content": "weigh the options"}


@pytest.mark.asyncio
async def test_streamed_reasoning_is_renamed_to_reasoning_content(async_client: httpx.AsyncClient) -> None:
    chat_id, _ = await _seed_chat(
        ("user", "Which one?", None),
        ("assistant", "Go with B.", {"reasoning": "streamed thoughts", "model": "m-1"}),
    )

    page = await _read_page(async_client, chat_id)

    assert page["messages"][1]["metadata"] == {"reasoning_content": "streamed thoughts", "model": "m-1"}


@pytest.mark.asyncio
async def test_a_reply_that_already_has_reasoning_content_keeps_both_fields(async_client: httpx.AsyncClient) -> None:
    stored = {"reasoning": "streamed thoughts", "reasoning_content": "final thoughts"}
    chat_id, _ = await _seed_chat(("user", "Which one?", None), ("assistant", "Go with B.", stored))

    page = await _read_page(async_client, chat_id)

    assert page["messages"][1]["metadata"] == stored


@pytest.mark.asyncio
async def test_a_page_points_to_the_older_messages_by_its_oldest_message_id(async_client: httpx.AsyncClient) -> None:
    chat_id, (first, second, third) = await _seed_chat(("user", "one", None), ("assistant", "two", None), ("user", "three", None))

    newest = await _read_page(async_client, chat_id, "?limit=2")
    assert [m["messageId"] for m in newest["messages"]] == [second, third]
    assert newest["has_more"] is True
    assert newest["next_cursor"] == second

    oldest = await _read_page(async_client, chat_id, f"?limit=2&before={second}")
    assert [m["messageId"] for m in oldest["messages"]] == [first]
    assert oldest["has_more"] is False
    assert oldest["next_cursor"] is None


@pytest.mark.asyncio
async def test_a_service_failure_while_reading_messages_is_a_500(async_client: httpx.AsyncClient) -> None:
    with (
        patch(f"{_CHAT_SERVICE}.get_chat_metadata", new_callable=AsyncMock, return_value=object()),
        patch(f"{_CHAT_SERVICE}.get_messages_paginated", new_callable=AsyncMock, side_effect=RuntimeError("boom")) as failing,
    ):
        res = await async_client.get("/api/v1/chats/chat-1/messages")

    _assert_internal_error(res, "Get chat messages", failing)


@pytest.mark.asyncio
async def test_flushing_a_chat_clears_its_messages(async_client: httpx.AsyncClient) -> None:
    chat_id, _ = await _seed_chat(("user", "one", None), ("assistant", "two", None))

    res = await async_client.delete(f"/api/v1/chats/{chat_id}/messages")

    assert res.status_code == 200, res.text
    assert res.json()["data"] == {"cleared": True}
    assert (await _read_page(async_client, chat_id))["messages"] == []


@pytest.mark.asyncio
async def test_flushing_an_unknown_chat_is_404(async_client: httpx.AsyncClient) -> None:
    res = await async_client.delete("/api/v1/chats/no-such-chat/messages")

    assert res.status_code == 404


@pytest.mark.asyncio
async def test_a_service_failure_while_flushing_is_a_500(async_client: httpx.AsyncClient) -> None:
    with patch(f"{_CHAT_SERVICE}.focus_flush_session", new_callable=AsyncMock, side_effect=RuntimeError("boom")) as failing:
        res = await async_client.delete("/api/v1/chats/chat-1/messages")

    _assert_internal_error(res, "Focus flush messages", failing)


@pytest.mark.asyncio
async def test_a_service_failure_while_searching_messages_is_a_500(async_client: httpx.AsyncClient) -> None:
    with patch(f"{_CHAT_SERVICE}.search_messages", new_callable=AsyncMock, side_effect=RuntimeError("boom")) as failing:
        res = await async_client.get("/api/v1/chats/search", params={"q": "anything"})

    _assert_internal_error(res, "Search messages", failing)


@pytest.mark.asyncio
async def test_an_export_renames_streamed_reasoning_to_reasoning_content(async_client: httpx.AsyncClient) -> None:
    chat_id, _ = await _seed_chat(
        ("user", "Which one?", None),
        ("assistant", "Go with B.", {"reasoning": "streamed thoughts", "model": "m-1"}),
    )

    res = await async_client.get(f"/api/v1/chats/{chat_id}/export")

    assert res.status_code == 200, res.text
    exported = res.json()["data"]["messages"][1]
    assert exported["metadata"] == {"reasoning_content": "streamed thoughts", "model": "m-1"}


@pytest.mark.asyncio
async def test_a_service_failure_while_exporting_is_a_500(async_client: httpx.AsyncClient) -> None:
    with (
        patch(f"{_CHAT_SERVICE}.get_chat_metadata", new_callable=AsyncMock, return_value=object()),
        patch(f"{_CHAT_SERVICE}.get_all_messages", new_callable=AsyncMock, side_effect=RuntimeError("boom")) as failing,
    ):
        res = await async_client.get("/api/v1/chats/chat-1/export")

    _assert_internal_error(res, "Export chat", failing)
