"""End-to-end integration tests for Batch 1 Model Catalog (R1-R5, R7-R9).

Exercises the live FastAPI integrations app, atomic Harness CatalogSnapshot hot-reload,
provider-scoped namespace isolation, local engine discovery with timeout clamping,
model_resolver enrichment/output-ceiling layering, and artifact ai_proxy $0/$0 admission.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.api.config import ModelIdentity, ModelPricing, ResolvedModelMetadata
from myrm_agent_harness.toolkits.llms.catalog import (
    catalog_generation,
    model_info,
    reset_catalog_snapshot,
    resolve_catalog_window,
)

from app.api.integrations import models_dev
from app.core.channel_bridge.model_resolver.enrich import enrich_model_capabilities, enrich_model_context_window
from app.core.types import ModelConfig
from app.services.artifact_apps.ai_proxy import AiRejected, AiRequest, _upper_bound_cost
from tests.api.integrations.discover_models_support import discovery_test_client, json_response, mock_httpx_client
from tests.support.minimal_app import build_minimal_app

_APP = build_minimal_app(preset="integrations")
_MODELS_DEV_ENDPOINT = "/api/v1/integrations/models-dev"
_REFRESH_ENDPOINT = "/api/v1/integrations/models-dev/refresh"


@pytest.fixture(autouse=True)
def _reset_catalog_and_proxy_state(tmp_path: Path) -> Iterator[None]:
    reset_catalog_snapshot()
    cache = models_dev._CatalogCache(disk_store=models_dev._CatalogDiskStore(cache_dir=tmp_path))
    with (
        patch.object(models_dev, "_catalog_cache", cache),
        patch("app.core.security.auth.identity.is_loopback_ip", return_value=True),
    ):
        yield
    reset_catalog_snapshot()


def test_e2e_models_dev_refresh_hot_reloads_harness_catalog_and_enriches_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1+R2+R4+R7 E2E: refresh overlays day-0 model into Harness snapshot and enriches ModelConfig."""
    day0_payload = {
        "google": {
            "id": "google",
            "name": "Google",
            "doc": "should-be-stripped-by-projection",
            "models": {
                "gemini-day0-e2e": {
                    "id": "gemini-day0-e2e",
                    "name": "Gemini Day0 E2E",
                    "limit": {"input": 512_000, "context": 600_000, "output": 32_768},
                    "cost": {"input": 1.0, "output": 4.0},
                    "modalities": {"input": ["text", "image"], "output": ["text"]},
                    "tool_call": True,
                    "reasoning": True,
                    "release_date": "2026-12-29",
                }
            },
        }
    }
    raw_body = json.dumps(day0_payload).encode("utf-8")

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=raw_body, headers={"ETag": '"e2e-v1"'}, request=request)

    def _fake_client(**_kwargs: object) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    monkeypatch.setattr(models_dev, "create_httpx_client", _fake_client)
    gen_before = catalog_generation()

    with TestClient(_APP) as client:
        refresh_resp = client.post(_REFRESH_ENDPOINT)
        assert refresh_resp.status_code == 200
        refresh_data = refresh_resp.json()["data"]
        assert refresh_data["generation"] > gen_before

        # Gzip projection serves stripped payload cleanly without upstream 502.
        get_resp = client.get(_MODELS_DEV_ENDPOINT, headers={"Accept-Encoding": "gzip"})
        assert get_resp.status_code == 200
        assert get_resp.headers.get("content-encoding") == "gzip"
        envelope = get_resp.json()
        assert envelope["success"] is True
        assert "doc" not in envelope["data"]["google"]
        assert "gemini-day0-e2e" in envelope["data"]["google"]["models"]

    # Day-0 model is immediately visible in Harness snapshot under provider-scoped namespace.
    assert model_info("gemini/gemini-day0-e2e") is not None
    assert model_info("gemini-day0-e2e", "gemini") is not None
    assert model_info("gemini-day0-e2e", "openrouter") is None
    resolved_win = resolve_catalog_window("gemini/gemini-day0-e2e", "gemini")
    assert resolved_win.source == "declared"
    assert resolved_win.tokens == 512_000

    # Resolver picks up hot-reloaded context + vision + user max_output_tokens override.
    cfg = ModelConfig(
        model="gemini/gemini-day0-e2e",
        api_key="sk-test",
        model_identity=ModelIdentity(provider_id="gemini", raw_model="gemini-day0-e2e"),
    )
    providers_dict: dict[str, object] = {
        "customModelInfo": {
            "gemini/gemini-day0-e2e": {
                "source": "user",
                "max_output_tokens": 16_384,
            }
        }
    }
    enriched = enrich_model_context_window(cfg, providers_dict)
    enriched = enrich_model_capabilities(enriched, providers_dict)
    assert enriched.max_context_tokens == 512_000
    assert enriched.window_source == "declared"
    assert enriched.max_output_tokens == 16_384
    assert enriched.supports_vision is True


def test_e2e_local_discovery_probes_lm_studio_and_clamps_timeout() -> None:
    """R5+R8 E2E: discovery endpoint clamps timeout_seconds and extracts LM Studio loaded_instances window."""
    lm_payload = {
        "models": [
            {
                "key": "qwen3-coder-30b",
                "type": "llm",
                "max_context_length": 262_144,
                "loaded_instances": [{"id": "inst-1", "config": {"context_length": 32_768}}],
            }
        ]
    }

    async def _fake_request(_client: object, _method: str, url: str, **_kwargs: object) -> httpx.Response:
        if url.endswith("/api/v1/models"):
            return json_response(lm_payload, url=url)
        return json_response({}, url=url, status_code=404)

    with (
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
        patch("app.api.integrations.llms.discovery.create_httpx_client", side_effect=mock_httpx_client),
        patch("app.api.integrations.llms.discovery.secure_request", side_effect=_fake_request),
        patch("app.api.integrations.llms.llamacpp_probe.secure_request", side_effect=_fake_request),
        discovery_test_client() as client,
    ):
        resp = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={
                "provider_id": "lm_studio",
                "api_url": "http://127.0.0.1:1234/api/v1",
                "timeout_seconds": 999,
            },
        )
        assert resp.status_code == 200
        payload = resp.json()["data"]
        metadata = payload["model_metadata"]
        assert "qwen3-coder-30b" in metadata
        assert metadata["qwen3-coder-30b"]["max_input_tokens"] == 32_768
        assert metadata["qwen3-coder-30b"]["is_hard_limit"] is True


def test_e2e_ai_proxy_admits_zero_cost_free_model_and_rejects_unpriced() -> None:
    """R4 E2E: explicit $0/$0 custom pricing is known ($0.0), while unknown custom model raises AiRejected."""

    class _StubLlm:
        def __init__(self, model_name: str, resolved_metadata: ResolvedModelMetadata | None = None) -> None:
            self.model_name = model_name
            self.resolved_metadata = resolved_metadata

    req = AiRequest(prompt="Summarize this report.", system=None, max_tokens=256)
    free_meta = ResolvedModelMetadata(
        identity=ModelIdentity(provider_id="local_free", raw_model="qwen-free"),
        pricing=ModelPricing(input_cost_per_token=0.0, output_cost_per_token=0.0),
    )
    assert _upper_bound_cost(_StubLlm("local_free/qwen-free", free_meta), req) == 0.0

    with pytest.raises(AiRejected) as exc_info:
        _upper_bound_cost(_StubLlm("custom_unpriced/unknown-model-xyz"), req)
    assert exc_info.value.code == "unavailable"
