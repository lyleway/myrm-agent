from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.toolkits.llms.core.credential_pool import CredentialPoolStrategy
from myrm_agent_harness.toolkits.llms.core.manager import LLMManager


@pytest.fixture(autouse=True)
def _clear_llm_cache() -> None:
    LLMManager.clear_cache()
    yield
    LLMManager.clear_cache()


def _mock_chat_model(*, api_key: str, **kwargs: object) -> MagicMock:
    model = MagicMock()
    model.model = f"model-{api_key}"
    return model


def _make_config(api_keys: list[str], strategy: str | CredentialPoolStrategy) -> SimpleNamespace:
    return SimpleNamespace(
        model="test-model",
        api_key=api_keys[0],
        base_url="https://example.invalid",
        model_kwargs={},
        api_keys=api_keys,
        credential_pool_strategy=strategy,
    )


def test_pooled_cache_is_order_sensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.llms.core.manager.create_chat_model",
        _mock_chat_model,
    )

    first = LLMManager._get_pooled_llm(
        model="test-model",
        api_keys=["key-a", "key-b"],
        base_url="https://example.invalid",
        temperature=0.2,
        streaming=False,
        credential_pool_strategy=CredentialPoolStrategy.ROUND_ROBIN,
    )
    second = LLMManager._get_pooled_llm(
        model="test-model",
        api_keys=["key-b", "key-a"],
        base_url="https://example.invalid",
        temperature=0.2,
        streaming=False,
        credential_pool_strategy=CredentialPoolStrategy.ROUND_ROBIN,
    )

    assert first is not second


def test_pooled_cache_is_strategy_sensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.llms.core.manager.create_chat_model",
        _mock_chat_model,
    )

    first = LLMManager._get_pooled_llm(
        model="test-model",
        api_keys=["key-a", "key-b"],
        base_url="https://example.invalid",
        temperature=0.2,
        streaming=False,
        credential_pool_strategy=CredentialPoolStrategy.ROUND_ROBIN,
    )
    second = LLMManager._get_pooled_llm(
        model="test-model",
        api_keys=["key-a", "key-b"],
        base_url="https://example.invalid",
        temperature=0.2,
        streaming=False,
        credential_pool_strategy=CredentialPoolStrategy.FILL_FIRST,
    )

    assert first is not second


@pytest.mark.asyncio
async def test_get_llm_from_config_uses_config_pool_strategy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.llms.core.manager.create_chat_model",
        _mock_chat_model,
    )

    config = _make_config(["key-a", "key-b"], "fill_first")
    llm = await LLMManager.get_llm_from_config(config, streaming=False)

    assert llm.credential_pool.strategy == CredentialPoolStrategy.FILL_FIRST


@pytest.mark.asyncio
async def test_get_llm_from_config_top_level_temperature_overrides_model_kwargs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def _capturing_model(*, api_key: str, **kwargs: object) -> MagicMock:
        captured.update(kwargs)
        model = MagicMock()
        model.model = f"model-{api_key}"
        return model

    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.llms.core.manager.create_chat_model",
        _capturing_model,
    )

    config = SimpleNamespace(
        model="test-model",
        api_key="key-a",
        base_url="https://example.invalid",
        temperature=0.5,
        model_kwargs={"temperature": 0.9, "max_tokens": 1024},
        api_keys=None,
        credential_pool_strategy=None,
    )

    await LLMManager.get_llm_from_config(config, streaming=False)

    assert captured["temperature"] == 0.5
    assert captured["max_tokens"] == 1024


@pytest.mark.asyncio
async def test_get_llm_from_config_keeps_model_kwargs_temperature_when_top_level_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def _capturing_model(*, api_key: str, **kwargs: object) -> MagicMock:
        captured.update(kwargs)
        model = MagicMock()
        model.model = f"model-{api_key}"
        return model

    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.llms.core.manager.create_chat_model",
        _capturing_model,
    )

    config = SimpleNamespace(
        model="test-model",
        api_key="key-a",
        base_url="https://example.invalid",
        temperature=None,
        model_kwargs={"temperature": 0.7},
        api_keys=None,
        credential_pool_strategy=None,
    )

    await LLMManager.get_llm_from_config(config, streaming=False)

    assert captured["temperature"] == 0.7


@pytest.mark.asyncio
async def test_get_llm_from_config_passes_top_level_reasoning_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def _capturing_model(*, api_key: str, **kwargs: object) -> MagicMock:
        captured.update(kwargs)
        model = MagicMock()
        model.model = f"model-{api_key}"
        return model

    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.llms.core.manager.create_chat_model",
        _capturing_model,
    )

    config = SimpleNamespace(
        model="deepseek/deepseek-v4-pro",
        api_key="key-a",
        base_url="https://example.invalid",
        temperature=None,
        reasoning_effort="max",
        model_kwargs={"reasoning_effort": "low"},
        api_keys=None,
        credential_pool_strategy=None,
    )

    await LLMManager.get_llm_from_config(config, streaming=False)

    assert captured["reasoning_effort"] == "max"


