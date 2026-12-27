"""What the holder of a pairing token can get from the issue, the refresh and the voice ticket endpoint.

A pair token is a bearer credential that acts as the owner on the paths its purpose allows. The control token of a chat
reaches the issue endpoint (the status page asks it for the takeover link of its own chat) and the voice ticket endpoint,
so what those endpoints answer has to stay within the caller's own reach: a leaked control token must not turn into a hub
list token (every chat, new sessions) or into a token of another chat.

A token counts only when it travels sealed inside an E2EE session: through a tunnel, or in a request the relay connector
forwards (the only way a phone behind a relay can call these endpoints: the relay lets only ``X-E2EE-`` headers through).
The app carries the middleware chain the server runs, and the caller is a loopback peer, as a tunnel daemon and the relay
connector both are.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol
from unittest.mock import AsyncMock

import pytest
from starlette.testclient import TestClient

from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    MOBILE_WS_PURPOSE,
    create_pairing_token,
    parse_pairing_token,
)
from app.services.chat.chat_service import ChatService
from tests.support.sealed_phone import TUNNEL_HOST, SealedPhone

_ISSUE = "/api/v1/remote-access/pairing-token"
_REFRESH = f"{_ISSUE}/refresh"
_TICKET = f"{_ISSUE}/ws-ticket"
_SESSIONS = "/api/v1/remote-access/mobile/sessions"
_OWN = "chat-own"
_OTHER = "chat-other"
_EXISTING = "chat-existing"

# The purpose and the chat of the token an answer carries; None when the answer carries no token.
Minted = tuple[str, str | None]


class _Post(Protocol):
    def __call__(self, path: str, token: str | None, payload: dict[str, str] | None) -> tuple[int, object]: ...


@pytest.fixture(autouse=True)
def _chats(monkeypatch: pytest.MonkeyPatch) -> None:
    """One chat exists; the chat lookup is the only part of the server that needs a database."""
    monkeypatch.setattr(
        ChatService,
        "get_chat_metadata",
        AsyncMock(side_effect=lambda chat_id, **_kwargs: object() if chat_id == _EXISTING else None),
    )


@pytest.fixture(params=["tunnel", "relay"])
def post(request: pytest.FixtureRequest, server_client: TestClient) -> _Post:
    """POST as a phone does: the token sealed inside an E2EE session, through a tunnel or forwarded by the relay connector."""
    phone = SealedPhone(server_client, request.param)

    def sealed(path: str, token: str | None, payload: dict[str, str] | None) -> tuple[int, object]:
        return phone.call("POST", path, token, payload)

    return sealed


def _minted(body: object) -> Minted | None:
    data = body.get("data") if isinstance(body, dict) else None
    token = (data.get("token") or data.get("ticket")) if isinstance(data, dict) else None
    parsed = parse_pairing_token(token) if isinstance(token, str) else None
    return None if parsed is None else (parsed["purpose"], parsed.get("chat_id"))


_TOKENS: dict[str, Callable[[], str | None]] = {
    "control": lambda: create_pairing_token(chat_id=_OWN, purpose=MOBILE_HUB_CONTROL_PURPOSE),
    "list": lambda: create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE),
    "takeover": lambda: create_pairing_token(chat_id=_OWN, purpose=BROWSER_TAKEOVER_PURPOSE),
    "ticket": lambda: create_pairing_token(chat_id=_OWN, purpose=MOBILE_WS_PURPOSE),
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
    # The voice ticket is the control token's to trade, for the chat it is bound to and for nothing else.
    pytest.param(
        "control", _TICKET, None, 200, (MOBILE_WS_PURPOSE, _OWN), id="control-trades-for-a-voice-ticket-of-its-own-chat"
    ),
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
    pytest.param("list", _TICKET, None, 401, None, id="list-cannot-get-a-voice-ticket"),
    # A takeover token renews itself and nothing else.
    pytest.param("takeover", _ISSUE, {"purpose": MOBILE_HUB_LIST_PURPOSE}, 401, None, id="takeover-cannot-issue"),
    pytest.param("takeover", _REFRESH, None, 200, (BROWSER_TAKEOVER_PURPOSE, _OWN), id="takeover-renews-itself"),
    pytest.param("takeover", _TICKET, None, 401, None, id="takeover-cannot-get-a-voice-ticket"),
    # A voice ticket opens a socket and nothing else: it neither issues, nor renews, nor breeds.
    pytest.param("ticket", _ISSUE, {"purpose": MOBILE_HUB_LIST_PURPOSE}, 401, None, id="ticket-cannot-issue"),
    pytest.param("ticket", _REFRESH, None, 401, None, id="ticket-cannot-renew"),
    pytest.param("ticket", _TICKET, None, 401, None, id="ticket-cannot-get-another-ticket"),
    # Without a valid token the gate refuses all three endpoints.
    pytest.param("none", _ISSUE, {"purpose": MOBILE_HUB_LIST_PURPOSE}, 401, None, id="no-token-cannot-issue"),
    pytest.param("none", _REFRESH, None, 401, None, id="no-token-cannot-renew"),
    pytest.param("none", _TICKET, None, 401, None, id="no-token-cannot-get-a-voice-ticket"),
    pytest.param("forged", _ISSUE, {"purpose": MOBILE_HUB_LIST_PURPOSE}, 401, None, id="forged-token-cannot-issue"),
    pytest.param("forged", _TICKET, None, 401, None, id="forged-token-cannot-get-a-voice-ticket"),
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


@pytest.mark.parametrize("carrier", ["header", "query"])
@pytest.mark.parametrize(("method", "path"), [("POST", _REFRESH), ("GET", _SESSIONS)])
def test_a_token_in_the_open_is_no_token(server_client: TestClient, carrier: str, method: str, path: str) -> None:
    """Through a tunnel the server reads a pair token only from inside the E2EE session: not from a header, not from the address.

    The hub's list token is valid on both paths, so any carrier the server read would turn the 401 into a 200.
    """
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    url = f"{path}?pair={token}" if carrier == "query" else path
    headers = {**TUNNEL_HOST, **({"X-Pair-Token": token} if carrier == "header" else {})}

    assert server_client.request(method, url, headers=headers).status_code == 401
