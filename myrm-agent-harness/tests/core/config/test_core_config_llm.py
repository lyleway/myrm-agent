"""Tests for core.config.llm and core.config.model_identity — framework-agnostic LLM configuration.

Covers ModelIdentity, ModelPricing, ResolvedModelMetadata, and LLMConfig: construction, validation,
immutability, from_env(), and type identity with the agent.config.llm re-exports.
"""

import pytest
from pydantic import ValidationError

from myrm_agent_harness.core.config.llm import LLMConfig
from myrm_agent_harness.core.config.model_identity import (
    ModelIdentity,
    ModelPricing,
    ResolvedModelMetadata,
)


class TestModelIdentity:
    def test_preserves_nested_organization_namespaces(self) -> None:
        ident = ModelIdentity.from_provider_model("deepinfra", "Qwen/Qwen3.8-2.4T-A95B")
        assert ident.provider_id == "deepinfra"
        assert ident.raw_model == "Qwen/Qwen3.8-2.4T-A95B"
        assert ident.qualified_id == "deepinfra/Qwen/Qwen3.8-2.4T-A95B"

        vercel = ModelIdentity.from_provider_model("vercel_ai_gateway", "anthropic/claude-opus-4.6")
        assert vercel.raw_model == "anthropic/claude-opus-4.6"
        assert vercel.qualified_id == "vercel_ai_gateway/anthropic/claude-opus-4.6"

    def test_folds_only_redundant_leading_provider_prefix(self) -> None:
        vercel = ModelIdentity.from_provider_model("vercel_ai_gateway", "vercel_ai_gateway/anthropic/claude-opus-4.6")
        assert vercel.raw_model == "anthropic/claude-opus-4.6"
        assert vercel.qualified_id == "vercel_ai_gateway/anthropic/claude-opus-4.6"

        # OpenRouter keeps two-segment ``openrouter/*`` slugs intact while folding redundant
        # route prefixes (both doubly prefixed slugs and three-segment vendor/model routes).
        for slug in ("openrouter/auto", "openrouter/free", "openrouter/bodybuilder"):
            ident = ModelIdentity.from_provider_model("openrouter", slug)
            assert ident.raw_model == slug
        or_dup = ModelIdentity.from_provider_model("openrouter", "openrouter/openrouter/auto")
        assert or_dup.raw_model == "openrouter/auto"

        or_three = ModelIdentity.from_provider_model("openrouter", "openrouter/openai/gpt-5.4")
        assert or_three.raw_model == "openai/gpt-5.4"
        assert or_three.qualified_id == "openrouter/openai/gpt-5.4"

        or_nested = ModelIdentity.from_provider_model("openrouter", "openrouter/openrouter/openai/gpt-5.4")
        assert or_nested.raw_model == "openai/gpt-5.4"
        assert or_nested.qualified_id == "openrouter/openai/gpt-5.4"

    def test_rejects_empty_raw_model(self) -> None:
        with pytest.raises(ValueError, match="raw_model"):
            ModelIdentity.from_provider_model("openai", "   ")

    def test_frozen_and_hashable(self) -> None:
        a = ModelIdentity.from_provider_model("opencode_go", "minimax-m3.1-flash")
        b = ModelIdentity.from_provider_model("opencode_go", "minimax-m3.1-flash")
        assert a == b
        assert a in {b}
        with pytest.raises(AttributeError):
            a.raw_model = "other"  # type: ignore[misc]


class TestModelPricingAndMetadata:
    def test_per_million_conversion_and_zero_cost(self) -> None:
        paid = ModelPricing.from_per_million(1.5, 4.5, cache_read_per_million=0.5, cache_write_per_million=2.0)
        assert paid.input_cost_per_token == pytest.approx(1.5e-6)
        assert paid.output_cost_per_token == pytest.approx(4.5e-6)
        assert paid.cache_read_input_token_cost == pytest.approx(0.5e-6)
        assert paid.cache_creation_input_token_cost == pytest.approx(2.0e-6)

        free = ModelPricing.from_per_million(0.0, 0.0)
        assert free.input_cost_per_token == 0.0
        assert free.output_cost_per_token == 0.0

    def test_rejects_negative_or_non_finite_cost(self) -> None:
        with pytest.raises(ValueError):
            ModelPricing.from_per_million(-1.0, 0.0)
        with pytest.raises(ValueError):
            ModelPricing(input_cost_per_token=float("nan"), output_cost_per_token=0.0)

    def test_resolved_metadata_cache_payload_distinguishes_fields(self) -> None:
        m1 = ResolvedModelMetadata(
            identity=ModelIdentity("opencode_go", "minimax-m3.1-flash"),
            max_context_tokens=1_000_000,
            window_source="declared",
        )
        m2 = ResolvedModelMetadata(
            identity=ModelIdentity("custom_proxy", "minimax-m3.1-flash"),
            max_context_tokens=1_000_000,
            window_source="declared",
        )
        assert m1.cache_key_payload() != m2.cache_key_payload()
        assert ResolvedModelMetadata().is_empty() is True


