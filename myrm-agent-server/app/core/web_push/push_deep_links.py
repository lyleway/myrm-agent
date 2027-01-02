"""Resolve Web Push click-through URLs from ServerEventBus events.

Mirrors in-app SSE navigation targets in the WebUI (see useGlobalEvents router.push).
Returns same-origin relative paths only; the service worker validates before openWindow.

[INPUT]
- app.services.event.app_event_bus::AppEvent, AppEventType

[OUTPUT]
- resolve_push_url: Map AppEvent → relative path for push payload `url` (task approvals without chat_id open `/?approval=`)
- resolve_mobile_push_url: the same event → the same-origin path of the paired-phone surface (`/mobile`), for push payload `mobile_url`

[POS]
Pure routing helper for WebPushDispatcher. Reuses chat path convention from
app.remote_access.web_deep_link::build_web_chat_url (path-only, no base URL).
"""

from __future__ import annotations

from urllib.parse import quote

from app.services.event.app_event_bus import AppEvent, AppEventType

_DEFAULT_URL = "/"
_SETTINGS_SYSTEM = "/settings/system"
_SETTINGS_WORKBENCH = "/settings/workbench"
# `component` of the HEALTH_ALERT that scheduled instance backups raise (auto_backup.ALERT_COMPONENT).
_BACKUP_ALERT_COMPONENT = "instance_backup"
# `component` of the HEALTH_ALERT that the scheduled cloud sync of memories raises (remote_sync.ALERT_COMPONENT).
_CLOUD_SYNC_ALERT_COMPONENT = "remote_memory_backup"
_SETTINGS_CLOUD_SYNC = "/settings/memory?sub=cloud-backup"
_SETTINGS_CHANNELS = "/settings/channels"
_SETTINGS_CREDENTIALS = "/settings/credentials"


def _chat_path(chat_id: str) -> str | None:
    normalized = chat_id.strip()
    if not normalized:
        return None
    return f"/{quote(normalized, safe='')}"


def _first_chat_id(data: dict[str, object]) -> str:
    for key in ("chat_id", "session_id"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    meta = data.get("meta_data")
    if isinstance(meta, dict):
        meta_chat = meta.get("chat_id")
        if isinstance(meta_chat, str) and meta_chat.strip():
            return meta_chat.strip()

    return ""


def _approval_id(data: dict[str, object]) -> str:
    value = data.get("approval_id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def resolve_push_url(event: AppEvent) -> str:
    """Return a same-origin relative path for notification click-through."""
    data: dict[str, object] = dict(event.data)
    event_type = event.event_type

    if event_type == AppEventType.APPROVAL_REQUIRED:
        chat_id = _first_chat_id(data)
        approval_id = _approval_id(data)
        if chat_id:
            path = _chat_path(chat_id)
            if path and approval_id:
                return f"{path}?approval={quote(approval_id, safe='')}"
            if path:
                return path
        if approval_id:
            # Task-owned approvals have no chat; the global ?approval= entry opens the approval drawer anywhere.
            return f"/?approval={quote(approval_id, safe='')}"
        return _DEFAULT_URL

    if event_type in {
        AppEventType.GOAL_TERMINAL,
        AppEventType.BACKGROUND_TASK_DONE,
        AppEventType.SYSTEM_NOTIFICATION,
    }:
        # Kanban review requests jump straight to the board filtered to the
        # in-review column, so the user acts on the pending task without
        # hunting through boards. Other task outcomes keep the chat context.
        if event_type == AppEventType.BACKGROUND_TASK_DONE:
            board_id = data.get("board_id")
            status = data.get("status")
            if isinstance(board_id, str) and board_id.strip() and status == "pending_review":
                board = board_id.strip()
                return f"/settings/kanban?board_id={quote(board, safe='')}&status=in_review"
        chat_id = _first_chat_id(data)
        if chat_id:
            path = _chat_path(chat_id)
            if path:
                return path
        return _DEFAULT_URL

    if event_type == AppEventType.HEALTH_ALERT and data.get("component") == _BACKUP_ALERT_COMPONENT:
        return _SETTINGS_WORKBENCH

    if event_type == AppEventType.HEALTH_ALERT and data.get("component") == _CLOUD_SYNC_ALERT_COMPONENT:
        return _SETTINGS_CLOUD_SYNC

    if event_type in {AppEventType.HEALTH_ALERT, AppEventType.BUDGET_ALERT}:
        return _SETTINGS_SYSTEM

    if event_type == AppEventType.CHANNEL_DISCONNECTED:
        return _SETTINGS_CHANNELS

    if event_type == AppEventType.OAUTH_REAUTH_REQUIRED:
        return _SETTINGS_CREDENTIALS

    return _DEFAULT_URL


def resolve_mobile_push_url(event: AppEvent) -> str:
    """Return a same-origin path on the paired-phone surface for notification click-through, or ``/mobile``."""
    data: dict[str, object] = dict(event.data)
    event_type = event.event_type
    mobile_root = "/mobile"
    if event_type in {
        AppEventType.APPROVAL_REQUIRED,
        AppEventType.GOAL_TERMINAL,
        AppEventType.BACKGROUND_TASK_DONE,
        AppEventType.SYSTEM_NOTIFICATION,
    }:
        chat_id = _first_chat_id(data)
        if chat_id:
            path = f"/mobile/status/{quote(chat_id.strip(), safe='')}"
            approval_id = _approval_id(data)
            if event_type == AppEventType.APPROVAL_REQUIRED and approval_id:
                return f"{path}?approval={quote(approval_id, safe='')}"
            return path
    return mobile_root
