"""Admission path trust zone resolution tests."""

from __future__ import annotations

import pytest
from starlette.datastructures import Headers

from app.core.security.auth.identity import resolve_identity_from_http_scope
from app.remote_access.trust_zone import (
    AdmissionPath,
    TrustZone,
    admission_path_to_trust_zone,
    resolve_admission_path,
)
from app.services.webui.protection_store import set_password_protection_enabled

pytestmark = pytest.mark.usefixtures("protected_webui")


def test_resolve_admission_path_loopback_direct() -> None:
    path = resolve_admission_path(
        path="/api/v1/agents",
        client_ip="127.0.0.1",
        host_header="127.0.0.1:8080",
        headers={},
    )
    assert path == AdmissionPath.LOOPBACK_DIRECT
    assert admission_path_to_trust_zone(path) == TrustZone.LOCAL_TRUSTED


def test_resolve_admission_path_lan_direct() -> None:
    path = resolve_admission_path(
        path="/api/v1/agents",
        client_ip="192.168.1.20",
        host_header="192.168.1.5:8080",
        headers={},
    )
    assert path == AdmissionPath.LAN_DIRECT


def test_resolve_admission_path_public_ingress_via_host() -> None:
    path = resolve_admission_path(
        path="/api/v1/agents",
        client_ip="127.0.0.1",
        host_header="abc.trycloudflare.com",
        headers={},
    )
    assert path == AdmissionPath.PUBLIC_INGRESS
    assert admission_path_to_trust_zone(path) == TrustZone.REMOTE_EXPOSED


def test_resolve_admission_path_public_ingress_via_tunnel_headers() -> None:
    path = resolve_admission_path(
        path="/api/v1/agents",
        client_ip="127.0.0.1",
        host_header="127.0.0.1:8080",
        headers={"Cf-Connecting-Ip": "203.0.113.10"},
    )
    assert path == AdmissionPath.PUBLIC_INGRESS


def test_resolve_admission_path_loopback_with_nextjs_dev_proxy_headers() -> None:
    path = resolve_admission_path(
        path="/api/v1/config",
        client_ip="127.0.0.1",
        host_header="127.0.0.1:8080",
        headers={"X-Forwarded-Host": "localhost:3000", "X-Forwarded-Proto": "http"},
    )
    assert path == AdmissionPath.LOOPBACK_DIRECT
    assert admission_path_to_trust_zone(path) == TrustZone.LOCAL_TRUSTED


def test_resolve_admission_path_loopback_with_nextjs_rfc7239_forwarded_header() -> None:
    path = resolve_admission_path(
        path="/api/v1/config",
        client_ip="127.0.0.1",
        host_header="127.0.0.1:8080",
        headers={
            "X-Forwarded-Host": "127.0.0.1:3000",
            "X-Forwarded-Proto": "http",
            "Forwarded": "for=127.0.0.1;host=localhost:3000;proto=http",
        },
    )
    assert path == AdmissionPath.LOOPBACK_DIRECT
    assert admission_path_to_trust_zone(path) == TrustZone.LOCAL_TRUSTED


def test_resolve_admission_path_public_ingress_with_external_forwarded_header() -> None:
    path = resolve_admission_path(
        path="/api/v1/config",
        client_ip="127.0.0.1",
        host_header="127.0.0.1:8080",
        headers={
            "X-Forwarded-Host": "localhost:3000",
            "Forwarded": "for=203.0.113.10;host=tunnel.example.com;proto=https",
        },
    )
    assert path == AdmissionPath.PUBLIC_INGRESS


def test_resolve_admission_path_nextjs_proxy_ipv4_mapped_loopback_client() -> None:
    path = resolve_admission_path(
        path="/api/v1/config",
        client_ip="::ffff:127.0.0.1",
        host_header="127.0.0.1:8080",
        headers={
            "x-forwarded-host": "127.0.0.1:3000",
            "x-forwarded-port": "3000",
            "x-forwarded-proto": "http",
            "x-forwarded-for": "::ffff:127.0.0.1",
        },
    )
    assert path == AdmissionPath.LOOPBACK_DIRECT
    assert admission_path_to_trust_zone(path) == TrustZone.LOCAL_TRUSTED


def test_resolve_admission_path_public_ingress_matches_configured_url() -> None:
    path = resolve_admission_path(
        path="/api/v1/agents",
        client_ip="127.0.0.1",
        host_header="tunnel.example.com",
        headers={},
        public_ingress_base_url="https://tunnel.example.com",
    )
    assert path == AdmissionPath.PUBLIC_INGRESS


