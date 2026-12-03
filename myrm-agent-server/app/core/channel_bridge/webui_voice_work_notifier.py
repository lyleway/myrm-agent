"""WebUI voice background work completion — chat transcript + SSE for voice-spawned Kanban tasks.

[INPUT]
- app.services.event.app_event_bus::ServerEventBus, AppEvent, AppEventType (POS: global SSE bus)
- app.services.chat.chat_service::ChatService (POS: message persistence)
- app.database.models.chat::VOICE_BACKGROUND_TASK_NOTICE_KEY (POS: system-notice marker on the persisted message)
- app.core.channel_bridge.btw_notifier::_format_notification (POS: i18n notification body)
- app.channels.i18n::channel_t (POS: the localized hint a blocked task's title line carries)
- app.core.channel_bridge.persistent_background::BACKGROUND_SOURCE_VOICE (POS: voice spawn marker)

[OUTPUT]
- WebuiVoiceWorkNotifier: BACKGROUND_TASK_DONE subscriber for voice work of every chat that has no channel peer; one notice per outcome of a task

[POS]
Server business layer. Tells the chats BtwTaskNotifier skips: a web chat, and a chat with no channel peer (a fork of an IM chat).
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from datetime import datetime, timezone

from app.channels.i18n import channel_t
from app.core.channel_bridge.btw_notifier import _format_notification
from app.core.channel_bridge.persistent_background import BACKGROUND_SOURCE_VOICE
from app.core.infra.background_task import spawn_observed_task
from app.database.models.chat import VOICE_BACKGROUND_TASK_NOTICE_KEY
from app.services.chat.chat_service import ChatService
from app.services.event.app_event_bus import (
    AppEvent,
    AppEventType,
    ServerEventBus,
    get_event_bus,
)

logger = logging.getLogger(__name__)

_MAX_DELIVERED_NOTICES = 512

# The level the WebUI styles a notice's toast by; a toast without one is shown as a success. It follows the headline icon
# of `_format_notification`: only a task that finished is a success, one that waits for the user's say or for a review is
# not, and any other outcome (failed) is an error.
_NOTICE_LEVELS = {
    "completed": "success",
    "pending_review": "info",
    "blocked": "warning",
    "rejected": "warning",
}


class WebuiVoiceWorkNotifier:
    """Append voice background task results to the originating WebUI chat.

    A task is told once per outcome: a task that stopped as blocked and goes on after the user allowed what it waited
    for finishes with a notice of its own, while a repeat of an outcome already told is dropped.
    """

    def __init__(self, event_bus: ServerEventBus) -> None:
        self._bus = event_bus
        self._queue: asyncio.Queue[AppEvent] | None = None
        self._task: asyncio.Task[None] | None = None
        self._delivered: set[tuple[str, str]] = set()
        self._delivered_order: deque[tuple[str, str]] = deque()

    async def start(self) -> None:
        self._queue = self._bus.subscribe()
        self._task = spawn_observed_task(self._loop(), name="webui-voice-work-notifier")
        logger.info("WebuiVoiceWorkNotifier started")

    async def stop(self) -> None:
        if self._queue:
            try:
                self._bus.unsubscribe(self._queue)
            except Exception as exc:
                logger.warning("Failed to unsubscribe WebuiVoiceWorkNotifier: %s", exc)
            self._queue = None
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.warning("WebuiVoiceWorkNotifier task error during stop: %s", exc)
            self._task = None
        self._delivered.clear()
        self._delivered_order.clear()
        logger.info("WebuiVoiceWorkNotifier stopped")

    async def _loop(self) -> None:
        assert self._queue is not None
        while True:
            event = await self._queue.get()
            if event.event_type != AppEventType.BACKGROUND_TASK_DONE:
                continue
            try:
                await self._deliver(event.data)
            except Exception:
                # One undeliverable event must not stop the notifier for every later task.
                logger.exception("WebuiVoiceWorkNotifier delivery failed")

    def _remember_delivery(self, notice: tuple[str, str]) -> None:
        if notice in self._delivered:
            return
        self._delivered.add(notice)
        self._delivered_order.append(notice)
        while len(self._delivered_order) > _MAX_DELIVERED_NOTICES:
            old = self._delivered_order.popleft()
            self._delivered.discard(old)

    async def _deliver(self, data: dict[str, object]) -> None:
        if str(data.get("background_source", "")) != BACKGROUND_SOURCE_VOICE:
            return

        source_chat_id = str(data.get("source_chat_id", "") or data.get("chat_id", "")).strip()
        if not source_chat_id:
            return

        task_id = str(data.get("task_id", ""))
        status = str(data.get("status", ""))
        if not task_id or (task_id, status) in self._delivered:
            return

        chat = await ChatService.get_chat_by_id(source_chat_id)
        if chat is None or (chat.source != "web" and chat.channel_session_key):
            return

        title = str(data.get("title", ""))
        result = str(data.get("result", ""))
        locale = str(data.get("locale", "en"))
        content = _format_notification(status, title, result, locale)
        title_line = content.split("\n", maxsplit=1)[0][:120]
        if status == "blocked":
            # The page speaks this line and nothing of the reason below it; the hint tells the listener to look at the chat.
            title_line = f"{title_line} {channel_t(locale, 'background_blocked_voice_hint')}"
        # The id is the message's row key in the chat, so each outcome of a task needs its own.
        message_id = f"voice_bg_done_{task_id}_{status}"
        sent_at = datetime.now(tz=timezone.utc)

        try:
            await ChatService.append_message(
                chat_id=source_chat_id,
                role="assistant",
                content=content,
                sent_at=sent_at,
                sent_timezone="UTC",
                message_id=message_id,
                extra_data={
                    VOICE_BACKGROUND_TASK_NOTICE_KEY: True,
                    "task_id": task_id,
                    "status": status,
                },
            )
            get_event_bus().publish(
                AppEvent(
                    event_type=AppEventType.SYSTEM_NOTIFICATION,
                    data={
                        "title": title_line,
                        "message": content,
                        "meta_data": {
                            "kind": "voice_background_task_done",
                            "chat_id": source_chat_id,
                            "task_id": task_id,
                            "status": status,
                            "level": _NOTICE_LEVELS.get(status, "error"),
                        },
                    },
                )
            )
            self._remember_delivery((task_id, status))
            logger.info(
                "Voice background task result recorded for web chat=%s task=%s",
                source_chat_id,
                task_id,
            )
        except Exception:
            logger.exception(
                "Failed to deliver voice background result chat=%s task=%s",
                source_chat_id,
                task_id,
            )
