"""Tests for away_notice.record_away_outcome: the record the notification center lists, and the event the devices get."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.agent.stream_session.away_notice import record_away_outcome
from app.services.event.app_event_bus import AppEventType

_NOTIF_PATH = "app.services.infra.system_notification.SystemNotificationService.create_notification"
_BUS_PATH = "app.services.agent.stream_session.away_notice.get_event_bus"


@pytest.mark.asyncio
async def test_a_completed_turn_is_recorded_and_published_as_a_success_notification() -> None:
    bus = MagicMock()
    with patch(_NOTIF_PATH, new_callable=AsyncMock) as record, patch(_BUS_PATH, return_value=bus):
        await record_away_outcome(chat_id="chat-1", message_id="msg-1", failed=False)

    record.assert_awaited_once()
    assert record.call_args.kwargs["title"] == "Task Completed"
    assert record.call_args.kwargs["type"] == "success"
    assert record.call_args.kwargs["source"] == "offline_guardian"
    assert record.call_args.kwargs["meta_data"] == {"chat_id": "chat-1", "message_id": "msg-1", "action_url": "/chat-1"}

    bus.publish.assert_called_once()
    event = bus.publish.call_args.args[0]
    assert event.event_type == AppEventType.SYSTEM_NOTIFICATION
    assert event.data["title"] == "Task Completed"
    assert event.data["meta_data"] == {"chat_id": "chat-1", "message_id": "msg-1", "action_url": "/chat-1", "level": "success"}


@pytest.mark.asyncio
async def test_a_failed_turn_is_recorded_and_published_as_an_error_notification() -> None:
    bus = MagicMock()
    with patch(_NOTIF_PATH, new_callable=AsyncMock) as record, patch(_BUS_PATH, return_value=bus):
        await record_away_outcome(chat_id="chat-1", message_id="msg-1", failed=True)

    assert record.call_args.kwargs["title"] == "Task Failed"
    assert record.call_args.kwargs["type"] == "error"
    event = bus.publish.call_args.args[0]
    assert event.event_type == AppEventType.SYSTEM_NOTIFICATION
    assert event.data["title"] == "Task Failed"
    assert event.data["meta_data"]["level"] == "error"
    assert event.data["meta_data"]["chat_id"] == "chat-1"


@pytest.mark.asyncio
async def test_an_outcome_that_fails_to_record_is_not_published() -> None:
    bus = MagicMock()
    with (
        patch(_NOTIF_PATH, new_callable=AsyncMock, side_effect=RuntimeError("db down")),
        patch(_BUS_PATH, return_value=bus),
        pytest.raises(RuntimeError),
    ):
        await record_away_outcome(chat_id="chat-1", message_id="msg-1", failed=False)

    bus.publish.assert_not_called()


@pytest.mark.asyncio
async def test_a_chat_less_turn_is_recorded_without_an_event_to_push() -> None:
    bus = MagicMock()
    with patch(_NOTIF_PATH, new_callable=AsyncMock) as record, patch(_BUS_PATH, return_value=bus):
        await record_away_outcome(chat_id=None, message_id="msg-1", failed=False)

    record.assert_awaited_once()
    assert record.call_args.kwargs["meta_data"] == {"chat_id": None, "message_id": "msg-1", "action_url": None}
    bus.publish.assert_not_called()
