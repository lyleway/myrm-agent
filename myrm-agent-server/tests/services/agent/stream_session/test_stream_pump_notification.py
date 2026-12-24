"""Tests for stream_pump.py Offline Guardian notification logic.

Validates that:
1. Successful offline long-running tasks produce type="success" notifications
2. Failed offline long-running tasks produce type="error" notifications
3. Online tasks (user connected) do NOT produce notifications
4. Cancelled tasks do NOT produce notifications
5. SSE error chunks are detected and produce error notifications
6. The outcome of a detached long turn is published once as a SYSTEM_NOTIFICATION
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.agent.stream_session.stream_pump import pump_to_buffer
from app.services.event.app_event_bus import AppEventType

_PUMP_STREAM_PATH = "app.services.agent.stream_session.stream_pump.generate_cancellable_stream"
_NOTIF_PATH = "app.services.infra.system_notification.SystemNotificationService.create_notification"
_BUS_PATH = "app.services.agent.stream_session.away_notice.get_event_bus"


def _make_session(
    *,
    is_long_running: bool = True,
    is_cancelled: bool = False,
    is_disconnected: bool = True,
    chat_id: str = "test-chat-123",
    message_id: str = "test-msg-456",
) -> MagicMock:
    session = MagicMock()
    session.cancel_token.is_cancelled = is_cancelled
    session.had_fatal_error = False
    session.request.chat_id = chat_id
    session.request.message_id = message_id
    session.params.project_id = None
    session.collector = MagicMock()
    session.collector.has_subscribers = False
    session.http_request.is_disconnected = AsyncMock(return_value=is_disconnected)
    session.registry.remove = AsyncMock()
    # 0.0 means "start unknown": the pump then treats the turn as short.
    session.stream_started_at_monotonic = time.monotonic() - 31.0 if is_long_running else 0.0
    session.last_activity_monotonic = time.monotonic()
    return session


def _make_buffer() -> MagicMock:
    buf = MagicMock()
    buf.append = AsyncMock()
    buf.end_stream = AsyncMock()
    buf.subscribe = MagicMock(return_value=iter([]))
    return buf


async def _run_pump(session: MagicMock, buf: MagicMock, gen):
    """Helper to run pump_to_buffer with patched dependencies."""
    with (
        patch(_PUMP_STREAM_PATH, return_value=gen),
        patch(_NOTIF_PATH, new_callable=AsyncMock) as mock_notif,
    ):
        await pump_to_buffer(session, buf)
    return mock_notif


@pytest.mark.asyncio
async def test_offline_success_notification():
    """Offline long-running task completes successfully → type=success notification."""
    session = _make_session()
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "hello"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_called_once()
    call_kwargs = mock_notif.call_args[1]
    assert call_kwargs["type"] == "success"
    assert call_kwargs["title"] == "Task Completed"
    assert call_kwargs["source"] == "offline_guardian"
    assert call_kwargs["meta_data"]["action_url"] == "/test-chat-123"


@pytest.mark.asyncio
async def test_offline_error_from_exception_notification():
    """Offline long-running task raises exception → type=error notification."""
    session = _make_session()
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "partial"}\n\n'
        raise RuntimeError("LLM 529 exhausted")

    mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_called_once()
    call_kwargs = mock_notif.call_args[1]
    assert call_kwargs["type"] == "error"
    assert call_kwargs["title"] == "Task Failed"


@pytest.mark.asyncio
async def test_offline_error_from_sse_error_chunk():
    """Offline task yields SSE error chunk (harness-layer error) → type=error notification."""
    session = _make_session()
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "partial work"}\n\n'
        yield 'data: {"type": "error", "data": "LLM overloaded", "messageId": "test"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_called_once()
    call_kwargs = mock_notif.call_args[1]
    assert call_kwargs["type"] == "error"
    assert call_kwargs["title"] == "Task Failed"


@pytest.mark.asyncio
async def test_online_task_no_notification():
    """Online task (user connected) → no notification created."""
    session = _make_session(is_disconnected=False)
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "hello"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())
    mock_notif.assert_not_called()


@pytest.mark.asyncio
async def test_cancelled_task_no_notification():
    """Cancelled task → no notification created."""
    session = _make_session(is_cancelled=True)
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "hello"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())
    mock_notif.assert_not_called()


@pytest.mark.asyncio
async def test_short_task_no_notification():
    """Non-long-running task → no notification created."""
    session = _make_session(is_long_running=False)
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "hello"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())
    mock_notif.assert_not_called()


@pytest.mark.asyncio
async def test_detached_turn_past_the_duration_threshold_notifies():
    """A client that left a turn running ≥30s is told when it ends."""
    session = _make_session(is_long_running=False)
    session.stream_started_at_monotonic = time.monotonic() - 31.0
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "hello"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())

    assert mock_notif.call_count == 1


@pytest.mark.asyncio
async def test_attached_listener_suppresses_the_offline_notification():
    """A frontend listener still attached to the turn → no offline notification."""
    session = _make_session(is_long_running=False)
    session.stream_started_at_monotonic = time.monotonic() - 31.0
    session.collector.has_subscribers = True
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "hello"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())
    mock_notif.assert_not_called()


@pytest.mark.asyncio
async def test_error_notification_message_is_user_friendly():
    """Error notification message should NOT leak technical details."""
    session = _make_session()
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "error", "data": "HTTP 429 rate_limit_exceeded"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())

    call_kwargs = mock_notif.call_args[1]
    assert "429" not in call_kwargs["message"]
    assert "rate_limit" not in call_kwargs["message"]
    assert "check the chat" in call_kwargs["message"].lower()


@pytest.mark.asyncio
async def test_meta_data_contains_chat_and_message_id():
    """Notification meta_data must contain chat_id and message_id for frontend routing."""
    session = _make_session(chat_id="chat-abc", message_id="msg-xyz")
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "done"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())

    meta = mock_notif.call_args[1]["meta_data"]
    assert meta["chat_id"] == "chat-abc"
    assert meta["message_id"] == "msg-xyz"
    assert meta["action_url"] == "/chat-abc"


@pytest.mark.asyncio
async def test_multiple_error_chunks_only_one_notification():
    """Multiple SSE error chunks should still produce only ONE notification."""
    session = _make_session()
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "error", "data": "first error"}\n\n'
        yield 'data: {"type": "error", "data": "second error"}\n\n'
        yield 'data: {"type": "error", "data": "third error"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_called_once()
    assert mock_notif.call_args[1]["type"] == "error"


@pytest.mark.asyncio
async def test_empty_stream_success_notification():
    """Empty stream (0 chunks) still counts as successful if no errors."""
    session = _make_session()
    buf = _make_buffer()

    async def _gen():
        return
        yield  # make it an async generator

    mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_called_once()
    assert mock_notif.call_args[1]["type"] == "success"


@pytest.mark.asyncio
async def test_had_fatal_error_session_flag_produces_error_notification():
    """session.had_fatal_error=True → error notification regardless of stream content."""
    session = _make_session()
    session.had_fatal_error = True
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "looks ok"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_called_once()
    assert mock_notif.call_args[1]["type"] == "error"


@pytest.mark.asyncio
async def test_cancelled_error_with_token_suppresses_notification():
    """asyncio.CancelledError + cancel_token.is_cancelled=True → no notification."""
    import asyncio as _asyncio

    session = _make_session(is_cancelled=True)
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "partial"}\n\n'
        raise _asyncio.CancelledError()

    mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_not_called()


@pytest.mark.asyncio
async def test_cancelled_error_without_token_sends_success():
    """asyncio.CancelledError but cancel_token NOT set → success notification (external timeout)."""
    import asyncio as _asyncio

    session = _make_session(is_cancelled=False)
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "partial"}\n\n'
        raise _asyncio.CancelledError()

    mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_called_once()
    assert mock_notif.call_args[1]["type"] == "success"


@pytest.mark.asyncio
async def test_whitespace_only_chunks_ignored():
    """Chunks that are whitespace-only should not be processed for error detection."""
    session = _make_session()
    buf = _make_buffer()

    async def _gen():
        yield "   \n\n"
        yield "\n"
        yield 'data: {"type": "message", "data": "real content"}\n\n'

    mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_called_once()
    assert mock_notif.call_args[1]["type"] == "success"


@pytest.mark.asyncio
async def test_a_detached_turn_publishes_its_outcome_on_the_event_bus():
    """The outcome reaches the devices as one SYSTEM_NOTIFICATION, not only the notification center."""
    session = _make_session(chat_id="chat-abc")
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "done"}\n\n'

    bus = MagicMock()
    with patch(_BUS_PATH, return_value=bus):
        await _run_pump(session, buf, _gen())

    bus.publish.assert_called_once()
    event = bus.publish.call_args.args[0]
    assert event.event_type == AppEventType.SYSTEM_NOTIFICATION
    assert event.data["meta_data"] == {
        "chat_id": "chat-abc",
        "message_id": "test-msg-456",
        "action_url": "/chat-abc",
        "level": "success",
    }


@pytest.mark.asyncio
async def test_a_failed_detached_turn_publishes_an_error_outcome():
    """A turn that ends in an SSE error is published as an error, so the devices show it as a failure."""
    session = _make_session()
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "error", "data": "LLM overloaded"}\n\n'

    bus = MagicMock()
    with patch(_BUS_PATH, return_value=bus):
        await _run_pump(session, buf, _gen())

    bus.publish.assert_called_once()
    assert bus.publish.call_args.args[0].data["meta_data"]["level"] == "error"


@pytest.mark.parametrize(
    "session_kwargs",
    [{"is_long_running": False}, {"is_cancelled": True}, {"is_disconnected": False}],
    ids=["short-turn", "cancelled", "client-present"],
)
@pytest.mark.asyncio
async def test_no_outcome_is_announced_unless_a_turn_outlived_its_client(session_kwargs: dict[str, object]):
    """Only a turn that ran long and lost its client is announced; the other cases stay silent on every channel."""
    session = _make_session(**session_kwargs)
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "hello"}\n\n'

    bus = MagicMock()
    with patch(_BUS_PATH, return_value=bus):
        mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_not_called()
    bus.publish.assert_not_called()


@pytest.mark.asyncio
async def test_a_chat_less_detached_turn_is_recorded_but_not_published():
    """Without a chat there is no conversation to open from a notification: the record stays, nothing is pushed."""
    session = _make_session(chat_id=None)
    buf = _make_buffer()

    async def _gen():
        yield 'data: {"type": "message", "data": "hello"}\n\n'

    bus = MagicMock()
    with patch(_BUS_PATH, return_value=bus):
        mock_notif = await _run_pump(session, buf, _gen())

    mock_notif.assert_called_once()
    assert mock_notif.call_args.kwargs["meta_data"]["chat_id"] is None
    bus.publish.assert_not_called()