def test_cf_tunnel_loopback_client_denied_without_session() -> None:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/agents",
        "client": ("127.0.0.1", 54321),
        "headers": [(b"host", b"abc.trycloudflare.com")],
    }
    identity = resolve_identity_from_http_scope(scope)
    assert identity.admission_path == AdmissionPath.PUBLIC_INGRESS.value
    assert identity.trust_zone == TrustZone.REMOTE_EXPOSED.value
    assert identity.local_trusted is False
    assert identity.user_id is None


def test_loopback_direct_still_trusted_without_session_when_unprotected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_password_protection_enabled(False)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/agents",
        "client": ("127.0.0.1", 54321),
        "headers": [(b"host", b"127.0.0.1:8080")],
    }
    identity = resolve_identity_from_http_scope(scope)
    assert identity.admission_path == AdmissionPath.LOOPBACK_DIRECT.value
    assert identity.user_id == "local-user"


def test_manage_channel_named_webhook_is_loopback_not_channel_admission() -> None:
    """Channel id 'webhook' in manage API must not trigger CHANNEL webhook admission."""
    path = resolve_admission_path(
        path="/api/v1/channels/manage/webhook/topics",
        client_ip="127.0.0.1",
        host_header="127.0.0.1:8080",
        headers={"X-Forwarded-Host": "localhost:3000", "X-Forwarded-Proto": "http"},
    )
    assert path == AdmissionPath.LOOPBACK_DIRECT


def test_shared_context_binding_target_webhook_is_loopback() -> None:
    path = resolve_admission_path(
        path="/api/v1/memory/shared-contexts/bindings/targets/channel/webhook",
        client_ip="127.0.0.1",
        host_header="127.0.0.1:8080",
        headers={},
    )
    assert path == AdmissionPath.LOOPBACK_DIRECT


def test_platform_telegram_webhook_is_channel_admission() -> None:
    path = resolve_admission_path(
        path="/api/channels/telegram/webhook",
        client_ip="127.0.0.1",
        host_header="127.0.0.1:8080",
        headers={},
    )
    assert path == AdmissionPath.CHANNEL


def test_manage_webhook_topics_auth_loopback_when_unprotected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_password_protection_enabled(False)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/channels/manage/webhook/topics",
        "client": ("127.0.0.1", 54321),
        "headers": [(b"host", b"127.0.0.1:8080")],
    }
    identity = resolve_identity_from_http_scope(scope)
    assert identity.admission_path == AdmissionPath.LOOPBACK_DIRECT.value
    assert identity.user_id == "local-user"


_RELAY_MARKER = {"x-myrm-ingress": "relay"}


@pytest.mark.parametrize(
    ("host", "forwarded"),
    [
        ("192.168.1.5:8787", {"x-forwarded-for": "203.0.113.9", "x-forwarded-host": "192.168.1.5:8787"}),
        ("10.0.0.2", {"x-forwarded-for": "127.0.0.1", "x-forwarded-host": "localhost"}),
        ("localhost:8787", {"x-forwarded-for": "127.0.0.1", "x-forwarded-host": "127.0.0.1"}),
        ("box.tail1234.ts.net", {"x-forwarded-for": "198.51.100.4"}),
        ("relay.example.com", {"x-forwarded-for": "198.51.100.4"}),
        ("127.0.0.1:25808", {}),
    ],
)
def test_a_request_the_relay_connector_forwarded_is_remote_exposed_whatever_host_and_forwarding_headers_say(
    host: str, forwarded: dict[str, str]
) -> None:
    path = resolve_admission_path(
        path="/mobile",
        client_ip="127.0.0.1",
        host_header=host,
        headers={**forwarded, **_RELAY_MARKER},
    )

    assert path == AdmissionPath.RELAY
    assert admission_path_to_trust_zone(path) == TrustZone.REMOTE_EXPOSED


def test_the_same_request_without_the_marker_is_what_a_loopback_dev_proxy_looks_like() -> None:
    path = resolve_admission_path(
        path="/mobile",
        client_ip="127.0.0.1",
        host_header="10.0.0.2",
        headers={"x-forwarded-for": "127.0.0.1", "x-forwarded-host": "localhost"},
    )

    assert admission_path_to_trust_zone(path) == TrustZone.LOCAL_TRUSTED


