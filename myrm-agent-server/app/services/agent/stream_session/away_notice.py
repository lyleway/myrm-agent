"""Announce how a turn that outlived its client ended.

[INPUT]
- app.services.event.app_event_bus::AppEvent, AppEventType, get_event_bus (POS: the announcement every channel hears)
- app.services.infra.system_notification::SystemNotificationService (POS: the notification-center record of the outcome)

[OUTPUT]
- record_away_outcome: keep the notification-center record of a turn that ended after its client left, and publish the
  outcome as a SYSTEM_NOTIFICATION when the turn belongs to a chat

[POS]
Leaf of the stream pump. The outcome is one event, so Web Push, the IM channels and the in-app feed all carry the same
message, and the record and the event never disagree about how the turn ended. A turn without a chat has no
conversation to open from a notification, so it is recorded only.
"""

from __future__ import annotations

import logging

from app.services.event.app_event_bus import AppEvent, AppEventType, get_event_bus
from app.services.infra.system_notification import SystemNotificationService

logger = logging.getLogger(__name__)

_SOURCE = "offline_guardian"
_COMPLETED: tuple[str, str, str] = (
    "Task Completed",
    "Your background task has successfully completed. You can view the results in the chat.",
    "success",
)
_FAILED: tuple[str, str, str] = (
    "Task Failed",
    "Your background task encountered an error and could not complete. Please check the chat for details.",
    "error",
)


async def record_away_outcome(*, chat_id: str | None, message_id: str, failed: bool) -> None:
    """Record how the turn ended, then publish it when the notification can point back to its chat."""
    title, message, level = _FAILED if failed else _COMPLETED
    meta_data: dict[str, object] = {
        "chat_id": chat_id,
        "message_id": message_id,
        "action_url": f"/{chat_id}" if chat_id else None,
    }
    await SystemNotificationService.create_notification(
        title=title,
        message=message,
        type=level,
        source=_SOURCE,
        meta_data=meta_data,
    )
    logger.info("Offline Guardian notification sent for: %s (%s)", message_id, level)
    if chat_id:
        get_event_bus().publish(
            AppEvent(
                event_type=AppEventType.SYSTEM_NOTIFICATION,
                data={"title": title, "message": message, "meta_data": {**meta_data, "level": level}},
            )
        )
