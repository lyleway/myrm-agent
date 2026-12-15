"""Identity resolution with mobile pair tokens."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from pydantic import SecretStr

from app.config.settings import settings
from app.core.security.auth.identity import LOCAL_USER_ID, ResolvedIdentity, resolve_identity, resolve_identity_from_ws_scope
from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    MOBILE_WS_PURPOSE,
    create_pairing_token,
)
from app.remote_access.trust_zone import AdmissionPath, admission_path_to_trust_zone, is_local_trusted_admission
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


def _ws_identity(query: str, *, host: str = _TUNNEL_HOST, client_ip: str = "127.0.0.1") -> ResolvedIdentity:
    return resolve_identity_from_ws_scope(
        {
            "type": "websocket",
            "path": VOICE_SOCKET,
            "query_string": query.encode("latin-1"),
            "headers": [(b"host", host.encode())],
            "client": (client_ip, 54321),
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


# A phone that scanned the pairing code has no session. On a host that asks for sign-in it is let in by its pair
# credential wherever it connects from but this machine: the sealed control token, the voice ticket, or nothing.


@dataclass(frozen=True)
class _Source:
    ip: str
    host: str
    admission: AdmissionPath


_LAN = _Source("192.168.1.50", "192.168.1.20:8000", AdmissionPath.LAN_DIRECT)
_TAILNET = _Source("100.101.102.103", "100.101.102.100:8000", AdmissionPath.TAILSCALE_DIRECT)
_THIS_MACHINE = _Source("127.0.0.1", "127.0.0.1:8000", AdmissionPath.LOOPBACK_DIRECT)
_NETWORKS = [pytest.param(_LAN, id="lan"), pytest.param(_TAILNET, id="tailnet")]
_HANDSHAKE = "/api/v1/remote-access/e2ee/handshake"
_ORDINARY = "/api/v1/cron/jobs"


def _from(source: _Source, path: str, token: str | None = None, headers: dict[str, str] | None = None) -> ResolvedIdentity:
    return resolve_identity(
        path=path,
        method="POST" if path == _HANDSHAKE else "GET",
        headers=headers or {},
        client_ip=source.ip,
        admission_path=source.admission.value,
        trust_zone=admission_path_to_trust_zone(source.admission).value,
        local_trusted=is_local_trusted_admission(source.admission),
        pair_token=token,
    )


@pytest.mark.usefixtures("protected_webui")
@pytest.mark.parametrize("source", _NETWORKS)
def test_a_sealed_control_token_lets_a_phone_on_the_network_into_its_chat(source: _Source) -> None:
    identity = _from(source, _ATTACH, create_pairing_token(chat_id="chat-123", purpose=MOBILE_HUB_CONTROL_PURPOSE))

    assert (identity.user_id, identity.auth_source) == (LOCAL_USER_ID, "pair_token")
    assert identity.pair_bound_chat_id == "chat-123"


@pytest.mark.usefixtures("protected_webui")
@pytest.mark.parametrize("source", _NETWORKS)
def test_the_handshake_is_open_to_a_phone_on_the_network(source: _Source) -> None:
    identity = _from(source, _HANDSHAKE)

    assert (identity.user_id, identity.auth_source) == (LOCAL_USER_ID, "e2ee_bootstrap")


@pytest.mark.usefixtures("protected_webui")
@pytest.mark.parametrize("source", _NETWORKS)
@pytest.mark.parametrize("token", [None, "not-a-token"], ids=["no-token", "forged-token"])
def test_without_a_usable_token_a_phone_on_the_network_gets_nothing(source: _Source, token: str | None) -> None:
    assert _from(source, _ATTACH, token).user_id is None
    assert _from(source, _ORDINARY, token).user_id is None


@pytest.mark.usefixtures("protected_webui")
@pytest.mark.parametrize("source", _NETWORKS)
def test_a_token_opens_only_what_it_was_issued_for(source: _Source) -> None:
    control = create_pairing_token(chat_id="chat-123", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    other_chat = create_pairing_token(chat_id="chat-other", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    hub_list = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

    assert _from(source, _ORDINARY, control).user_id is None
    assert _from(source, _ATTACH, other_chat).user_id is None
    assert _from(source, _ATTACH, hub_list).user_id is None


@pytest.mark.usefixtures("protected_webui")
@pytest.mark.parametrize("source", _NETWORKS)
def test_a_voice_ticket_opens_the_voice_socket_of_a_phone_on_the_network(source: _Source) -> None:
    ticket = create_pairing_token(chat_id="chat-a", purpose=MOBILE_WS_PURPOSE)

    identity = _ws_identity(f"ticket={ticket}", host=source.host, client_ip=source.ip)

    assert (identity.user_id, identity.auth_source, identity.pair_bound_chat_id) == (LOCAL_USER_ID, "pair_token", "chat-a")


@pytest.mark.usefixtures("protected_webui")
@pytest.mark.parametrize("source", _NETWORKS)
@pytest.mark.parametrize(
    "query", ["ticket={control}", "pair={control}", ""], ids=["control-as-ticket", "control-in-pair-slot", "nothing"]
)
def test_the_voice_socket_of_a_phone_on_the_network_takes_nothing_but_a_ticket(source: _Source, query: str) -> None:
    control = create_pairing_token(chat_id="chat-a", purpose=MOBILE_HUB_CONTROL_PURPOSE)

    assert _ws_identity(query.format(control=control), host=source.host, client_ip=source.ip).user_id is None


@pytest.mark.usefixtures("protected_webui")
@pytest.mark.parametrize("path", [_ATTACH, _HANDSHAKE, _ORDINARY])
@pytest.mark.parametrize("with_token", [False, True], ids=["no-token", "token"])
def test_this_machine_needs_no_token_and_a_token_changes_nothing(path: str, with_token: bool) -> None:
    token = create_pairing_token(chat_id="chat-123", purpose=MOBILE_HUB_CONTROL_PURPOSE) if with_token else None

    identity = _from(_THIS_MACHINE, path, token)

    assert (identity.user_id, identity.auth_source) == (LOCAL_USER_ID, "loopback")


@pytest.mark.usefixtures("protected_webui")
@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_Source("203.0.113.7", "app.example.test", AdmissionPath.PUBLIC_INGRESS), id="public-ingress"),
        pytest.param(_Source("192.168.1.50", "192.168.1.20:8000", AdmissionPath.REMOTE_BIND), id="forwarded-lan-device"),
    ],
)
def test_a_remote_source_is_admitted_by_a_session_or_a_pair_token_and_by_nothing_else(
    monkeypatch: pytest.MonkeyPatch, source: _Source
) -> None:
    monkeypatch.setattr(settings, "sandbox_api_key", SecretStr("lan-key"))

    assert _from(source, _ORDINARY, headers={"X-Sandbox-Api-Key": "lan-key"}).user_id is None


@pytest.mark.usefixtures("protected_webui")
def test_the_api_key_still_admits_a_lan_client_the_token_does_not_apply_to(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "sandbox_api_key", SecretStr("lan-key"))

    identity = _from(_LAN, _ORDINARY, headers={"X-Sandbox-Api-Key": "lan-key"})

    assert (identity.user_id, identity.auth_source) == (LOCAL_USER_ID, "sandbox_api_key")


@pytest.mark.usefixtures("remote_webui")
@pytest.mark.parametrize("source", _NETWORKS)
@pytest.mark.parametrize("path", [_ATTACH, _HANDSHAKE, _ORDINARY])
def test_a_host_without_a_password_lets_its_network_in_without_a_token(
    monkeypatch: pytest.MonkeyPatch, source: _Source, path: str
) -> None:
    monkeypatch.setattr("app.services.webui.access_policy.local_api_requires_session", lambda: False)

    identity = _from(source, path)

    assert identity.user_id == LOCAL_USER_ID
    # The network is what admits the device; no pair credential plays a part.
    assert identity.auth_source not in ("pair_token", "e2ee_bootstrap")
