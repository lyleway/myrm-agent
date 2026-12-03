"""Tests for WebuiVoiceWorkNotifier."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.channel_bridge.persistent_background import BACKGROUND_SOURCE_VOICE
from app.database.models.chat import VOICE_BACKGROUND_TASK_NOTICE_KEY
from app.services.event.app_event_bus import ServerEventBus


def _make_event_bus() -> ServerEventBus:
    return ServerEventBus()


@contextmanager
def _web_chat_recording_messages() -> Iterator[AsyncMock]:
    """A web chat the notifier can deliver to; yields the stand-in for appending a message to it."""
    chat = MagicMock()
    chat.source = "web"
    append_message = AsyncMock()
    with (
        patch(
            "app.core.channel_bridge.webui_voice_work_notifier.ChatService.get_chat_by_id",
            new=AsyncMock(return_value=chat),
        ),
        patch("app.core.channel_bridge.webui_voice_work_notifier.ChatService.append_message", new=append_message),
        patch(
            "app.core.channel_bridge.webui_voice_work_notifier.get_event_bus",
            return_value=MagicMock(publish=MagicMock()),
        ),
        patch("app.core.channel_bridge.webui_voice_work_notifier._format_notification", return_value="Title\nBody"),
    ):
        yield append_message


def _voice_done_payload(
    *,
    task_id: str = "task-v1",
    source_chat_id: str = "web-chat-1",
    status: str = "completed",
    locale: str = "en",
) -> dict[str, object]:
    return {
        "background_source": BACKGROUND_SOURCE_VOICE,
        "source_chat_id": source_chat_id,
        "task_id": task_id,
        "status": status,
        "title": "research topic",
        "result": "summary ready",
        "locale": locale,
    }


class TestWebuiVoiceWorkNotifier:
    @pytest.mark.asyncio
    async def test_start_stop_lifecycle(self) -> None:
        from app.core.channel_bridge.webui_voice_work_notifier import WebuiVoiceWorkNotifier

        bus = _make_event_bus()
        notifier = WebuiVoiceWorkNotifier(bus)

        await notifier.start()
        assert notifier._task is not None
        assert notifier._queue is not None

        await notifier.stop()
        assert notifier._task is None
        assert notifier._queue is None

    @pytest.mark.asyncio
    async def test_deliver_skips_non_voice_source(self) -> None:
        from app.core.channel_bridge.webui_voice_work_notifier import WebuiVoiceWorkNotifier

        bus = _make_event_bus()
        notifier = WebuiVoiceWorkNotifier(bus)

        with patch(
            "app.core.channel_bridge.webui_voice_work_notifier.ChatService.get_chat_by_id",
            new=AsyncMock(),
        ) as get_chat:
            await notifier._deliver({"background_source": "btw", "task_id": "t1"})
            get_chat.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("source", "channel_session_key", "told_by"),
        [
            ("web", None, "this notifier"),
            ("web", "web:session:7", "this notifier"),
            ("discord", None, "this notifier"),
            ("discord", "discord:dm:42", "the IM notifier"),
        ],
        ids=["web-chat", "web-chat-with-a-channel-key", "fork-of-an-im-chat", "chat-with-a-channel-peer"],
    )
    async def test_a_chat_is_told_by_exactly_one_of_the_two_notifiers(
        self, source: str, channel_session_key: str | None, told_by: str
    ) -> None:
        """Each chat is told by exactly one of the two notifiers: none is told twice or by nobody.

        The IM notifier tells the non-web chats that have a channel peer, this one the rest. A fork of an IM chat keeps
        the source of its parent and starts without the peer, so a rule on the source alone would leave it with neither;
        a web chat is never pushed to a channel, whatever key it carries, so a rule on the peer alone would leave it
        with neither.
        """
        from app.core.channel_bridge.btw_notifier import BtwTaskNotifier
        from app.core.channel_bridge.webui_voice_work_notifier import WebuiVoiceWorkNotifier

        chat = MagicMock(source=source, channel_session_key=channel_session_key)
        gateway = MagicMock()
        gateway.bus.send_now = AsyncMock(return_value="mid-1")
        append_message = AsyncMock()
        payload = {**_voice_done_payload(), "chat_id": "web-chat-1"}

        with (
            patch("app.services.chat.chat_service.ChatService.get_chat_by_id", new=AsyncMock(return_value=chat)),
            patch("app.services.chat.chat_service.ChatService.append_message", new=append_message),
            patch("app.core.channel_bridge.channel_gateway", gateway),
            patch("app.remote_access.web_deep_link.resolve_web_handoff_components", new=AsyncMock(return_value=())),
            patch("app.core.channel_bridge.webui_voice_work_notifier.get_event_bus", return_value=MagicMock(publish=MagicMock())),
        ):
            await BtwTaskNotifier(_make_event_bus())._deliver(payload)
            await WebuiVoiceWorkNotifier(_make_event_bus())._deliver(payload)

        sent_by_the_channel, appended_to_the_chat = gateway.bus.send_now.await_count, append_message.await_count
        assert (sent_by_the_channel, appended_to_the_chat) == ((0, 1) if told_by == "this notifier" else (1, 0))

    @pytest.mark.asyncio
    async def test_deliver_appends_web_chat_and_publishes_sse(self) -> None:
        from app.core.channel_bridge.webui_voice_work_notifier import WebuiVoiceWorkNotifier

        bus = _make_event_bus()
        notifier = WebuiVoiceWorkNotifier(bus)

        chat = MagicMock()
        chat.source = "web"
        append_message = AsyncMock()
        publish = MagicMock()

        with (
            patch(
                "app.core.channel_bridge.webui_voice_work_notifier.ChatService.get_chat_by_id",
                new=AsyncMock(return_value=chat),
            ),
            patch(
                "app.core.channel_bridge.webui_voice_work_notifier.ChatService.append_message",
                new=append_message,
            ),
            patch(
                "app.core.channel_bridge.webui_voice_work_notifier.get_event_bus",
                return_value=MagicMock(publish=publish),
            ),
            patch(
                "app.core.channel_bridge.webui_voice_work_notifier._format_notification",
                return_value="Title line\nBody text",
            ),
        ):
            await notifier._deliver(_voice_done_payload())

        append_message.assert_called_once()
        kwargs = append_message.call_args.kwargs
        assert kwargs["chat_id"] == "web-chat-1"
        assert kwargs["message_id"] == "voice_bg_done_task-v1_completed"
        assert kwargs["extra_data"][VOICE_BACKGROUND_TASK_NOTICE_KEY] is True

        publish.assert_called_once()
        meta = publish.call_args[0][0].data["meta_data"]
        assert meta["kind"] == "voice_background_task_done"
        assert meta["chat_id"] == "web-chat-1"
        assert ("task-v1", "completed") in notifier._delivered

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "level"),
        [
            ("completed", "success"),
            ("pending_review", "info"),
            ("blocked", "warning"),
            ("rejected", "warning"),
            ("failed", "error"),
        ],
    )
    async def test_deliver_declares_the_level_the_toast_is_styled_by(self, status: str, level: str) -> None:
        from app.core.channel_bridge.webui_voice_work_notifier import WebuiVoiceWorkNotifier

        notifier = WebuiVoiceWorkNotifier(_make_event_bus())
        publish = MagicMock()

        with (
            _web_chat_recording_messages(),
            patch(
                "app.core.channel_bridge.webui_voice_work_notifier.get_event_bus",
                return_value=MagicMock(publish=publish),
            ),
        ):
            await notifier._deliver(_voice_done_payload(status=status))

        # A WebUI toast without a declared level is a success: a task waiting for the user's say must not look like one.
        assert publish.call_args[0][0].data["meta_data"]["level"] == level

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("locale", "hint"),
        [
            ("en", "It has stopped and needs your attention. The chat says why."),
            ("zh-CN", "它已暂停，需要你处理，原因见聊天消息。"),
        ],
    )
    async def test_a_blocked_notice_title_carries_the_hint_the_page_speaks(self, locale: str, hint: str) -> None:
        from app.core.channel_bridge.webui_voice_work_notifier import WebuiVoiceWorkNotifier

        notifier = WebuiVoiceWorkNotifier(_make_event_bus())
        publish = MagicMock()

        with (
            _web_chat_recording_messages() as append_message,
            patch(
                "app.core.channel_bridge.webui_voice_work_notifier.get_event_bus",
                return_value=MagicMock(publish=publish),
            ),
        ):
            await notifier._deliver(_voice_done_payload(status="blocked", locale=locale))

        data = publish.call_args[0][0].data
        # The page speaks the title and nothing of the reason below it, so the title says the task waits for the user.
        assert data["title"] == f"Title {hint}"
        # The chat message keeps the notice as formatted: the reason is read there, not spoken.
        assert data["message"] == "Title\nBody"
        assert append_message.call_args.kwargs["content"] == "Title\nBody"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", ["completed", "pending_review", "rejected", "failed"])
    async def test_the_title_of_any_other_outcome_is_the_first_line_alone(self, status: str) -> None:
        from app.core.channel_bridge.webui_voice_work_notifier import WebuiVoiceWorkNotifier

        notifier = WebuiVoiceWorkNotifier(_make_event_bus())
        publish = MagicMock()

        with (
            _web_chat_recording_messages(),
            patch(
                "app.core.channel_bridge.webui_voice_work_notifier.get_event_bus",
                return_value=MagicMock(publish=publish),
            ),
        ):
            await notifier._deliver(_voice_done_payload(status=status))

        assert publish.call_args[0][0].data["title"] == "Title"

    @pytest.mark.asyncio
    async def test_deliver_dedupes_the_same_outcome_of_a_task(self) -> None:
        from app.core.channel_bridge.webui_voice_work_notifier import WebuiVoiceWorkNotifier

        notifier = WebuiVoiceWorkNotifier(_make_event_bus())

        with _web_chat_recording_messages() as append_message:
            payload = _voice_done_payload()
            await notifier._deliver(payload)
            await notifier._deliver(payload)

        append_message.assert_called_once()

    @pytest.mark.asyncio
    async def test_deliver_tells_each_outcome_of_a_task_when_it_goes_on_after_being_blocked(self) -> None:
        from app.core.channel_bridge.webui_voice_work_notifier import WebuiVoiceWorkNotifier

        notifier = WebuiVoiceWorkNotifier(_make_event_bus())

        with _web_chat_recording_messages() as append_message:
            for status in ("blocked", "completed", "completed"):
                await notifier._deliver(_voice_done_payload(status=status))

        # One notice per outcome: a message id is the chat's row key, so the outcomes cannot share one.
        assert [call.kwargs["message_id"] for call in append_message.call_args_list] == [
            "voice_bg_done_task-v1_blocked",
            "voice_bg_done_task-v1_completed",
        ]
