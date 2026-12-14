"""QQ Bot Official API HTTP client.

Encapsulates OAuth token management and all REST API interactions:
text/media messaging, typing indicator, health check.

[INPUT]
- .helpers::build_message_url (POS: Stateless helper functions extracted from orchestrator.py to keep the main orchestrator class focused on state machine logic.)
- .passive::PassiveTicket (POS: the msg_id and msg_seq a passive reply carries)

[OUTPUT]
- QQClient: HTTP wrapper for QQ Bot Official API
- QQSendError: a send QQ refused, carrying the platform's numeric code
- PASSIVE_SPENT_CODES, DUPLICATE_SEQ_CODE, ACTIVE_RATE_LIMIT_CODE, ACTIVE_REFUSED_CODE: platform codes the reply logic acts on

[POS]
QQ HTTP layer. Called by channel.py (health, token, typing) and reply.py (messages) via QQClient.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from app.channels.core.exceptions import (
    ChannelAuthError,
    ChannelSendError,
)
from app.channels.providers.qq.helpers import (
    build_media_upload_url,
    build_message_url,
    qq_file_type,
)
from app.channels.providers.qq.passive import PassiveTicket
from app.channels.types import MediaAttachment

logger = logging.getLogger(__name__)

_TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"
_SEND_TIMEOUT = 15.0
_TOKEN_REFRESH_BUFFER = 300

# Numeric `code` of QQ's error answers (QQ Bot docs, "发送群聊消息" / "发送单聊消息", table "错误码").
# The passive credential is gone: the message id expired (304103, 40034005) or its time or count ran out (40034128).
PASSIVE_SPENT_CODES = frozenset({304103, 40034005, 40034128})
# "消息被去重": this (msg_id, msg_seq) was accepted before.
DUPLICATE_SEQ_CODE = 40054005
# An active message above the frequency limit.
ACTIVE_RATE_LIMIT_CODE = 40034100
# An active message the chat does not allow.
ACTIVE_REFUSED_CODE = 40034105


class QQSendError(ChannelSendError):
    """A send QQ refused; ``platform_code`` is the numeric ``code`` of the answer body, 0 when it carries none."""

    def __init__(self, message: str, *, status_code: int, retriable: bool, platform_code: int = 0) -> None:
        super().__init__(message, channel="qq", status_code=status_code, retriable=retriable)
        self.platform_code = platform_code


def _platform_code(resp: httpx.Response) -> int:
    try:
        body = resp.json()
    except ValueError:
        return 0
    code = body.get("code") if isinstance(body, dict) else None
    return code if isinstance(code, int) and not isinstance(code, bool) else 0


def _rejection(resp: httpx.Response) -> QQSendError:
    """The error for an HTTP rejection; the platform's code stays on it for the reply logic."""
    generic = ChannelSendError.from_http_status("qq", resp.status_code, resp.text)
    code = _platform_code(resp)
    return QQSendError(
        str(generic),
        status_code=resp.status_code,
        # QQ's frequency limit on active messages passes with time like any other throttling.
        retriable=generic.retriable or code == ACTIVE_RATE_LIMIT_CODE,
        platform_code=code,
    )


