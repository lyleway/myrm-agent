"""Tests for /integrations/llm/model-info/batch lookups: gateway routes, spelling and registrations."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.llms.catalog import known_models, store

from app.api.integrations.llms import ModelCapabilities
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="integrations")
_BATCH = "/api/v1/integrations/llm/model-info/batch"



def _overlay_model(model: str, info: dict[str, object]) -> None:
    store.replace_catalog_snapshot(
        store.overlay_snapshot_entries(store._snapshot(), {model: info}),
        source="test",
    )

@pytest.fixture
def client() -> Iterator[TestClient]:
    """TestClient with auth bypassed via loopback IP mock."""
    with patch("app.core.security.auth.identity.is_loopback_ip", return_value=True):
        yield TestClient(app)


@pytest.fixture(autouse=True)
def _isolated_registrations(monkeypatch: pytest.MonkeyPatch) -> None:
    store.reset_catalog_snapshot()


def _capabilities(client: TestClient, model: str) -> dict[str, object]:
    response = client.post(_BATCH, json={"models": [model]})
    assert response.status_code == 200
    return response.json()["data"][model]


def test_direct_hit_returns_the_capabilities(client: TestClient) -> None:
    assert _capabilities(client, "gpt-4o")["supports_vision"] is True


def test_unmapped_custom_gateway_and_local_providers_do_not_guess_capabilities(client: TestClient) -> None:
    assert _capabilities(client, "my-gateway/openai/gpt-4o") == ModelCapabilities().model_dump()
    assert _capabilities(client, "ollama/gpt-4o") == ModelCapabilities().model_dump()


def test_builtin_cloud_gateway_infers_safe_window_and_vision_without_fabricating_prices(client: TestClient) -> None:
    capabilities = _capabilities(client, "siliconflow/deepseek-ai/DeepSeek-V3.2")
    assert capabilities["max_input_tokens"] == 163_840
    assert capabilities["input_cost_per_token"] is None
    assert capabilities["output_cost_per_token"] is None
    assert capabilities["supports_prompt_caching"] is False
    assert capabilities["supports_web_search"] is False


def test_the_spelling_of_the_name_does_not_matter(client: TestClient) -> None:
    key, entry = next(
        (name, info)
        for name, info in known_models().items()
        if name != name.lower() and isinstance(info.get("max_input_tokens"), int)
    )
    for spelled in (key, key.lower()):
        assert _capabilities(client, spelled)["max_input_tokens"] == entry["max_input_tokens"]


def test_the_capabilities_carry_no_legacy_max_tokens_field(client: TestClient) -> None:
    assert "max_tokens" not in _capabilities(client, "gpt-4o")


def test_an_unknown_model_gets_empty_capabilities(client: TestClient) -> None:
    assert _capabilities(client, "completely_non_existent_fake_model_xyz_999") == ModelCapabilities().model_dump()


def test_a_registered_model_resolves_through_a_gateway_route(client: TestClient) -> None:
    _overlay_model("zai/glm-test-vision", {"provider": "zai", "supports_vision": True, "max_input_tokens": 64_000})
    capabilities = _capabilities(client, "openrouter/zai/glm-test-vision")
    assert capabilities["supports_vision"] is True
    assert capabilities["max_input_tokens"] == 64_000