@pytest.mark.asyncio
async def test_single_and_pooled_cache_isolate_by_identity_window_and_pricing() -> None:
    """Two providers rewriting to the same wire model name must never share cached LLM instances."""
    from myrm_agent_harness.core.config.llm import LLMConfig
    from myrm_agent_harness.core.config.model_identity import ModelIdentity, ModelPricing
    from myrm_agent_harness.toolkits.llms.core.key_pool_llm import KeyPoolLLM
    from myrm_agent_harness.toolkits.llms.core.llm import TransportChatModel

    cfg_opencode = LLMConfig(
        model="openai/minimax-m3.1-flash",
        api_key="sk-shared",
        base_url="https://api.example.invalid/v1",
        model_identity=ModelIdentity.from_provider_model("opencode_go", "minimax-m3.1-flash"),
        max_context_tokens=1_000_000,
    )
    cfg_custom = LLMConfig(
        model="openai/minimax-m3.1-flash",
        api_key="sk-shared",
        base_url="https://api.example.invalid/v1",
        model_identity=ModelIdentity.from_provider_model("custom_proxy", "minimax-m3.1-flash"),
        max_context_tokens=1_000_000,
    )
    cfg_custom_small = cfg_custom.model_copy(update={"max_context_tokens": 64_000})
    cfg_custom_priced = cfg_custom.model_copy(
        update={"model_pricing": ModelPricing.from_per_million(1.0, 2.0)}
    )

    llm_a = await LLMManager.get_llm_from_config(cfg_opencode, streaming=False)
    llm_a_again = await LLMManager.get_llm_from_config(cfg_opencode, streaming=False)
    llm_b = await LLMManager.get_llm_from_config(cfg_custom, streaming=False)
    llm_c = await LLMManager.get_llm_from_config(cfg_custom_small, streaming=False)
    llm_d = await LLMManager.get_llm_from_config(cfg_custom_priced, streaming=False)

    assert isinstance(llm_a, TransportChatModel)
    assert llm_a is llm_a_again
    assert llm_a is not llm_b
    assert llm_b is not llm_c
    assert llm_b is not llm_d
    assert llm_a.resolved_metadata is not None
    assert llm_a.resolved_metadata.identity == ModelIdentity("opencode_go", "minimax-m3.1-flash")

    # Multi-key pooled cache must also isolate by identity, window, and pricing.
    pool_a = await LLMManager.get_llm_from_config(cfg_opencode, streaming=False, api_keys=["k1", "k2"])
    pool_b = await LLMManager.get_llm_from_config(cfg_custom, streaming=False, api_keys=["k1", "k2"])
    pool_c = await LLMManager.get_llm_from_config(cfg_custom_priced, streaming=False, api_keys=["k1", "k2"])

    assert isinstance(pool_a, KeyPoolLLM)
    assert isinstance(pool_b, KeyPoolLLM)
    assert isinstance(pool_c, KeyPoolLLM)
    assert pool_a is not pool_b
    assert pool_b is not pool_c
    assert pool_a.resolved_metadata is not None
    assert pool_a.resolved_metadata.identity == ModelIdentity("opencode_go", "minimax-m3.1-flash")


@pytest.mark.asyncio
async def test_resolved_metadata_preserves_nested_raw_model_and_never_leaks_to_wire_params() -> None:
    """Binding identity/pricing metadata must keep wire params byte-for-byte unchanged."""
    from myrm_agent_harness.core.config.llm import LLMConfig
    from myrm_agent_harness.core.config.model_identity import ModelIdentity, ModelPricing
    from myrm_agent_harness.toolkits.llms.core.llm import TransportChatModel

    base_cfg = LLMConfig(
        model="openai/Qwen/Qwen3.8-2.4T-A95B",
        api_key="sk-test",
        base_url="https://api.deepinfra.com/v1/openai",
        temperature=0.3,
    )
    meta_cfg = base_cfg.model_copy(
        update={
            "model_identity": ModelIdentity.from_provider_model("deepinfra", "Qwen/Qwen3.8-2.4T-A95B"),
            "max_context_tokens": 262_144,
            "model_pricing": ModelPricing.from_per_million(0.5, 1.5),
        }
    )

    plain_llm = await LLMManager.get_llm_from_config(base_cfg, streaming=False)
    meta_llm = await LLMManager.get_llm_from_config(meta_cfg, streaming=False)

    assert isinstance(plain_llm, TransportChatModel)
    assert isinstance(meta_llm, TransportChatModel)
    assert meta_llm.resolved_metadata is not None
    assert meta_llm.resolved_metadata.identity is not None
    assert meta_llm.resolved_metadata.identity.raw_model == "Qwen/Qwen3.8-2.4T-A95B"
    assert meta_llm.resolved_metadata.identity.qualified_id == "deepinfra/Qwen/Qwen3.8-2.4T-A95B"
    assert meta_llm._default_params == plain_llm._default_params
    assert meta_llm._client_params == plain_llm._client_params
    assert "resolved_metadata" not in meta_llm.model_kwargs
    assert "resolved_metadata" not in (meta_llm.extra_body or {})
