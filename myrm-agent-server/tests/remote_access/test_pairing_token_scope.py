"""What the holder of a pairing token can get from the issue and the refresh endpoint.

A pair token is a bearer credential that acts as the owner on the paths its purpose allows. The control token of a chat
reaches the issue endpoint (the status page asks it for the takeover link of its own chat), so what that endpoint
answers has to stay within the caller's own reach: a leaked control token must not turn into a hub list token (every
chat, new sessions) or into a token of another chat.

The rule holds on every way a token reaches the server: the plain header through a tunnel, the sealed header of an E2EE
session through a tunnel, and the sealed header in a request the relay connector forwards. The last is the only way a
phone behind a relay can call these endpoints: the relay lets only ``X-E2EE-`` headers through, so a sealed token is in
no plain header. The app carries the middleware chain the server runs, and the caller is a loopback peer, as a tunnel
daemon and the relay connector both are.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Protocol
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.api.remote_access.router import router as remote_access_router
from app.remote_access.e2ee import E2EE_PAIR_CIPHERTEXT_HEADER, b64url_decode, b64url_encode, load_or_create_daemon_keypair
from app.remote_access.mobile_gate import PAIR_TOKEN_HEADER
from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    create_pairing_token,
    parse_pairing_token,
)
from app.remote_access.relay.policy import Ingress, admit, upstream_headers
from app.remote_access.relay.protocol import OpenRequest
from app.server.middlewares import register_middlewares
from app.services.chat.chat_service import ChatService
from tests.support.e2ee_browser import E2EEBrowser

_TUNNEL = {"Host": "abc.trycloudflare.com"}
_RELAY = Ingress(host="phone.example.com", scheme="https")
_HANDSHAKE = "/api/v1/remote-access/e2ee/handshake"
_ISSUE = "/api/v1/remote-access/pairing-token"
_REFRESH = f"{_ISSUE}/refresh"
_OWN = "chat-own"
_OTHER = "chat-other"
_EXISTING = "chat-existing"

# The purpose and the chat of the token an answer carries; None when the answer carries no token.
Minted = tuple[str, str | None]


class _Post(Protocol):
    def __call__(self, path: str, token: str | None, payload: dict[str, str] | None) -> tuple[int, object]: ...


pytestmark = pytest.mark.usefixtures("remote_webui")


@pytest.fixture(autouse=True)
def _chats(monkeypatch: pytest.MonkeyPatch) -> None:
    """One chat exists; the chat lookup is the only part of the server that needs a database."""
    monkeypatch.setattr(
        ChatService, "get_chat_metadata", AsyncMock(side_effect=lambda chat_id: object() if chat_id == _EXISTING else None)
    )


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(remote_access_router, prefix="/api/v1/remote-access")
    register_middlewares(app)
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def _headers(ingress: str, path: str, phone: list[tuple[str, str]]) -> dict[str, str]:
    """The headers of a phone's POST as the server receives them: through a tunnel, or forwarded by the relay connector."""
    if ingress == "tunnel":
        return {**_TUNNEL, **dict(phone)}
    request = OpenRequest(method="POST", target=path, headers=phone, peer="203.0.113.7")
    assert admit(request) is None, "the relay does not forward this request"
    return dict(upstream_headers(request, _RELAY))


def _handshake(client: TestClient, ingress: str) -> E2EEBrowser:
    handshake, hello = E2EEBrowser.begin(load_or_create_daemon_keypair().public_key)
    response = client.post(
        _HANDSHAKE,
        headers=_headers(ingress, _HANDSHAKE, [("content-type", "application/json")]),
        json={"type": "e2ee_hello", "version": 2, "msg": b64url_encode(hello)},
    )
    assert response.status_code == 200
    return E2EEBrowser.finish(handshake, b64url_decode(response.json()["data"]["msg"]))


@pytest.fixture(params=["tunnel-plain", "tunnel-sealed", "relay-sealed"])
def post(request: pytest.FixtureRequest, client: TestClient) -> _Post:
    """POST as a phone does: the token in the plain header of a tunnel request, or sealed inside an E2EE session."""
    ingress, _, form = request.param.partition("-")
    if form == "plain":

        def plain(path: str, token: str | None, payload: dict[str, str] | None) -> tuple[int, object]:
            phone = [(PAIR_TOKEN_HEADER, token)] if token is not None else []
            response = client.post(path, headers=_headers(ingress, path, phone), json=payload)
            return response.status_code, response.json()

        return plain

    browser = _handshake(client, ingress)

    def sealed(path: str, token: str | None, payload: dict[str, str] | None) -> tuple[int, object]:
        phone = browser.headers()
        if token is not None:
            phone.append((E2EE_PAIR_CIPHERTEXT_HEADER, browser.pair_header("POST", path, token)))
        content = browser.body("POST", path, payload) if payload is not None else None
        response = client.post(path, headers=_headers(ingress, path, phone), content=content)
        return response.status_code, browser.open_json("POST", path, response.content)

    return sealed


def _minted(body: object) -> Minted | None:
    data = body.get("data") if isinstance(body, dict) else None
    token = data.get("token") if isinstance(data, dict) else None
    parsed = parse_pairing_token(token) if isinstance(token, str) else None
    return None if parsed is None else (parsed["purpose"], parsed.get("chat_id"))


