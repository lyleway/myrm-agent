"""Tests for configurable model-discovery timeout, [3, 60] clamping, and unified wall-clock budget (R8)."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import patch

import httpx

from app.api.integrations.llms.discovery import (
    _MAX_DISCOVERY_TIMEOUT_S,
    _MIN_DISCOVERY_TIMEOUT_S,
    _MODELS_DISCOVERY_TIMEOUT_S,
    _resolve_discovery_timeout_s,
)
from tests.api.integrations.discover_models_support import discovery_test_client, json_response, mock_httpx_client


def test_resolve_discovery_timeout_defaults_and_clamps() -> None:
    assert _resolve_discovery_timeout_s(None) == _MODELS_DISCOVERY_TIMEOUT_S == 8.0
    assert _resolve_discovery_timeout_s(float("nan")) == 8.0
    assert _resolve_discovery_timeout_s(0.5) == _MIN_DISCOVERY_TIMEOUT_S == 3.0
    assert _resolve_discovery_timeout_s(-10.0) == 3.0
    assert _resolve_discovery_timeout_s(600.0) == _MAX_DISCOVERY_TIMEOUT_S == 60.0
    assert _resolve_discovery_timeout_s(45.0) == 45.0


def test_discover_models_clamps_out_of_range_timeouts_and_forwards_budget() -> None:
    captured_client_timeouts: list[object] = []

    def _capture_httpx_client(*args: object, **kwargs: object) -> object:
        captured_client_timeouts.append(kwargs.get("timeout"))
        return mock_httpx_client(*args, **kwargs)

    async def _ok_secure_request(_client: object, _method: str, url: str, **_kwargs: object) -> httpx.Response:
        return json_response({"data": [{"id": "gpt-4o"}]}, url=url)

    with (
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
        patch("app.api.integrations.llms.discovery.create_httpx_client", side_effect=_capture_httpx_client),
        patch("app.api.integrations.llms.discovery.secure_request", side_effect=_ok_secure_request),
        patch("app.api.integrations.llms.llamacpp_probe.secure_request", side_effect=_ok_secure_request),
        discovery_test_client() as client,
    ):
        for requested, expected in ((None, 8.0), (0.5, 3.0), (600.0, 60.0), (25.0, 25.0)):
            body: dict[str, object] = {"api_url": "https://api.example.test/v1", "api_key": "sk-test"}
            if requested is not None:
                body["timeout_seconds"] = requested
            resp = client.post("/api/v1/integrations/llm/discover-models", json=body)
            assert resp.status_code == 200
            assert resp.json()["data"]["success"] is True
            assert captured_client_timeouts[-1] == expected


def test_discover_models_enforces_single_wall_clock_budget_across_multiple_candidates() -> None:
    call_count = 0

    async def _slow_candidate(_client: object, _method: str, url: str, **_kwargs: object) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        await asyncio.sleep(0.15)
        return json_response({"error": "not here"}, url=url, status_code=404)

    with (
        patch("app.api.integrations.llms.discovery._resolve_discovery_timeout_s", return_value=0.25),
        patch("app.api.integrations.llms.discovery.create_httpx_client", side_effect=mock_httpx_client),
        patch("app.api.integrations.llms.discovery.secure_request", side_effect=_slow_candidate),
        discovery_test_client() as client,
    ):
        started = time.monotonic()
        resp = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={
                "api_url": "https://slow-gw.example.test/a/b/c",
                "api_key": "sk-test",
                "timeout_seconds": 3.0,
            },
        )
        elapsed = time.monotonic() - started

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["success"] is False
    assert "timed out" in (data["error"] or "").lower()
    # Multiple candidates (4+) would take >= 0.6s serially without wall-clock budget; capped around 0.25s.
    assert elapsed < 0.55
    assert call_count <= 2