@pytest.mark.parametrize("headers", [{"X-Myrm-Ingress": "relay"}, {"x-myrm-ingress": " Relay "}])
def test_the_marker_is_read_without_regard_to_case_or_padding(headers: dict[str, str]) -> None:
    path = resolve_admission_path(path="/mobile", client_ip="127.0.0.1", host_header="10.0.0.2", headers=headers)

    assert path == AdmissionPath.RELAY


@pytest.mark.parametrize("value", ["local", "", "relay2", "true"])
def test_any_other_marker_value_classifies_nothing(value: str) -> None:
    path = resolve_admission_path(
        path="/mobile", client_ip="127.0.0.1", host_header="127.0.0.1:25808", headers={"x-myrm-ingress": value}
    )

    assert path == AdmissionPath.LOOPBACK_DIRECT


def test_the_marker_counts_only_from_the_loopback_hop_that_this_machines_connector_uses() -> None:
    path = resolve_admission_path(
        path="/mobile", client_ip="192.168.1.50", host_header="192.168.1.10:25808", headers=_RELAY_MARKER
    )

    assert path == AdmissionPath.LAN_DIRECT


def test_a_managed_sandbox_and_platform_webhooks_keep_their_own_classification() -> None:
    assert (
        resolve_admission_path(path="/mobile", client_ip="127.0.0.1", host_header="x", headers=_RELAY_MARKER, is_sandbox=True)
        == AdmissionPath.SANDBOX_CP
    )
    assert (
        resolve_admission_path(
            path="/api/channels/telegram/webhook", client_ip="127.0.0.1", host_header="x", headers=_RELAY_MARKER
        )
        == AdmissionPath.CHANNEL
    )


def test_a_relayed_request_is_not_signed_in_as_the_local_user() -> None:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/agents",
        "client": ("127.0.0.1", 54321),
        "headers": [
            (b"host", b"192.168.1.5:8787"),
            (b"x-forwarded-for", b"127.0.0.1"),
            (b"x-forwarded-host", b"localhost"),
            (b"x-myrm-ingress", b"relay"),
        ],
    }
    identity = resolve_identity_from_http_scope(scope)

    assert identity.admission_path == AdmissionPath.RELAY.value
    assert identity.trust_zone == TrustZone.REMOTE_EXPOSED.value
    assert identity.user_id is None


@pytest.mark.parametrize(
    ("client_ip", "forwarded_for", "expected"),
    [
        ("192.168.1.20", "203.0.113.7, 192.168.1.20", AdmissionPath.REMOTE_BIND),
        ("192.168.1.20", "192.168.1.77, 192.168.1.20", AdmissionPath.REMOTE_BIND),
        ("::ffff:192.168.1.20", "203.0.113.7, 192.168.1.20", AdmissionPath.REMOTE_BIND),
        ("100.101.102.103", "203.0.113.7, 100.101.102.103", AdmissionPath.REMOTE_BIND),
        ("10.203.80.168", "127.0.0.1, 10.203.80.168", AdmissionPath.REMOTE_BIND),
        ("10.203.80.168", "10.203.80.168", AdmissionPath.LAN_DIRECT),
        ("10.203.80.168", "10.203.80.168, 127.0.0.1", AdmissionPath.LAN_DIRECT),
        ("100.101.102.103", "100.101.102.103", AdmissionPath.TAILSCALE_DIRECT),
        ("127.0.0.1", "127.0.0.1", AdmissionPath.LOOPBACK_DIRECT),
        ("127.0.0.1", "127.0.0.1, 127.0.0.1", AdmissionPath.LOOPBACK_DIRECT),
    ],
)
def test_a_source_that_is_only_the_last_hop_of_a_longer_chain_is_not_the_lan(
    client_ip: str, forwarded_for: str, expected: AdmissionPath
) -> None:
    path = resolve_admission_path(
        path="/api/v1/agents",
        client_ip=client_ip,
        host_header="127.0.0.1:8080",
        headers={"X-Forwarded-For": forwarded_for},
    )

    assert path == expected


def test_a_chain_split_over_several_header_lines_counts_as_one_chain() -> None:
    headers = Headers(raw=[(b"x-forwarded-for", b"203.0.113.7"), (b"X-Forwarded-For", b"192.168.1.20")])

    path = resolve_admission_path(path="/api/v1/agents", client_ip="192.168.1.20", host_header="127.0.0.1:8080", headers=headers)

    assert path == AdmissionPath.REMOTE_BIND
