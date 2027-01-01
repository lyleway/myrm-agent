"""Health endpoint exposes the service identity only to loopback callers."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import Request

from app.api.health import router as health_router
from app.services.system_service import identity


def _request(client_host: str) -> Request:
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
            "headers": [],
            "client": (client_host, 40000),
            "server": ("127.0.0.1", 25808),
        }
    )


def test_loopback_check_distinguishes_local_from_remote() -> None:
    assert health_router._is_loopback_client(_request("127.0.0.1")) is True
    assert health_router._is_loopback_client(_request("::1")) is True
    assert health_router._is_loopback_client(_request("192.168.1.20")) is False
    missing = _request("127.0.0.1")
    missing.scope["client"] = None
    assert health_router._is_loopback_client(missing) is False


def test_health_payload_includes_service_identity_only_for_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    identity_payload = {"instance_id": "abc", "pid": 123, "boot": 1.0, "started": 2.0}
    monkeypatch.setattr(identity, "current_service_identity_summary", lambda: identity_payload)

    local = asyncio.run(health_router.health_check(_request("127.0.0.1")))
    remote = asyncio.run(health_router.health_check(_request("192.168.1.20")))

    assert local["service_identity"] == identity_payload
    assert "service_identity" not in remote
