"""Mobile remote gate tests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.routing import iter_route_contexts

from app.remote_access.mobile_gate import (
    MOBILE_SPAWN_PATH,
    MOBILE_WS_TICKET_PATH,
    is_mobile_remote_api_path,
    is_mobile_remote_control_path,
    is_mobile_remote_pairing_path,
    is_mobile_remote_ws_path,
    is_mobile_takeover_snapshot_path,
    pair_token_authorizes_path,
    pair_token_grants_access,
    require_remote_access_gate,
    requires_mobile_remote_gate,
    resolve_request_pair_token,
    ws_ticket_from_query,
)
from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    MOBILE_WS_PURPOSE,
    create_pairing_token,
)
from tests.support.public_api_app import build_public_api_app
from tests.support.sealed_phone import VOICE_SOCKET


def test_is_mobile_remote_api_path_attach() -> None:
    assert is_mobile_remote_api_path("/api/v1/agents/chat/abc/attach")
    assert is_mobile_remote_api_path("/api/v1/remote-access/mobile/takeover/chat-a/snapshot")
    assert is_mobile_takeover_snapshot_path("/api/v1/remote-access/mobile/takeover/chat-a/snapshot")


def test_is_mobile_remote_ws_path_stt() -> None:
    assert is_mobile_remote_ws_path(VOICE_SOCKET)
    assert is_mobile_remote_control_path(VOICE_SOCKET)


def test_the_gate_names_the_voice_socket_the_server_serves() -> None:
    """The address a browser opens is the route table's, API prefix included; a gate that matched the bare route would admit nothing."""
    served = sorted(
        context.path_format
        for context in iter_route_contexts(build_public_api_app().routes)
        if context.path_format and "/ws/stt/" in context.path_format
    )

    assert served == [VOICE_SOCKET]
    assert not is_mobile_remote_ws_path("/ws/stt/stream")


def test_is_mobile_remote_api_path_excludes_pairing_issue() -> None:
    assert not is_mobile_remote_api_path("/api/v1/remote-access/pairing-token")


def test_the_voice_ticket_endpoint_is_a_pairing_path() -> None:
    assert is_mobile_remote_pairing_path(MOBILE_WS_TICKET_PATH)
    assert not is_mobile_remote_api_path(MOBILE_WS_TICKET_PATH)


def test_requires_mobile_remote_gate_only_on_remote_exposed() -> None:
    assert requires_mobile_remote_gate(
        trust_zone="remote_exposed",
        path="/api/v1/agents/chat/abc/attach",
    )
    assert not requires_mobile_remote_gate(
        trust_zone="local_trusted",
        path="/api/v1/agents/chat/abc/attach",
    )


def test_pair_token_grants_access() -> None:
    assert pair_token_grants_access(create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE))
    assert not pair_token_grants_access("invalid.token")


def test_hub_list_token_only_authorizes_hub_paths() -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    sessions_path = "/api/v1/remote-access/mobile/sessions"
    assert pair_token_authorizes_path(token, sessions_path)
    assert pair_token_authorizes_path(token, "/api/v1/remote-access/pairing-token")
    assert pair_token_authorizes_path(token, "/api/v1/remote-access/pairing-token/refresh")
    assert pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/spawn-options")
    assert pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/spawn")
    assert not pair_token_authorizes_path(token, "/api/v1/agents/chat/chat-a/attach")
    assert not pair_token_authorizes_path(token, "/api/v1/agents/agent-stream")
    assert not pair_token_authorizes_path(token, VOICE_SOCKET)
    assert not pair_token_authorizes_path(token, MOBILE_WS_TICKET_PATH)


def test_hub_list_token_authorizes_spawn_paths() -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    assert pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/spawn-options")
    assert pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/spawn")


def test_scoped_control_token_rejects_spawn_paths() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    assert not pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/spawn-options")
    assert not pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/spawn")


def test_browser_takeover_token_rejects_spawn_paths() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=BROWSER_TAKEOVER_PURPOSE)
    assert not pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/spawn-options")
    assert not pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/spawn")


def test_scoped_control_token_authorizes_refresh_path() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    assert pair_token_authorizes_path(token, "/api/v1/remote-access/pairing-token/refresh")


def test_scoped_control_token_authorizes_the_voice_ticket_endpoint() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    assert pair_token_authorizes_path(token, MOBILE_WS_TICKET_PATH)


