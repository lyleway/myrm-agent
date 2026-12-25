"""The voice socket of a paired phone: opened with a ticket, traded for over the sealed channel, and nothing else opens it.

A WebSocket address cannot carry the sealed pair header, and an address is what a tunnel reads. So the page trades its
control token for a ticket (``POST /pairing-token/ws-ticket``, sealed) that lives a minute and opens the voice socket only.
The app carries the middleware chain the server runs, and the caller is a loopback peer, as a tunnel daemon is.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, WebSocket
from starlette.testclient import TestClient, WebSocketDenialResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.remote_access.router import router as remote_access_router
from app.core.infra.ws_origin_guard import verify_ws_origin
from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    MOBILE_WS_PURPOSE,
    MOBILE_WS_TICKET_TTL_SECONDS,
    create_pairing_token,
    rotate_pairing_key,
)
from app.services.chat.chat_service import ChatService
from tests.support.sealed_phone import TUNNEL_HOST, TUNNEL_ORIGIN, VOICE_SOCKET, SealedPhone

_ISSUE = "/api/v1/remote-access/pairing-token"
_REFRESH = f"{_ISSUE}/refresh"
_TICKET = f"{_ISSUE}/ws-ticket"
_CHAT = "chat-existing"


@pytest.fixture(autouse=True)
def _voice_socket(server_app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """A voice socket that tells who the handshake admitted; the chat lookup is the only part of the server that needs a database.

    It opens the way the real endpoint does: the origin guard first, then accept.
    """

    @server_app.websocket(VOICE_SOCKET)
    async def stt(ws: WebSocket) -> None:
        if not await verify_ws_origin(ws):
            return
        await ws.accept()
        await ws.send_json({"user": ws.state.user_id, "chat": getattr(ws.state, "pair_bound_chat_id", None)})
        await ws.close()

    monkeypatch.setattr(
        ChatService, "get_chat_metadata", AsyncMock(side_effect=lambda chat_id, **_kwargs: object() if chat_id == _CHAT else None)
    )


def _open_socket(client: TestClient, query: str = "", headers: dict[str, str] | None = None) -> dict[str, str | None]:
    with client.websocket_connect(f"{VOICE_SOCKET}{query}", headers={**TUNNEL_HOST, **(headers or {})}) as socket:
        answer = socket.receive_json()
    assert isinstance(answer, dict)
    return answer


def _ticket_from(phone: SealedPhone, control: str) -> str:
    status, body = phone.call("POST", _TICKET, control)
    assert status == 200
    assert isinstance(body, dict)
    ticket = body["data"]["ticket"]
    assert isinstance(ticket, str)
    return ticket


def test_a_paired_phone_trades_its_control_token_for_a_ticket_that_opens_the_voice_socket(server_client: TestClient) -> None:
    control = create_pairing_token(chat_id=_CHAT, purpose=MOBILE_HUB_CONTROL_PURPOSE)
    ticket = _ticket_from(SealedPhone(server_client), control)

    assert _open_socket(server_client, f"?ticket={ticket}") == {"user": "local-user", "chat": _CHAT}


def test_a_ticket_opens_the_voice_socket_for_a_page_served_from_the_tunnel(server_client: TestClient) -> None:
    """A browser puts the page's origin on every handshake, and a phone's page is served from its tunnel's own address."""
    ticket = _ticket_from(SealedPhone(server_client), create_pairing_token(chat_id=_CHAT, purpose=MOBILE_HUB_CONTROL_PURPOSE))

    assert _open_socket(server_client, f"?ticket={ticket}", {"Origin": TUNNEL_ORIGIN}) == {"user": "local-user", "chat": _CHAT}


def test_a_ticket_opens_the_socket_again_while_its_minute_lasts(server_client: TestClient) -> None:
    """A reconnect inside the minute needs no second trade; the ticket is a lease, not a one-shot."""
    ticket = _ticket_from(SealedPhone(server_client), create_pairing_token(chat_id=_CHAT, purpose=MOBILE_HUB_CONTROL_PURPOSE))

    assert _open_socket(server_client, f"?ticket={ticket}")["chat"] == _CHAT
    assert _open_socket(server_client, f"?ticket={ticket}")["chat"] == _CHAT


def _expect_denied(client: TestClient, query: str = "", headers: dict[str, str] | None = None) -> None:
    with pytest.raises(WebSocketDenialResponse) as denied:
        _open_socket(client, query, headers)
    assert denied.value.status_code == 403


_TOKENS: dict[str, Callable[[], str]] = {
    "control": lambda: create_pairing_token(chat_id=_CHAT, purpose=MOBILE_HUB_CONTROL_PURPOSE),
    "takeover": lambda: create_pairing_token(chat_id=_CHAT, purpose=BROWSER_TAKEOVER_PURPOSE),
    "list": lambda: create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE),
    "ticket": lambda: create_pairing_token(chat_id=_CHAT, purpose=MOBILE_WS_PURPOSE),
}

