"""A phone on the host's own network pairing into a host that asks for sign-in, through the middleware chain the server runs.

The phone has no session, so what lets it in is the pair credential it presents: the control token sealed inside its E2EE
session, or the voice ticket it trades that token for. The caller is a phone at a LAN or tailnet address asking for that
address, not a loopback peer behind a tunnel.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request, WebSocket
from starlette.testclient import TestClient, WebSocketDenialResponse

from app.core.infra.ws_origin_guard import verify_ws_origin
from app.remote_access.pairing import MOBILE_HUB_CONTROL_PURPOSE, create_pairing_token
from app.services.chat.chat_service import ChatService
from tests.support.sealed_phone import VOICE_SOCKET, SealedPhone

pytestmark = pytest.mark.usefixtures("protected_webui")

_CHAT = "chat-existing"
_ORDINARY = "/api/v1/cron/jobs"
_TICKET = "/api/v1/remote-access/pairing-token/ws-ticket"

# The address a phone connects from and the host it asks for, as a router and a tailnet hand them out.
_NETWORKS = [
    pytest.param(("192.168.1.50", "192.168.1.20:8000"), id="lan"),
    pytest.param(("100.101.102.103", "100.101.102.100:8000"), id="tailnet"),
]


def _attach(chat: str) -> str:
    return f"/api/v1/agents/chat/{chat}/attach"


def _control(chat: str = _CHAT) -> str:
    return create_pairing_token(chat_id=chat, purpose=MOBILE_HUB_CONTROL_PURPOSE)


@pytest.fixture(autouse=True)
def _routes(server_app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """Routes that tell who the identity layer admitted; the chat lookup is the only part of the server that needs a database."""

    @server_app.get("/api/v1/agents/chat/{chat_id}/attach")
    async def attach(chat_id: str, request: Request) -> dict[str, str | None]:
        state = request.state
        return {"chat": chat_id, "authSource": state.auth_source, "boundChat": getattr(state, "pair_bound_chat_id", None)}

    @server_app.get(_ORDINARY)
    async def jobs() -> dict[str, bool]:
        return {"ok": True}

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


@pytest.fixture(params=_NETWORKS)
def phone_client(server_app: FastAPI, request: pytest.FixtureRequest) -> Iterator[TestClient]:
    peer: str
    host: str
    peer, host = request.param
    with TestClient(server_app, client=(peer, 50000), base_url=f"http://{host}") as client:
        yield client


def test_a_phone_on_the_network_reaches_its_chat_with_the_token_sealed_in_its_session(phone_client: TestClient) -> None:
    phone = SealedPhone(phone_client, via="direct")

    assert phone.call("GET", _attach(_CHAT), _control()) == (
        200,
        {"chat": _CHAT, "authSource": "pair_token", "boundChat": _CHAT},
    )


def test_the_token_opens_only_what_it_was_issued_for(phone_client: TestClient) -> None:
    phone = SealedPhone(phone_client, via="direct")
    token = _control()

    assert phone.call("GET", _attach("chat-other"), token)[0] == 401
    assert phone.call("GET", _ORDINARY, token)[0] == 401


def test_a_phone_without_a_token_gets_nothing(phone_client: TestClient) -> None:
    phone = SealedPhone(phone_client, via="direct")

    assert phone.call("GET", _attach(_CHAT))[0] == 401


def test_a_token_in_a_plain_header_opens_nothing(phone_client: TestClient) -> None:
    assert phone_client.get(_attach(_CHAT), headers={"X-Pair-Token": _control()}).status_code == 401


def test_this_machine_needs_no_token(server_app: FastAPI) -> None:
    with TestClient(server_app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8000") as client:
        assert client.get(_ORDINARY).status_code == 200


def _page_origin(client: TestClient) -> dict[str, str]:
    """A browser puts the page's origin on the socket handshake; a LAN page is served by the front door on port 3000."""
    return {"Origin": f"http://{client.base_url.host}:3000"}


def test_a_voice_ticket_traded_over_the_sealed_channel_opens_the_voice_socket(phone_client: TestClient) -> None:
    status, answer = SealedPhone(phone_client, via="direct").call("POST", _TICKET, _control())
    assert status == 200
    assert isinstance(answer, dict)

    with phone_client.websocket_connect(
        f"{VOICE_SOCKET}?ticket={answer['data']['ticket']}", headers=_page_origin(phone_client)
    ) as socket:
        assert socket.receive_json() == {"user": "local-user", "chat": _CHAT}


@pytest.mark.parametrize(
    "address", ["ticket={control}", "pair={control}", ""], ids=["control-as-ticket", "control-in-pair-slot", "nothing"]
)
def test_the_voice_socket_takes_nothing_but_a_ticket(phone_client: TestClient, address: str) -> None:
    query = f"?{address.format(control=_control())}" if address else ""

    with (
        pytest.raises(WebSocketDenialResponse) as denied,
        phone_client.websocket_connect(f"{VOICE_SOCKET}{query}", headers=_page_origin(phone_client)),
    ):
        pass

    assert denied.value.status_code == 403