_TOKENS: dict[str, Callable[[], str | None]] = {
    "control": lambda: create_pairing_token(chat_id=_OWN, purpose=MOBILE_HUB_CONTROL_PURPOSE),
    "list": lambda: create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE),
    "takeover": lambda: create_pairing_token(chat_id=_OWN, purpose=BROWSER_TAKEOVER_PURPOSE),
    "forged": lambda: f"{create_pairing_token(chat_id=_OWN, purpose=MOBILE_HUB_CONTROL_PURPOSE)}x",
    "none": lambda: None,
}

_CASES = [
    # A control token acts on one chat: the takeover link of that chat is the only token it may mint.
    pytest.param(
        "control",
        _ISSUE,
        {"purpose": BROWSER_TAKEOVER_PURPOSE, "chat_id": _OWN},
        200,
        (BROWSER_TAKEOVER_PURPOSE, _OWN),
        id="control-mints-the-takeover-of-its-own-chat",
    ),
    pytest.param(
        "control",
        _ISSUE,
        {"purpose": BROWSER_TAKEOVER_PURPOSE, "chat_id": _OTHER},
        403,
        None,
        id="control-cannot-mint-the-takeover-of-another-chat",
    ),
    pytest.param(
        "control",
        _ISSUE,
        {"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": _OWN},
        403,
        None,
        id="control-cannot-mint-a-control-token-of-its-own-chat",
    ),
    pytest.param(
        "control",
        _ISSUE,
        {"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": _OTHER},
        403,
        None,
        id="control-cannot-mint-a-control-token-of-another-chat",
    ),
    pytest.param(
        "control",
        _ISSUE,
        {"purpose": MOBILE_HUB_LIST_PURPOSE},
        403,
        None,
        id="control-cannot-mint-the-hub-list",
    ),
    pytest.param("control", _REFRESH, None, 200, (MOBILE_HUB_CONTROL_PURPOSE, _OWN), id="control-renews-itself"),
    # The hub's list token opens the chats that exist, as control tokens, and renews itself.
    pytest.param(
        "list",
        _ISSUE,
        {"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": _EXISTING},
        200,
        (MOBILE_HUB_CONTROL_PURPOSE, _EXISTING),
        id="list-opens-an-existing-chat",
    ),
    pytest.param(
        "list",
        _ISSUE,
        {"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": _OTHER},
        404,
        None,
        id="list-cannot-open-a-missing-chat",
    ),
    pytest.param("list", _REFRESH, None, 200, (MOBILE_HUB_LIST_PURPOSE, None), id="list-renews-itself"),
    # A takeover token renews itself and nothing else.
    pytest.param("takeover", _ISSUE, {"purpose": MOBILE_HUB_LIST_PURPOSE}, 401, None, id="takeover-cannot-issue"),
    pytest.param("takeover", _REFRESH, None, 200, (BROWSER_TAKEOVER_PURPOSE, _OWN), id="takeover-renews-itself"),
    # Without a valid token the gate refuses both endpoints.
    pytest.param("none", _ISSUE, {"purpose": MOBILE_HUB_LIST_PURPOSE}, 401, None, id="no-token-cannot-issue"),
    pytest.param("none", _REFRESH, None, 401, None, id="no-token-cannot-renew"),
    pytest.param("forged", _ISSUE, {"purpose": MOBILE_HUB_LIST_PURPOSE}, 401, None, id="forged-token-cannot-issue"),
]


@pytest.mark.parametrize(("holder", "path", "payload", "status", "minted"), _CASES)
def test_a_token_gets_nothing_beyond_its_own_reach(
    post: _Post, holder: str, path: str, payload: dict[str, str] | None, status: int, minted: Minted | None
) -> None:
    answered, body = post(path, _TOKENS[holder](), payload)

    assert (answered, _minted(body)) == (status, minted)


def _token_in(body: object) -> str:
    assert isinstance(body, dict) and isinstance(body["data"], dict)
    token = body["data"]["token"]
    assert isinstance(token, str)
    return token


def test_the_phone_goes_from_the_hub_to_a_takeover_link_and_keeps_every_token_alive(post: _Post) -> None:
    """One chain with the tokens the server hands out, none made for the test: what a phone does end to end."""
    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

    answered, body = post(_ISSUE, hub, {"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": _EXISTING})
    assert (answered, _minted(body)) == (200, (MOBILE_HUB_CONTROL_PURPOSE, _EXISTING))
    control = _token_in(body)

    answered, body = post(_ISSUE, control, {"purpose": BROWSER_TAKEOVER_PURPOSE, "chat_id": _EXISTING})
    assert (answered, _minted(body)) == (200, (BROWSER_TAKEOVER_PURPOSE, _EXISTING))
    takeover = _token_in(body)

    for held, purpose in ((control, MOBILE_HUB_CONTROL_PURPOSE), (takeover, BROWSER_TAKEOVER_PURPOSE)):
        answered, body = post(_REFRESH, held, None)
        assert (answered, _minted(body)) == (200, (purpose, _EXISTING))
        renewed = _token_in(body)
        # The renewed token is as good as the one it replaces, and no better.
        answered, body = post(_REFRESH, renewed, None)
        assert (answered, _minted(body)) == (200, (purpose, _EXISTING))

    for payload in (
        {"purpose": BROWSER_TAKEOVER_PURPOSE, "chat_id": _OTHER},
        {"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": _EXISTING},
        {"purpose": MOBILE_HUB_LIST_PURPOSE},
    ):
        assert post(_ISSUE, control, payload)[0] == 403
        assert post(_ISSUE, takeover, payload)[0] == 401
