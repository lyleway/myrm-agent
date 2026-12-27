"""Tests for /integrations/llm/discover-models endpoint."""

from __future__ import annotations

import json
from collections.abc import Iterator
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.core.security.guards.ssrf import SSRFSecurityError

from app.api.integrations.llms import (
    _LOCAL_NO_AUTH_KEY_MARKER,
    _apply_local_no_auth_marker_transport_overrides,
)
from tests.api.integrations.discover_models_support import discovery_test_client, json_response, mock_httpx_client


@pytest.fixture
def client() -> Iterator[TestClient]:
    with discovery_test_client() as client:
        yield client


def test_discover_models_requires_key_for_non_local_endpoint(client: TestClient) -> None:
    response = client.post(
        "/api/v1/integrations/llm/discover-models",
        json={"api_url": "https://api.openai.com/v1", "api_key": ""},
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success"] is False
    assert "API key is required" in (data.get("error") or "")


def test_discover_models_allows_loopback_no_auth_in_local_mode(client: TestClient) -> None:
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            return_value=json_response({"data": [{"id": "qwen3:8b"}]}),
        ) as secure_request_mock,
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:8899/v1"},
        )
        assert secure_request_mock.called

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["success"] is True
    assert payload["no_auth_local"] is True
    assert payload["normalized_api_url"] == "http://127.0.0.1:8899/v1"
    assert payload["models"] == ["qwen3:8b"]


def test_discover_models_allows_loopback_with_explicit_key_in_local_mode(client: TestClient) -> None:
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            return_value=json_response({"data": [{"id": "qwen3:14b"}]}),
        ) as secure_request_mock,
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:8899/v1", "api_key": "sk-local"},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["success"] is True
    assert payload["no_auth_local"] is False
    assert payload["models"] == ["qwen3:14b"]

    assert secure_request_mock.call_count == 1
    called_kwargs = secure_request_mock.call_args.kwargs
    assert called_kwargs["allowed_internal_hosts"] == ["127.0.0.1"]
    assert called_kwargs["headers"]["Authorization"] == "Bearer sk-local"


def test_discover_models_reports_ssrf_block(client: TestClient) -> None:
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            side_effect=SSRFSecurityError("blocked internal target"),
        ),
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:8899/v1"},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["success"] is False
    assert "SSRF blocked" in (payload.get("error") or "")


def test_discover_models_external_https_provider(client: TestClient) -> None:
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            return_value=json_response(
                {"data": [{"id": "deepseek-v4-flash"}, {"id": "minimax-m3"}]},
                url="https://93.184.216.34/zen/go/v1/models",
            ),
        ) as secure_request_mock,
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={
                "api_url": "https://opencode.ai/zen/go/v1",
                "api_key": "sk-test-opencode-go",
            },
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["success"] is True
    assert payload["normalized_api_url"] == "https://opencode.ai/zen/go/v1"
    assert payload["models"] == ["deepseek-v4-flash", "minimax-m3"]
    assert secure_request_mock.await_count >= 1


def test_discover_models_sends_the_pasted_query_with_every_probe(client: TestClient) -> None:
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            return_value=json_response({"data": [{"id": "m1"}]}, url="https://93.184.216.34/v1/models"),
        ) as secure_request_mock,
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "https://gw.example/v1/chat/completions?team=a", "api_key": "sk-test"},
        )

    payload = response.json()["data"]
    assert payload["success"] is True
    assert payload["normalized_api_url"] == "https://gw.example/v1"
    assert secure_request_mock.call_args.kwargs["params"] == {"team": "a"}


def test_discover_models_refuses_a_scheme_less_address_before_sending_the_key(client: TestClient) -> None:
    with patch("app.api.integrations.llms.discovery.secure_request") as secure_request_mock:
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "api.example.com/v1", "api_key": "sk-test"},
        )

    payload = response.json()["data"]
    assert payload["success"] is False
    assert "absolute http:// or https:// URL" in payload["error"]
    assert "sk-test" not in json.dumps(payload)
    secure_request_mock.assert_not_called()


def test_local_no_auth_marker_overrides_authorization_header() -> None:
    result = _apply_local_no_auth_marker_transport_overrides(
        {"extra_headers": {"X-Test": "1"}},
        _LOCAL_NO_AUTH_KEY_MARKER,
    )
    assert result["extra_headers"]["Authorization"] == ""
    assert result["extra_headers"]["X-Test"] == "1"


def test_non_marker_preserves_model_kwargs() -> None:
    original = {"extra_headers": {"Authorization": "Bearer sk-real"}, "temperature": 0.2}
    result = _apply_local_no_auth_marker_transport_overrides(original, "sk-real")
    assert result == original


