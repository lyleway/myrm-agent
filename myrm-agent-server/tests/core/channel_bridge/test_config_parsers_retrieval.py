"""extract_embedding_config: the settings page's retrieval block becomes the config the embedding factory takes."""

from __future__ import annotations

import pytest

from app.core.channel_bridge.config_parsers.retrieval import extract_embedding_config


def _settings(**changes: object) -> dict[str, object]:
    return {
        "embeddingApplied": True,
        "embeddingConfig": {"provider": "openai", "model": "text-embedding-3-small", "apiKey": "sk-embed"},
        **changes,
    }


def test_applied_settings_become_a_routed_config() -> None:
    embedding = extract_embedding_config(_settings())

    assert embedding is not None
    assert (embedding.model, embedding.api_key, embedding.api_base) == ("openai/text-embedding-3-small", "sk-embed", None)


def test_siliconflow_is_an_openai_compatible_endpoint_with_its_own_default_base() -> None:
    config = {"provider": "siliconflow", "model": "BAAI/bge-m3", "apiKey": "sk-sf"}

    embedding = extract_embedding_config(_settings(embeddingConfig=config))

    assert embedding is not None
    assert (embedding.model, embedding.api_base) == ("openai/BAAI/bge-m3", "https://api.siliconflow.cn/v1")


def test_an_endpoint_the_user_set_wins_over_the_providers_default() -> None:
    config = {"provider": "siliconflow", "model": "BAAI/bge-m3", "apiKey": "sk-sf", "apiBase": "http://localhost:8000/v1"}

    embedding = extract_embedding_config(_settings(embeddingConfig=config))

    assert embedding is not None
    assert embedding.api_base == "http://localhost:8000/v1"


def test_a_model_id_with_a_catalog_prefix_goes_to_the_users_endpoint_unchanged() -> None:
    """Cloudflare Workers AI names its models ``@cf/...`` and is reached through the account's own base URL."""
    base = "https://api.cloudflare.com/client/v4/accounts/account-id/ai/v1"
    config = {"provider": "openai_compatible", "model": "@cf/baai/bge-m3", "apiKey": "cf-token", "apiBase": base}

    embedding = extract_embedding_config(_settings(embeddingConfig=config))

    assert embedding is not None
    assert (embedding.model, embedding.api_key, embedding.api_base) == ("openai/@cf/baai/bge-m3", "cf-token", base)


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"embeddingApplied": False}, id="not-applied"),
        pytest.param({"embeddingConfig": {"provider": "openai", "model": "m"}}, id="no-key"),
        pytest.param({"embeddingConfig": {"provider": "openai", "model": "", "apiKey": "k"}}, id="no-model"),
        pytest.param({"embeddingConfig": "not-a-block"}, id="not-a-block"),
    ],
)
def test_an_embedding_that_is_unapplied_or_incomplete_is_left_out(changes: dict[str, object]) -> None:
    assert extract_embedding_config(_settings(**changes)) is None


@pytest.mark.parametrize("settings", [None, {}])
def test_no_retrieval_settings_is_no_config(settings: dict[str, object] | None) -> None:
    assert extract_embedding_config(settings) is None