# Everything but a genuine ticket in the ticket slot: other tokens in it, tokens and tickets in the wrong slot or
# header, a forged ticket, nothing.
_ADDRESSES = [
    pytest.param("ticket={control}", {}, id="control-token-in-the-ticket-slot"),
    pytest.param("ticket={takeover}", {}, id="takeover-token-in-the-ticket-slot"),
    pytest.param("ticket={list}", {}, id="hub-list-token-in-the-ticket-slot"),
    pytest.param("pair={control}", {}, id="control-token-in-the-pair-slot"),
    pytest.param("pair={ticket}", {}, id="ticket-in-the-pair-slot"),
    pytest.param("token={ticket}", {}, id="ticket-in-the-cloud-token-slot"),
    pytest.param("", {"X-Pair-Token": "{control}"}, id="control-token-in-the-plain-header"),
    pytest.param("", {"X-Pair-Token": "{ticket}"}, id="ticket-in-the-plain-header"),
    pytest.param("ticket={ticket}x", {}, id="forged-ticket"),
    pytest.param("", {}, id="nothing"),
    pytest.param("", {"Origin": TUNNEL_ORIGIN}, id="a-page-of-the-tunnel-with-nothing"),
    pytest.param("", {"Origin": "https://evil.example"}, id="a-foreign-page-with-nothing"),
]


@pytest.mark.parametrize(("query", "headers"), _ADDRESSES)
def test_nothing_but_a_ticket_in_the_ticket_slot_opens_the_voice_socket(
    server_client: TestClient, query: str, headers: dict[str, str]
) -> None:
    held = {name: make() for name, make in _TOKENS.items()}

    _expect_denied(
        server_client,
        f"?{query.format(**held)}" if query else "",
        {name: value.format(**held) for name, value in headers.items()},
    )


def test_an_expired_ticket_opens_nothing(server_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    ticket = _ticket_from(SealedPhone(server_client), create_pairing_token(chat_id=_CHAT, purpose=MOBILE_HUB_CONTROL_PURPOSE))
    assert _open_socket(server_client, f"?ticket={ticket}")["chat"] == _CHAT

    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + MOBILE_WS_TICKET_TTL_SECONDS + 1)

    _expect_denied(server_client, f"?ticket={ticket}")


def test_rotating_the_pairing_key_revokes_outstanding_tickets(server_client: TestClient) -> None:
    ticket = _ticket_from(SealedPhone(server_client), create_pairing_token(chat_id=_CHAT, purpose=MOBILE_HUB_CONTROL_PURPOSE))

    rotate_pairing_key()

    _expect_denied(server_client, f"?ticket={ticket}")


@pytest.mark.usefixtures("remote_webui")
def test_the_route_refuses_a_caller_without_a_sealed_control_token_on_its_own() -> None:
    """The gate is not the only line: with no layer in front, no token and a token in a plain header both get a 403."""
    app = FastAPI()
    app.include_router(remote_access_router, prefix="/api/v1/remote-access")
    client = TestClient(app)

    assert client.post(_TICKET).status_code == 403
    assert client.post(_TICKET, headers={"X-Pair-Token": _TOKENS["control"]()}).status_code == 403


class _Tap:
    """Records every byte a request line, its headers and bodies, and a response put on the wire: what a tunnel can read."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app
        self.wire = bytearray()

    def _record(self, message: Message) -> None:
        self.wire += message.get("body", b"")
        for name, value in message.get("headers", ()):
            self.wire += name + b": " + value + b"\n"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            self.wire += scope.get("raw_path", scope["path"].encode()) + b"?" + scope["query_string"] + b"\n"
            self._record({"headers": scope["headers"]})

        async def tapped_receive() -> Message:
            message = await receive()
            self._record(message)
            return message

        async def tapped_send(message: Message) -> None:
            self._record(message)
            await send(message)

        await self._app(scope, tapped_receive, tapped_send)


def test_the_ticket_is_the_only_token_a_tunnel_can_read(server_app: FastAPI) -> None:
    """Hub, takeover, refresh and the ticket trade, then the socket: only the ticket, only in the socket's address, appears in the open."""
    tap = _Tap(server_app)
    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    with TestClient(tap, client=("127.0.0.1", 50000)) as client:
        phone = SealedPhone(client)
        status, opened = phone.call("POST", _ISSUE, hub, {"chat_id": _CHAT, "purpose": MOBILE_HUB_CONTROL_PURPOSE})
        assert status == 200 and isinstance(opened, dict)
        control = opened["data"]["token"]
        status, takeover = phone.call("POST", _ISSUE, control, {"chat_id": _CHAT, "purpose": BROWSER_TAKEOVER_PURPOSE})
        assert status == 200 and isinstance(takeover, dict)
        status, refreshed = phone.call("POST", _REFRESH, control)
        assert status == 200 and isinstance(refreshed, dict)
        ticket = _ticket_from(phone, control)
        assert _open_socket(client, f"?ticket={ticket}")["chat"] == _CHAT

    wire = bytes(tap.wire)
    sealed = [hub, control, takeover["data"]["token"], refreshed["data"]["token"]]
    assert [token for token in sealed if token.encode() in wire] == []
    assert wire.count(ticket.encode()) == 1
    # What the phone said inside the session stays inside it too.
    assert b'"chat_id"' not in wire
    assert b"browser_takeover" not in wire
