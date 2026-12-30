"""Tests for R2 Server models.dev SWR proxy, ETag 304, atomic disk cache, corruption quarantine, and Harness hot-reload."""

from __future__ import annotations

import gzip
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.llms.catalog import model_info, reset_catalog_snapshot

from app.api.integrations import models_dev
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="integrations")

_ENDPOINT = "/api/v1/integrations/models-dev"
_REFRESH_ENDPOINT = "/api/v1/integrations/models-dev/refresh"
_CATALOG_V1 = {
    "openai": {
        "id": "openai",
        "name": "OpenAI",
        "doc": "unused-long-doc-should-be-stripped",
        "models": {
            "gpt-day0-swr-v1": {
                "id": "gpt-day0-swr-v1",
                "name": "GPT Day0 SWR V1",
                "limit": {"input": 300_000, "context": 400_000, "output": 32_000},
                "cost": {"input": 2.0, "output": 8.0},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "tool_call": True,
                "release_date": "2026-12-20",
            }
        },
    }
}
_CATALOG_V2 = {
    "openai": {
        "id": "openai",
        "name": "OpenAI",
        "models": {
            "gpt-day0-swr-v2": {
                "id": "gpt-day0-swr-v2",
                "name": "GPT Day0 SWR V2",
                "limit": {"input": 500_000, "output": 64_000},
            }
        },
    }
}

Handler = Callable[[httpx.Request], httpx.Response]


class _Upstream:
    def __init__(self, handler: Handler) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def client(self, **kwargs: object) -> httpx.AsyncClient:
        def serve(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return self._handler(request)

        return httpx.AsyncClient(transport=httpx.MockTransport(serve), **kwargs)  # type: ignore[arg-type]


@contextmanager
def _upstream(handler: Handler) -> Iterator[_Upstream]:
    upstream = _Upstream(handler)
    with patch.object(models_dev, "create_httpx_client", upstream.client):
        yield upstream


@pytest.fixture(autouse=True)
def _clean_catalog_and_cache(tmp_path: Path) -> Iterator[None]:
    reset_catalog_snapshot()
    cache = models_dev._CatalogCache(disk_store=models_dev._CatalogDiskStore(cache_dir=tmp_path))
    with patch.object(models_dev, "_catalog_cache", cache):
        yield
    reset_catalog_snapshot()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with patch("app.core.security.auth.identity.is_loopback_ip", return_value=True):
        with TestClient(app) as test_client:
            yield test_client


def test_offline_cold_start_falls_back_to_bundled_snapshot_without_502(client: TestClient) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    with _upstream(fail):
        resp = client.get(_ENDPOINT)

    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert "openai" in body["data"]


def test_etag_304_extends_ttl_without_redownloading_and_hot_reloads_harness(client: TestClient) -> None:
    def serve(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-none-match") == '"v1-etag"':
            return httpx.Response(304)
        return httpx.Response(200, json=_CATALOG_V1, headers={"ETag": '"v1-etag"'})

    with _upstream(serve) as upstream:
        first = client.get(_ENDPOINT)
        assert first.status_code == 200
        # Unused field stripped by projection, Harness catalog hot-reloaded with split input limit.
        assert "doc" not in first.json()["data"]["openai"]
        hit = model_info("openai/gpt-day0-swr-v1", "openai")
        assert hit is not None
        assert hit["max_input_tokens"] == 300_000

        # Manual refresh sends If-None-Match and receives 304 without re-downloading.
        refreshed = client.post(_REFRESH_ENDPOINT)
        assert refreshed.status_code == 200
        assert refreshed.json()["data"]["not_modified"] is True
        assert upstream.requests[1].headers.get("if-none-match") == '"v1-etag"'


def test_stale_fallback_survives_upstream_500_and_manual_refresh_updates_v2(client: TestClient) -> None:
    mode = {"state": "v1"}

    def serve(request: httpx.Request) -> httpx.Response:
        if mode["state"] == "v1":
            return httpx.Response(200, json=_CATALOG_V1, headers={"ETag": '"v1"'})
        if mode["state"] == "fail":
            return httpx.Response(503, text="upstream outage")
        return httpx.Response(200, json=_CATALOG_V2, headers={"ETag": '"v2"'})

    with _upstream(serve):
        assert client.get(_ENDPOINT).status_code == 200
        # Force expiry and simulate upstream outage -> SWR returns stale 200 instead of 502.
        mode["state"] = "fail"
        models_dev._catalog_cache._expires_at = 0.0
        stale = client.get(_ENDPOINT)
        assert stale.status_code == 200
        assert "gpt-day0-swr-v1" in stale.json()["data"]["openai"]["models"]

        # Upstream recovers -> explicit manual refresh bypasses backoff and applies v2 to Harness.
        mode["state"] = "v2"
        ref = client.post(_REFRESH_ENDPOINT)
        assert ref.status_code == 200
        assert ref.json()["data"]["not_modified"] is False
        assert (model_info("openai/gpt-day0-swr-v2", "openai") or {})["max_input_tokens"] == 500_000


def test_disk_cache_hydrates_new_process_and_quarantines_corrupt_files(tmp_path: Path, client: TestClient) -> None:
    store = models_dev._CatalogDiskStore(cache_dir=tmp_path)
    payload_bytes = json.dumps(_CATALOG_V1).encode("utf-8")
    assert store.save(payload_bytes, etags={"https://models.dev/api.json": '"disk-etag"'}, saved_at=9e12) is True

    # Fresh cache instance hydrates directly from disk with zero network calls.
    fresh_cache = models_dev._CatalogCache(disk_store=store)
    with patch.object(models_dev, "_catalog_cache", fresh_cache), _upstream(lambda req: httpx.Response(500)) as up:
        resp = client.get(_ENDPOINT)
        assert resp.status_code == 200
        assert "gpt-day0-swr-v1" in resp.json()["data"]["openai"]["models"]
        assert up.requests == []

    # Corrupt disk file is quarantined automatically without crashing.
    (tmp_path / models_dev._PAYLOAD_FILE).write_text("{corrupt-json", encoding="utf-8")
    assert store.load() is None
    corrupt_files = list(tmp_path.glob(f"{models_dev._PAYLOAD_FILE}.corrupt.*"))
    assert len(corrupt_files) == 1


def test_readonly_filesystem_degrades_gracefully_and_gzip_response_served(tmp_path: Path, client: TestClient) -> None:
    store = models_dev._CatalogDiskStore(cache_dir=tmp_path)
    with (
        patch.object(store, "_atomic_write", return_value=False),
        patch.object(models_dev, "_catalog_cache", models_dev._CatalogCache(disk_store=store)),
        _upstream(lambda req: httpx.Response(200, json=_CATALOG_V1)),
    ):
        resp = client.get(_ENDPOINT, headers={"Accept-Encoding": "gzip"})
        assert resp.status_code == 200
        assert resp.json()["data"]["openai"]["models"]["gpt-day0-swr-v1"]["id"] == "gpt-day0-swr-v1"
        # Verify compressed envelope is valid gzipped JSON.
        env = models_dev._catalog_cache._cached
        assert env is not None
        decompressed = json.loads(gzip.decompress(env.gzip_envelope).decode("utf-8"))
        assert decompressed["success"] is True