def test_normalize_api_base_reads_the_pasted_address_like_a_chat_call(client: TestClient) -> None:
    """_normalize_api_base: operation suffix strip, query kept apart, fragment dropped."""
    from app.api.integrations.llms import _normalize_api_base

    assert _normalize_api_base("http://127.0.0.1:8899/v1/chat/completions").root == "http://127.0.0.1:8899/v1"
    assert _normalize_api_base("https://api.openai.com/v1/models").root == "https://api.openai.com/v1"
    assert _normalize_api_base("https://api.openai.com/v1/responses").root == "https://api.openai.com/v1"
    assert _normalize_api_base("http://localhost:8080/v1/").root == "http://localhost:8080/v1"
    endpoint = _normalize_api_base("https://gw.example/v1/models?team=a#top")
    assert endpoint.root == "https://gw.example/v1"
    assert dict(endpoint.query) == {"team": "a"}


def test_normalize_api_base_rejects_invalid_inputs() -> None:
    """_normalize_api_base: empty, scheme-less, non-http scheme and missing hostname raise."""
    from app.api.integrations.llms import _normalize_api_base

    with pytest.raises(ValueError, match="required"):
        _normalize_api_base("   ")
    for invalid in ("127.0.0.1:8899/v1", "ftp://host/v1", "http:///v1"):
        with pytest.raises(ValueError, match=r"absolute http:// or https:// URL"):
            _normalize_api_base(invalid)


def test_build_models_candidates_path_variants() -> None:
    """_build_models_candidates covers /models path, parents, and root fallbacks."""
    from app.api.integrations.llms import _build_models_candidates

    with_models = _build_models_candidates("http://host/v1/models")
    assert "http://host/v1/models" in with_models

    nested = _build_models_candidates("http://host/a/b/v1")
    assert "http://host/a/b/models" in nested
    assert "http://host/a/models" in nested

    root = _build_models_candidates("http://host")
    assert "http://host/v1/models" in root
    assert "http://host/api/v1/models" in root
    assert "http://host/api/models" in root
    assert "http://host/models" in root


def test_extract_model_ids_all_shapes() -> None:
    """_extract_model_ids covers data, models, and top-level list payloads."""
    from app.api.integrations.llms import _extract_model_ids

    assert _extract_model_ids({"data": [{"id": "a"}, {"id": "b"}]}) == ["a", "b"]
    assert _extract_model_ids({"models": [{"id": "c"}]}) == ["c"]
    assert _extract_model_ids([{"id": "d"}, {"id": "e"}]) == ["d", "e"]
    assert _extract_model_ids({"unrelated": 1}) == []
    assert _extract_model_ids("nope") == []


def test_is_loopback_host_variants() -> None:
    """_is_loopback_host covers None, localhost, IPv4/IPv6 loopback, and public IP."""
    from app.api.integrations.llms import _is_loopback_host

    assert _is_loopback_host(None) is False
    assert _is_loopback_host("") is False
    assert _is_loopback_host("LOCALHOST") is True
    assert _is_loopback_host("127.0.0.1") is True
    assert _is_loopback_host("::1") is True
    assert _is_loopback_host("0.0.0.0") is True
    assert _is_loopback_host("8.8.8.8") is False
    assert _is_loopback_host("not-an-ip") is False


def test_discover_models_rejects_invalid_url(client: TestClient) -> None:
    """Invalid API URL surfaces the normalization error."""
    response = client.post(
        "/api/v1/integrations/llm/discover-models",
        json={"api_url": "   ", "api_key": "sk-test"},
    )
    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["success"] is False
    assert payload["error"] is not None


def test_discover_models_provider_http_error(client: TestClient) -> None:
    """Provider 4xx/5xx response is recorded and probing continues."""
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            return_value=json_response({"error": "boom"}, status_code=503),
        ),
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:8899/v1"},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["success"] is False
    assert "Provider returned 503" in (payload.get("error") or "")


def test_discover_models_invalid_json(client: TestClient) -> None:
    """Invalid JSON payload is recorded and probing continues."""
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            return_value=httpx.Response(
                status_code=200,
                content=b"<html>not json</html>",
                headers={"content-type": "text/html"},
                request=httpx.Request("GET", "http://127.0.0.1:8899/v1/models"),
            ),
        ),
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:8899/v1"},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["success"] is False
    assert "invalid JSON" in (payload.get("error") or "")


def test_discover_models_generic_error(client: TestClient) -> None:
    """Generic transport error surfaces as last_error."""
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            side_effect=RuntimeError("connection refused"),
        ),
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:8899/v1"},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["success"] is False
    assert "connection refused" in (payload.get("error") or "")


