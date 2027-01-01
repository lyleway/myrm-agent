"""Health endpoint exposes the service identity only to loopback callers."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import Request

from app.api.health import router as health_router
from app.services.system_service import identity


def _request(
    client_host: str,
    *,
    headers: list[tuple[bytes, bytes]] | None = None,
    host: str = "127.0.0.1:25808",
) -> Request:
    encoded_headers = [(b"host", host.encode("latin-1"))]
    encoded_headers.extend(headers or [])
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/v1/health",
            "raw_path": b"/api/v1/health",
            "query_string": b"",
            "headers": encoded_headers,
            "client": (client_host, 40000),
            "server": ("127.0.0.1", 25808),
        }
    )


@pytest.fixture(autouse=True)
def _no_public_ingress(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _empty() -> str:
        return ""

    monkeypatch.setattr("app.core.infra.ingress.get_public_ingress_base_url", _empty)


def test_loopback_check_distinguishes_local_from_remote() -> None:
    assert health_router._is_loopback_client(_request("127.0.0.1")) is True
    assert health_router._is_loopback_client(_request("::1")) is True
    assert health_router._is_loopback_client(_request("192.168.1.20")) is False
    missing = _request("127.0.0.1")
    missing.scope["client"] = None
    assert health_router._is_loopback_client(missing) is False


@pytest.mark.parametrize(
    ("request_obj", "expected"),
    [
        (_request("127.0.0.1"), True),
        (_request("::1"), True),
        (_request("192.168.1.20"), False),
        (
            _request(
                "127.0.0.1",
                headers=[(b"cf-connecting-ip", b"203.0.113.9"), (b"cf-ray", b"abc")],
            ),
            False,
        ),
        (
            _request(
                "127.0.0.1",
                headers=[(b"x-myrm-ingress", b"relay")],
            ),
            False,
        ),
        (
            _request(
                "127.0.0.1",
                host="public.example.com",
            ),
            False,
        ),
        (
            _request(
                "127.0.0.1",
                host="host.tail.ts.net",
            ),
            False,
        ),
        (_request("127.0.0.1", headers=[(b"x-forwarded-for", b"203.0.113.9")]), False),
    ],
)
def test_only_strict_direct_loopback_is_admitted(request_obj: Request, expected: bool) -> None:
    assert asyncio.run(health_router._is_direct_loopback_request(request_obj)) is expected


def test_health_payload_includes_service_identity_only_for_direct_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity_payload = {"instance_id": "abc", "pid": 123, "boot": 1.0, "started": 2.0}
    monkeypatch.setattr(identity, "current_service_identity_summary", lambda: identity_payload)

    local = asyncio.run(health_router.health_check(_request("127.0.0.1")))
    proxied = asyncio.run(
        health_router.health_check(
            _request(
                "127.0.0.1",
                headers=[(b"cf-connecting-ip", b"203.0.113.9"), (b"cf-ray", b"abc")],
            )
        )
    )
    remote = asyncio.run(health_router.health_check(_request("192.168.1.20")))

    assert local["service_identity"] == identity_payload
    assert "service_identity" not in proxied
    assert "service_identity" not in remote