def test_scoped_control_token_authorizes_matching_paths() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    assert pair_token_authorizes_path(token, "/api/v1/agents/chat/chat-a/attach")
    assert pair_token_authorizes_path(token, "/api/v1/agents/agent-stream")
    assert pair_token_authorizes_path(token, "/api/v1/agents/chats/chat-a/steer")
    assert pair_token_authorizes_path(token, "/api/v1/agents/chats/chat-a/cancel")
    assert not pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/sessions")
    assert not pair_token_authorizes_path(token, "/api/v1/agents/chat/chat-b/attach")
    assert not pair_token_authorizes_path(token, "/api/v1/agents/chats/chat-b/cancel")


def test_scoped_control_token_authorizes_only_its_chats_approvals() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    assert pair_token_authorizes_path(token, "/api/v1/chats/chat-a/approvals")
    assert pair_token_authorizes_path(token, "/api/v1/chats/chat-a/approvals/appr-1/resolve")
    assert not pair_token_authorizes_path(token, "/api/v1/chats/chat-b/approvals")
    assert not pair_token_authorizes_path(token, "/api/v1/chats/chat-b/approvals/appr-1/resolve")
    assert not pair_token_authorizes_path(token, "/api/v1/approvals")
    assert not pair_token_authorizes_path(token, "/api/v1/approvals/appr-1/resolve")


def test_a_hub_or_takeover_token_reaches_no_chat_approval() -> None:
    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    takeover = create_pairing_token(chat_id="chat-a", purpose=BROWSER_TAKEOVER_PURPOSE)
    for token in (hub, takeover):
        assert not pair_token_authorizes_path(token, "/api/v1/chats/chat-a/approvals")
        assert not pair_token_authorizes_path(token, "/api/v1/chats/chat-a/approvals/appr-1/resolve")


def test_scoped_control_token_rejects_message_cancel_path() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    assert not pair_token_authorizes_path(token, "/api/v1/agents/agent/msg-1/cancel")


def test_browser_takeover_token_scope_is_minimal() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=BROWSER_TAKEOVER_PURPOSE)
    assert pair_token_authorizes_path(token, "/api/v1/agents/agent-stream")
    assert pair_token_authorizes_path(token, "/api/v1/remote-access/pairing-token/refresh")
    assert pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/takeover/chat-a/snapshot")
    assert not pair_token_authorizes_path(token, "/api/v1/remote-access/pairing-token")
    assert not pair_token_authorizes_path(token, "/api/v1/agents/chats/chat-a/steer")
    assert not pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/takeover/chat-b/snapshot")
    assert not pair_token_authorizes_path(token, VOICE_SOCKET)
    assert not pair_token_authorizes_path(token, MOBILE_WS_TICKET_PATH)
    assert not pair_token_authorizes_path(token, "/api/v1/remote-access/mobile/sessions")


def test_a_control_token_does_not_open_a_socket() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    assert not pair_token_authorizes_path(token, VOICE_SOCKET)


_EVERY_OTHER_PATH = (
    MOBILE_WS_TICKET_PATH,
    "/api/v1/remote-access/pairing-token",
    "/api/v1/remote-access/pairing-token/refresh",
    "/api/v1/remote-access/mobile/sessions",
    "/api/v1/remote-access/mobile/spawn",
    "/api/v1/remote-access/mobile/takeover/chat-a/snapshot",
    "/api/v1/remote-access/node/events",
    "/api/v1/agents/chat/chat-a/attach",
    "/api/v1/agents/chat/chat-a/turn-state",
    "/api/v1/agents/agent-stream",
    "/api/v1/agents/chats/chat-a/steer",
    "/api/v1/agents/chats/chat-a/cancel",
    "/api/v1/chats/chat-a",
)


def test_a_voice_ticket_opens_the_voice_socket_and_nothing_else() -> None:
    ticket = create_pairing_token(chat_id="chat-a", purpose=MOBILE_WS_PURPOSE)
    assert pair_token_authorizes_path(ticket, VOICE_SOCKET)
    assert [path for path in _EVERY_OTHER_PATH if pair_token_authorizes_path(ticket, path)] == []


def test_a_token_of_an_unknown_purpose_authorizes_nothing() -> None:
    token = create_pairing_token(chat_id="chat-a", purpose="unknown_purpose")
    assert [path for path in (*_EVERY_OTHER_PATH, VOICE_SOCKET) if pair_token_authorizes_path(token, path)] == []


@pytest.mark.parametrize("purpose", [MOBILE_HUB_CONTROL_PURPOSE, BROWSER_TAKEOVER_PURPOSE])
def test_a_token_that_acts_on_a_chat_authorizes_nothing_without_one(purpose: str) -> None:
    token = create_pairing_token(purpose=purpose)
    assert not pair_token_authorizes_path(token, "/api/v1/remote-access/pairing-token/refresh")
    assert not pair_token_authorizes_path(token, "/api/v1/agents/agent-stream")