class QQClient:
    """HTTP client for QQ Bot Official API with OAuth token management."""

    def __init__(self, app_id: str, client_secret: str, api_base: str) -> None:
        self._app_id = app_id
        self._client_secret = client_secret
        self._api_base = api_base
        self._http = httpx.AsyncClient()
        self._access_token: str = ""
        self._token_expires_at: float = 0.0
        self._token_lock = asyncio.Lock()

    async def close(self) -> None:
        await self._http.aclose()

    # ── Token Management ──────────────────────────────────────────────

    async def refresh_token(self) -> None:
        resp = await self._http.post(
            _TOKEN_URL,
            json={"appId": self._app_id, "clientSecret": self._client_secret},
            timeout=10.0,
        )
        if resp.status_code != 200:
            raise ChannelAuthError(
                f"QQ token refresh failed: HTTP {resp.status_code}",
                channel="qq",
            )
        data = resp.json()
        self._access_token = str(data.get("access_token", ""))
        expire = int(data.get("expires_in", 7200))
        self._token_expires_at = time.monotonic() + expire - _TOKEN_REFRESH_BUFFER

    async def ensure_token(self) -> None:
        if time.monotonic() >= self._token_expires_at:
            async with self._token_lock:
                if time.monotonic() >= self._token_expires_at:
                    await self.refresh_token()

    def auth_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"QQBot {self._access_token}",
            "Content-Type": "application/json",
        }

    # ── Health ────────────────────────────────────────────────────────

    async def health_check(self) -> bool:
        await self.ensure_token()
        resp = await self._http.get(
            f"{self._api_base}/users/@me",
            headers=self.auth_headers(),
            timeout=10.0,
        )
        return resp.status_code == 200

    # ── Gateway ───────────────────────────────────────────────────────

    async def get_gateway_url(self) -> str:
        """Fetch WebSocket gateway URL from QQ API."""
        resp = await self._http.get(
            f"{self._api_base}/gateway",
            headers=self.auth_headers(),
            timeout=10.0,
        )
        return str(resp.json().get("url", ""))

    # ── Messaging ─────────────────────────────────────────────────────

    async def send_text(self, target_id: str, text: str, chat_type: str, ticket: PassiveTicket | None) -> str | None:
        """Send text; without a ticket it is an active message and carries neither ``msg_id`` nor ``msg_seq``."""
        payload: dict[str, object] = {"content": text, "msg_type": 0}
        return await self._post_message(target_id, chat_type, _with_ticket(payload, ticket), failure="")

    async def upload_media(self, target_id: str, attachment: MediaAttachment, chat_type: str) -> str:
        """Upload an attachment to /files and return its ``file_info``.

        Raises ``ChannelSendError`` when QQ does not take the attachment; the platform only fetches public URLs.
        """
        media_url = attachment.url
        if not media_url:
            raise ChannelSendError("QQ only sends media from a public URL", channel="qq", retriable=False)

        upload_url = build_media_upload_url(self._api_base, target_id, chat_type)
        file_type = qq_file_type(attachment)
        upload_payload: dict[str, object] = {
            "file_type": file_type,
            "url": media_url,
            "srv_send_msg": False,
        }

        try:
            resp = await self._http.post(
                upload_url,
                headers=self.auth_headers(),
                json=upload_payload,
                timeout=30.0,
            )
        except Exception as exc:
            raise ChannelSendError(f"QQ media upload failed: {exc}", channel="qq") from exc

        if resp.status_code >= 400:
            raise _rejection(resp)

        file_info = resp.json().get("file_info")
        if not file_info:
            raise ChannelSendError("QQ media upload returned no file_info", channel="qq")
        return str(file_info)

    async def send_media(self, target_id: str, file_info: str, chat_type: str, ticket: PassiveTicket | None) -> str | None:
        """Send an uploaded attachment (msg_type=7); without a ticket it is an active message."""
        payload: dict[str, object] = {"msg_type": 7, "media": {"file_info": file_info}}
        return await self._post_message(target_id, chat_type, _with_ticket(payload, ticket), failure="QQ media send failed: ")

    async def send_typing(self, target_id: str, chat_type: str, ticket: PassiveTicket) -> None:
        """Send QQ InputNotify (msg_type=6) typing indicator."""
        url = build_message_url(self._api_base, target_id, chat_type)
        payload = _with_ticket({"msg_type": 6}, ticket)
        try:
            await self._http.post(
                url,
                headers=self.auth_headers(),
                json=payload,
                timeout=5.0,
            )
        except Exception:
            pass

    async def _post_message(self, target_id: str, chat_type: str, payload: dict[str, object], *, failure: str) -> str | None:
        """POST one message; ``failure`` prefixes the text of a transport error."""
        try:
            resp = await self._http.post(
                build_message_url(self._api_base, target_id, chat_type),
                headers=self.auth_headers(),
                json=payload,
                timeout=_SEND_TIMEOUT,
            )
        except Exception as exc:
            raise ChannelSendError(f"{failure}{exc}", channel="qq") from exc

        if resp.status_code >= 400:
            raise _rejection(resp)
        return str(resp.json().get("id", "")) or None


def _with_ticket(payload: dict[str, object], ticket: PassiveTicket | None) -> dict[str, object]:
    """Add the passive credential; a message without ``msg_id`` is an active message and carries no ``msg_seq`` either."""
    if ticket is not None:
        payload["msg_id"] = ticket.msg_id
        payload["msg_seq"] = ticket.msg_seq
    return payload