def test_discover_models_connection_failure_handled_gracefully(client: TestClient) -> None:
    """When a trusted split-stack endpoint is down or unreachable, returns success=False with clear error."""
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            side_effect=httpx.ConnectError("Connection refused"),
        ),
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://192.168.1.99:11434/v1"},
        )
        assert response.status_code == 200
        payload = response.json()["data"]
        assert payload["success"] is False
        assert "Connection refused" in (payload.get("error") or "")


def test_discover_models_extracts_vllm_lmstudio_and_openrouter_metadata_without_conflating_fields(
    client: TestClient,
) -> None:
    """Single /v1/models response extracts verified context/output/modality metadata cleanly."""
    payload_body = {
        "data": [
            {"id": "vllm-qwen3-32b", "max_model_len": 32768},
            {"id": "lmstudio-llama3", "max_context_length": 65536},
            {
                "id": "z-ai/glm-5.3:free",
                "context_length": 131072,
                "top_provider": {"context_length": 131072, "max_completion_tokens": 8192},
                "architecture": {"input_modalities": ["text", "image"]},
                "supported_parameters": ["tools", "reasoning"],
            },
            # Output-only field must never be promoted into context window.
            {"id": "output-only-model", "max_completion_tokens": 4096},
        ]
    }
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            return_value=json_response(payload_body, url="https://openrouter.ai/api/v1/models"),
        ),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "https://openrouter.ai/api/v1", "api_key": "sk-or"},
        )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success"] is True
    meta = data["model_metadata"]
    assert meta["vllm-qwen3-32b"]["total_context_tokens"] == 32768
    assert meta["vllm-qwen3-32b"]["is_hard_limit"] is True
    assert meta["lmstudio-llama3"]["total_context_tokens"] == 65536
    assert meta["z-ai/glm-5.3:free"]["total_context_tokens"] == 131072
    assert meta["z-ai/glm-5.3:free"]["max_output_tokens"] == 8192
    assert meta["z-ai/glm-5.3:free"]["supports_vision"] is True
    assert meta["z-ai/glm-5.3:free"]["supports_function_calling"] is True
    assert meta["z-ai/glm-5.3:free"]["supports_reasoning"] is True
    assert meta["output-only-model"]["max_output_tokens"] == 4096
    assert meta["output-only-model"]["total_context_tokens"] is None
    assert meta["output-only-model"]["max_input_tokens"] is None


def test_discover_models_rejects_oversized_body_above_4mib(client: TestClient) -> None:
    """Responses exceeding 4 MiB are rejected cleanly by the body-size guard."""
    huge_body = b"{" + b" " * (4 * 1024 * 1024 + 32) + b"}"
    oversized = httpx.Response(
        status_code=200,
        content=huge_body,
        headers={"content-type": "application/json"},
        request=httpx.Request("GET", "http://127.0.0.1:8899/v1/models"),
    )
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch("app.api.integrations.llms.discovery.secure_request", return_value=oversized),
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:8899/v1"},
        )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success"] is False
    assert "bytes limit" in (data.get("error") or "")


def test_discover_models_enriches_ollama_show_metadata_only_for_explicit_ollama(client: TestClient) -> None:
    """Explicit provider_id='ollama' on local host runs bounded /api/show enrichment."""
    from app.api.integrations.ollama import OllamaShowMetadata

    ollama_meta = {
        "qwen3:8b": OllamaShowMetadata(
            runtime_context_tokens=16384,
            theoretical_context_tokens=131072,
            supports_vision=False,
            supports_function_calling=True,
            supports_reasoning=True,
        )
    }
    with (
        patch("app.api.integrations.llms.discovery.create_httpx_client", mock_httpx_client),
        patch(
            "app.api.integrations.llms.discovery.secure_request",
            return_value=json_response({"data": [{"id": "qwen3:8b"}]}),
        ),
        patch("app.api.integrations.llms.discovery.is_local_mode", return_value=True),
        patch(
            "app.api.integrations.llms.discovery.probe_ollama_models_metadata",
            return_value=ollama_meta,
        ) as probe_mock,
    ):
        response = client.post(
            "/api/v1/integrations/llm/discover-models",
            json={"api_url": "http://127.0.0.1:11434/v1", "provider_id": "ollama"},
        )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["success"] is True
    assert probe_mock.await_count == 1
    assert data["model_metadata"]["qwen3:8b"]["max_input_tokens"] == 16384
    assert data["model_metadata"]["qwen3:8b"]["theoretical_context_tokens"] == 131072
    assert data["model_metadata"]["qwen3:8b"]["is_hard_limit"] is True
    assert data["model_metadata"]["qwen3:8b"]["supports_function_calling"] is True
    assert data["model_metadata"]["qwen3:8b"]["source"] == "ollama_show"
