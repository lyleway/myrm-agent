"""Tests for LM Studio loaded_instances and llama.cpp /props?autoload=false local engine probing (R5)."""

from __future__ import annotations

from unittest.mock import patch

import httpx

from app.api.integrations.llms.discovery_metadata import extract_models_metadata
from tests.api.integrations.discover_models_support import discovery_test_client, json_response, mock_httpx_client


def test_lm_studio_loaded_instances_extracts_hard_limit_context_length() -> None:
    payload = {
        "models": [
            {
                "key": "qwen2.5-coder-14b",
                "max_context_length": 131_072,
                "loaded_instances": [
                    {"id": "inst-1", "config": {"context_length": 16_384}},
                ],
            }
        ]
    }
    metadata = extract_models_metadata(payload)
    assert "qwen2.5-coder-14b" in metadata
    entry = metadata["qwen2.5-coder-14b"]
    assert entry.max_input_tokens == 16_384
    assert entry.total_context_tokens == 16_384
    assert entry.theoretical_context_tokens == 131_072
    assert entry.is_hard_limit is True


def test_discover_models_probes_llamacpp_props_with_autoload_false_on_local_host() -> None:
    seen_requests: list[tuple[str, dict[str, str] | None]] = []

    async def _fake_secure_request(
        _client: object,
        _method: str,
        url: str,
        **kwargs: object,
    ) -> httpx.Response:
        params = kwargs.get("params")
        seen_requests.append((url, dict(params) if isinstance(params, dict) else None))
        if url.endswith("/v1/models"):
            return json_response({"data": [{"id": "llama-3.3-8b-q4"}]}, url=url)
        if url.endswith("/props"):
            assert isinstance(params, dict)
            assert params.get("autoload") == "false"
            assert params.get("model") == "llama-3.3-8b-q4"
            return json_response(
                {"default_generation_settings": {"n_ctx": 32_768}},
                url=url,
            )
        return json_response({}, url=url, status_code=404)

    with (
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
        patch("app.api.integrations.llms.discovery.create_httpx_client", side_effect=mock_httpx_client),
        patch("app.api.integrations.llms.discovery.secure_request", side_effect=_fake_secure_request),
        patch("app.api.integrations.llms.llamacpp_probe.secure_request", side_effect=_fake_secure_request),
        discovery_test_client() as client,
    ):
        resp = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:8080/v1"},
        )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["success"] is True
    assert data["models"] == ["llama-3.3-8b-q4"]
    meta = data["model_metadata"]["llama-3.3-8b-q4"]
    assert meta["source"] == "llamacpp_props"
    assert meta["max_input_tokens"] == 32_768
    assert meta["is_hard_limit"] is True
    assert any(url.endswith("/props") and params and params.get("autoload") == "false" for url, params in seen_requests)


def test_discover_models_skips_llamacpp_props_silently_on_404_or_501() -> None:
    async def _fake_secure_request(
        _client: object,
        _method: str,
        url: str,
        **_kwargs: object,
    ) -> httpx.Response:
        if url.endswith("/v1/models"):
            return json_response({"data": [{"id": "plain-local-model"}]}, url=url)
        return json_response({"detail": "Not found"}, url=url, status_code=404)

    with (
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
        patch("app.api.integrations.llms.discovery.create_httpx_client", side_effect=mock_httpx_client),
        patch("app.api.integrations.llms.discovery.secure_request", side_effect=_fake_secure_request),
        patch("app.api.integrations.llms.llamacpp_probe.secure_request", side_effect=_fake_secure_request),
        discovery_test_client() as client,
    ):
        resp = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:8080/v1"},
        )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["success"] is True
    assert data["models"] == ["plain-local-model"]
    assert data["model_metadata"] == {}
