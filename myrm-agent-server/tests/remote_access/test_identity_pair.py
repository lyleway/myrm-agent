"""Identity resolution with mobile pair tokens."""

from __future__ import annotations

import pytest

from app.core.security.auth.identity import ResolvedIdentity, resolve_identity, resolve_identity_from_ws_scope
from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_WS_PURPOSE,
    create_pairing_token,
)
from tests.support.sealed_phone import VOICE_SOCKET

_ATTACH = "/api/v1/agents/chat/chat-123/attach"
_TUNNEL_HOST = "abc.trycloudflare.com"


def _remote_attach(token: str | None = None, *, extra_headers: dict[str, str] | None = None) -> ResolvedIdentity:
    return resolve_identity(
        path=_ATTACH,
        method="GET",
        headers={"Host": _TUNNEL_HOST, **(extra_headers or {})},
        client_ip="127.0.0.1",
        admission_path="public_ingress",
        trust_zone="remote_exposed",
        local_trusted=False,
        pair_token=token,
    )


def _ws_identity(query: str) -> ResolvedIdentity:
    return resolve_identity_from_ws_scope(
        {
            "type": "websocket",
            "path": VOICE_SOCKET,
            "query_string": query.encode("latin-1"),
            "headers": [(b"host", _TUNNEL_HOST.encode())],
            "client": ("127.0.0.1", 54321),
        }
    )


def test_remote_attach_accepts_valid_pair_token() -> None:
    identity = _remote_attach(create_pairing_token(chat_id="chat-123", purpose=MOBILE_HUB_CONTROL_PURPOSE))

    assert identity.user_id == "local-user"
    assert identity.auth_source == "pair_token"


def test_remote_attach_rejects_missing_pair_and_session() -> None:
    assert _remote_attach().user_id is None


def test_remote_attach_ignores_a_pair_token_in_a_plain_header() -> None:
    token = create_pairing_token(chat_id="chat-123", purpose=MOBILE_HUB_CONTROL_PURPOSE)

    assert _remote_attach(extra_headers={"X-Pair-Token": token}).user_id is None


def test_remote_stt_ws_accepts_a_voice_ticket() -> None:
    ticket = create_pairing_token(chat_id="chat-a", purpose=MOBILE_WS_PURPOSE)

    identity = _ws_identity(f"ticket={ticket}")

    assert identity.user_id == "local-user"
    assert identity.auth_source == "pair_token"
    assert identity.pair_bound_chat_id == "chat-a"


@pytest.mark.parametrize(
    "purpose",
    [MOBILE_HUB_CONTROL_PURPOSE, BROWSER_TAKEOVER_PURPOSE],
    ids=["control", "takeover"],
)
def test_remote_stt_ws_refuses_a_token_that_is_not_a_voice_ticket(purpose: str) -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=purpose)

    assert _ws_identity(f"ticket={token}").user_id is None
    assert _ws_identity(f"pair={token}").user_id is None
    assert _ws_identity(f"token={token}").user_id is None


def test_remote_stt_ws_refuses_a_voice_ticket_outside_the_ticket_slot() -> None:
    ticket = create_pairing_token(chat_id="chat-a", purpose=MOBILE_WS_PURPOSE)

    assert _ws_identity(f"pair={ticket}").user_id is None
    assert _ws_identity("ticket=").user_id is None
    assert _ws_identity("").user_id is None


def test_a_voice_ticket_opens_no_http_path() -> None:
    ticket = create_pairing_token(chat_id="chat-123", purpose=MOBILE_WS_PURPOSE)

    assert _remote_attach(ticket).user_id is None