def _request(path: str, *, trust_zone: str, pair: str | None = None, session_user: str | None = None) -> SimpleNamespace:
    """The parts of a request the gate reads: its path, the zone it was admitted in, what its E2EE session and the WebUI session carry."""
    state = SimpleNamespace(trust_zone=trust_zone, e2ee_pair_token=pair, session_username=session_user)
    return SimpleNamespace(url=SimpleNamespace(path=path), state=state)


def test_a_remote_request_needs_a_token_that_reaches_its_path_or_a_webui_session() -> None:
    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    control = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)

    require_remote_access_gate(_request(MOBILE_SPAWN_PATH, trust_zone="remote_exposed", pair=hub))
    require_remote_access_gate(_request(MOBILE_SPAWN_PATH, trust_zone="remote_exposed", session_user="alice"))
    for pair in (None, control):
        with pytest.raises(HTTPException) as refused:
            require_remote_access_gate(_request(MOBILE_SPAWN_PATH, trust_zone="remote_exposed", pair=pair))
        assert refused.value.status_code == 401


def test_a_local_request_may_carry_no_token_but_not_one_that_does_not_reach_its_path() -> None:
    control = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)

    require_remote_access_gate(_request(MOBILE_SPAWN_PATH, trust_zone="local_trusted"))
    require_remote_access_gate(_request(MOBILE_SPAWN_PATH, trust_zone="local_trusted", pair=control), strict_pair=False)
    with pytest.raises(HTTPException) as refused:
        require_remote_access_gate(_request(MOBILE_SPAWN_PATH, trust_zone="local_trusted", pair=control))
    assert (refused.value.status_code, refused.value.detail) == (401, "Invalid or expired pairing token")


def test_resolve_request_pair_token_reads_the_e2ee_session_only() -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

    class _State:
        e2ee_pair_token = f" {token} "

    class _Url:
        query = f"pair={token}"

    class _Sealed:
        state = _State()
        url = _Url()
        headers = {"X-Pair-Token": "ignored"}

    class _InTheOpen:
        state = object()
        url = _Url()
        headers = {"X-Pair-Token": token}

    assert resolve_request_pair_token(_Sealed()) == token
    assert resolve_request_pair_token(_InTheOpen()) is None


def test_ws_ticket_comes_from_the_ticket_param_only() -> None:
    ticket = create_pairing_token(chat_id="chat-a", purpose=MOBILE_WS_PURPOSE)

    assert ws_ticket_from_query(f"ticket={ticket}") == ticket
    assert ws_ticket_from_query(f"?token=cloud&ticket={ticket}&lang=en") == ticket
    assert ws_ticket_from_query(f"pair={ticket}") is None
    assert ws_ticket_from_query("ticket=") is None
    assert ws_ticket_from_query("") is None


@pytest.mark.parametrize("purpose", [MOBILE_HUB_CONTROL_PURPOSE, BROWSER_TAKEOVER_PURPOSE])
def test_a_token_of_another_purpose_is_no_ticket(purpose: str) -> None:
    token = create_pairing_token(chat_id="chat-a", purpose=purpose)
    assert ws_ticket_from_query(f"ticket={token}") is None


def test_a_hub_list_token_is_no_ticket() -> None:
    assert ws_ticket_from_query(f"ticket={create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)}") is None


def test_a_forged_ticket_is_no_ticket() -> None:
    ticket = create_pairing_token(chat_id="chat-a", purpose=MOBILE_WS_PURPOSE)
    assert ws_ticket_from_query(f"ticket={ticket}x") is None


def test_web_push_subscription_paths_are_open_to_the_hub_list_token_only() -> None:
    from app.remote_access.mobile_gate import WEB_PUSH_PATHS

    assert {"vapid-key", "subscribe", "unsubscribe"} == {path.rsplit("/", 1)[-1] for path in WEB_PUSH_PATHS}
    assert all(is_mobile_remote_api_path(path) for path in WEB_PUSH_PATHS)
    assert not is_mobile_remote_api_path("/api/v1/web-push/test")

    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    assert all(pair_token_authorizes_path(hub, path) for path in WEB_PUSH_PATHS)
    assert not pair_token_authorizes_path(hub, "/api/v1/web-push/test")

    control = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    assert [path for path in WEB_PUSH_PATHS if pair_token_authorizes_path(control, path)] == []
    assert not pair_token_authorizes_path(control, "/api/v1/web-push/test")