class TestLLMConfig:
    def test_basic_creation(self) -> None:
        c = LLMConfig(model="gpt-4", api_key="sk-test")
        assert c.model == "gpt-4"
        assert c.api_key == "sk-test"
        assert c.base_url is None
        assert c.temperature is None
        assert c.streaming is True
        assert c.max_context_tokens is None
        assert c.supports_vision is False
        assert c.supports_video is False
        assert c.model_identity is None
        assert c.model_pricing is None
        assert c.to_resolved_metadata() is None

    def test_all_fields(self) -> None:
        identity = ModelIdentity.from_provider_model("ollama", "test")
        pricing = ModelPricing.from_per_million(0.0, 0.0)
        c = LLMConfig(
            model="test",
            api_key="key",
            base_url="http://localhost:8080",
            temperature=0.5,
            streaming=False,
            model_kwargs={"top_p": 0.9},
            max_context_tokens=128000,
            supports_vision=True,
            supports_video=True,
            model_identity=identity,
            model_pricing=pricing,
            window_source="declared",
        )
        assert c.base_url == "http://localhost:8080"
        assert c.temperature == 0.5
        assert c.streaming is False
        assert c.model_kwargs == {"top_p": 0.9}
        assert c.max_context_tokens == 128000
        assert c.supports_vision is True
        assert c.supports_video is True
        assert c.model_identity == identity
        assert c.model_pricing == pricing
        meta = c.to_resolved_metadata()
        assert meta == ResolvedModelMetadata(
            identity=identity,
            max_context_tokens=128000,
            window_source="declared",
            pricing=pricing,
        )

    def test_frozen_immutability(self) -> None:
        c = LLMConfig(model="gpt-4", api_key="key")
        with pytest.raises(ValidationError):
            c.model = "other"  # type: ignore[misc]

    def test_model_required(self) -> None:
        with pytest.raises(ValidationError):
            LLMConfig(model="", api_key="key")

    def test_api_key_required(self) -> None:
        with pytest.raises(ValidationError):
            LLMConfig(model="gpt-4", api_key="")

    def test_from_env_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MYRM_MODEL_NAME", "gpt-4o")
        monkeypatch.setenv("MYRM_API_KEY", "sk-test-123")
        monkeypatch.setenv("MYRM_BASE_URL", "https://api.example.com")
        monkeypatch.setenv("MYRM_TEMPERATURE", "0.7")
        monkeypatch.setenv("MYRM_STREAMING", "false")
        monkeypatch.setenv("MYRM_MAX_CONTEXT_TOKENS", "64000")

        c = LLMConfig.from_env()
        assert c.model == "gpt-4o"
        assert c.api_key == "sk-test-123"
        assert c.base_url == "https://api.example.com"
        assert c.temperature == 0.7
        assert c.streaming is False
        assert c.max_context_tokens == 64000

    def test_from_env_minimal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MYRM_MODEL_NAME", "claude-3")
        monkeypatch.setenv("MYRM_API_KEY", "sk-abc")

        c = LLMConfig.from_env()
        assert c.model == "claude-3"
        assert c.streaming is True

    def test_from_env_missing_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("MYRM_MODEL_NAME", raising=False)
        monkeypatch.setenv("MYRM_API_KEY", "key")

        with pytest.raises(ValueError, match="MYRM_MODEL_NAME"):
            LLMConfig.from_env()

    def test_from_env_missing_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MYRM_MODEL_NAME", "gpt-4")
        monkeypatch.delenv("MYRM_API_KEY", raising=False)

        with pytest.raises(ValueError, match="MYRM_API_KEY"):
            LLMConfig.from_env()

    def test_hashable(self) -> None:
        c = LLMConfig(model="gpt-4", api_key="key")
        s = {c}
        assert c in s


class TestLLMConfigValidators:
    """Tests for field validators: _strip_whitespace and _normalize_base_url."""

    def test_model_strip_whitespace(self) -> None:
        c = LLMConfig(model="  gpt-4  ", api_key="key")
        assert c.model == "gpt-4"

    def test_api_key_strip_whitespace(self) -> None:
        c = LLMConfig(model="gpt-4", api_key="  sk-abc123  ")
        assert c.api_key == "sk-abc123"

    def test_base_url_strip_trailing_slash(self) -> None:
        c = LLMConfig(model="m", api_key="k", base_url="https://api.openai.com/v1/")
        assert c.base_url == "https://api.openai.com/v1"

    def test_base_url_strip_multiple_trailing_slashes(self) -> None:
        c = LLMConfig(model="m", api_key="k", base_url="https://api.example.com///")
        assert c.base_url == "https://api.example.com"

    def test_base_url_strip_whitespace_and_slash(self) -> None:
        c = LLMConfig(model="m", api_key="k", base_url="  https://api.example.com/  ")
        assert c.base_url == "https://api.example.com"

    def test_base_url_empty_string_becomes_none(self) -> None:
        c = LLMConfig(model="m", api_key="k", base_url="")
        assert c.base_url is None

    def test_base_url_whitespace_only_becomes_none(self) -> None:
        c = LLMConfig(model="m", api_key="k", base_url="   ")
        assert c.base_url is None

    def test_base_url_single_slash_becomes_none(self) -> None:
        c = LLMConfig(model="m", api_key="k", base_url="/")
        assert c.base_url is None

    def test_base_url_none_stays_none(self) -> None:
        c = LLMConfig(model="m", api_key="k", base_url=None)
        assert c.base_url is None

    def test_model_whitespace_only_fails_min_length(self) -> None:
        with pytest.raises(ValidationError):
            LLMConfig(model="   ", api_key="key")

    def test_api_key_whitespace_only_fails_min_length(self) -> None:
        with pytest.raises(ValidationError):
            LLMConfig(model="gpt-4", api_key="   ")


class TestReExportTypeIdentity:
    """Verify that core.config types and agent.config re-exports are identical objects."""

    def test_llm_config_identity(self) -> None:
        from myrm_agent_harness.agent.config.llm import LLMConfig as AgentLLMConfig

        assert LLMConfig is AgentLLMConfig

    def test_model_identity_and_pricing_reexports(self) -> None:
        from myrm_agent_harness.agent.config.llm import (
            ModelIdentity as AgentModelIdentity,
        )
        from myrm_agent_harness.agent.config.llm import (
            ModelPricing as AgentModelPricing,
        )
        from myrm_agent_harness.agent.config.llm import (
            ResolvedModelMetadata as AgentResolvedModelMetadata,
        )
        from myrm_agent_harness.core.config import (
            LLMConfig as PkgLLMConfig,
        )
        from myrm_agent_harness.core.config import (
            ModelIdentity as PkgModelIdentity,
        )
        from myrm_agent_harness.core.config import (
            ModelPricing as PkgModelPricing,
        )
        from myrm_agent_harness.core.config import (
            ResolvedModelMetadata as PkgResolvedModelMetadata,
        )

        assert LLMConfig is PkgLLMConfig
        assert ModelIdentity is AgentModelIdentity is PkgModelIdentity
        assert ModelPricing is AgentModelPricing is PkgModelPricing
        assert ResolvedModelMetadata is AgentResolvedModelMetadata is PkgResolvedModelMetadata

    def test_isinstance_cross_module(self) -> None:
        from myrm_agent_harness.agent.config.llm import LLMConfig as AgentLLMConfig

        c = LLMConfig(model="gpt-4", api_key="key")
        assert isinstance(c, AgentLLMConfig)

        c2 = AgentLLMConfig(model="gpt-4", api_key="key2")
        assert isinstance(c2, LLMConfig)
