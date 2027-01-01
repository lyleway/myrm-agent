"""Call-scoped custom pricing resolution, multi-provider isolation, $0 billing, and tiered-pricing preservation.

[INPUT]
- myrm_agent_harness.api.config::ModelIdentity, ModelPricing
- myrm_agent_harness.toolkits.llms.catalog::cost_per_token, store
- myrm_agent_harness.utils.token_economics.cost_engine::CostStatus, compute_cost_by_tokens
- app.core.channel_bridge.model_resolver::enrich_model_pricing, resolve_custom_model_pricing

[OUTPUT]
- Verifies custom pricing never mutates the process-global catalog snapshot.
- Verifies two providers with the same raw model receive isolated call-scoped ModelPricing (including $0/$0).
- Verifies auto-imported ``source='api'`` flat rates never clobber built-in catalog tiered_pricing.
- Verifies explicit ``source='user'`` rates override only that caller's ModelConfig while leaving catalog tiers intact.

[POS]
Server unit test covering call-scoped custom pricing isolation and catalog tiered-pricing preservation.
"""

from __future__ import annotations

import pytest
from myrm_agent_harness.api.config import ModelIdentity
from myrm_agent_harness.toolkits.llms.catalog import cost_per_token, store
from myrm_agent_harness.utils.token_economics.cost_engine import CostStatus, compute_cost_by_tokens

from app.core.channel_bridge.model_resolver import enrich_model_pricing, resolve_custom_model_pricing
from app.core.types import ModelConfig


@pytest.fixture(autouse=True)
def _isolated_catalog_registrations(monkeypatch: pytest.MonkeyPatch) -> None:
    """Confirm no test mutates process-global catalog registrations."""
    store.reset_catalog_snapshot()


def test_call_scoped_pricing_isolates_providers_and_leaves_global_catalog_clean() -> None:
    providers_dict: dict[str, object] = {
        "customModelInfo": {
            "proxy_a/shared-model": {
                "source": "user",
                "input_cost_per_million": 1.5,
                "output_cost_per_million": 4.5,
                "cache_read_cost_per_million": 0.5,
                "cache_write_cost_per_million": 2.0,
            },
            "proxy_b/shared-model": {
                "source": "user",
                "input_cost_per_million": 9.0,
                "output_cost_per_million": 27.0,
            },
            "local_free/shared-model": {
                "source": "user",
                "input_cost_per_million": 0,
                "output_cost_per_million": 0,
            },
        },
    }

    pricing_a = resolve_custom_model_pricing(
        "openai/shared-model",
        providers_dict,
        identity=ModelIdentity.from_provider_model("proxy_a", "shared-model"),
    )
    pricing_b = resolve_custom_model_pricing(
        "openai/shared-model",
        providers_dict,
        identity=ModelIdentity.from_provider_model("proxy_b", "shared-model"),
    )
    pricing_free = resolve_custom_model_pricing(
        "openai/shared-model",
        providers_dict,
        identity=ModelIdentity.from_provider_model("local_free", "shared-model"),
    )
    pricing_other = resolve_custom_model_pricing(
        "openai/shared-model",
        providers_dict,
        identity=ModelIdentity.from_provider_model("proxy_other", "shared-model"),
    )

    assert pricing_a is not None
    assert pricing_a.input_cost_per_token == pytest.approx(1.5 / 1_000_000)
    assert pricing_a.output_cost_per_token == pytest.approx(4.5 / 1_000_000)
    assert pricing_a.cache_read_input_token_cost == pytest.approx(0.5 / 1_000_000)
    assert pricing_a.cache_creation_input_token_cost == pytest.approx(2.0 / 1_000_000)

    assert pricing_b is not None
    assert pricing_b.input_cost_per_token == pytest.approx(9.0 / 1_000_000)
    assert pricing_b.cache_read_input_token_cost is None

    assert pricing_free is not None
    assert pricing_free.input_cost_per_token == 0.0
    assert pricing_free.output_cost_per_token == 0.0
    free_bill = compute_cost_by_tokens(
        "local_free/shared-model", 10_000, 1_000, pricing_override=pricing_free
    )
    assert free_bill.status == CostStatus.ACTUAL
    assert free_bill.usd == 0.0

    assert pricing_other is None
    assert store.get_catalog_snapshot().source == 'bundled'


def test_auto_imported_api_flat_price_preserves_catalog_tiered_pricing() -> None:
    """Auto-imported ``source='api'`` flat rates must not overwrite catalog tiered_pricing."""
    providers_dict: dict[str, object] = {
        "customModelInfo": {
            "dashscope/qwen3-max": {
                "source": "api",
                "input_cost_per_million": 1.2,
                "output_cost_per_million": 6.0,
            }
        }
    }
    identity = ModelIdentity.from_provider_model("dashscope", "qwen3-max")
    assert resolve_custom_model_pricing("dashscope/qwen3-max", providers_dict, identity=identity) is None

    # Catalog tiered_pricing remains untouched and bills long prompts at the higher tier.
    long_prompt = compute_cost_by_tokens("dashscope/qwen3-max", 130_000, 1_000)
    assert long_prompt.status == CostStatus.ACTUAL
    assert long_prompt.usd == pytest.approx(0.405)


def test_explicit_user_price_applies_only_to_caller_and_keeps_catalog_tiers_for_others() -> None:
    providers_dict: dict[str, object] = {
        "customModelInfo": {
            "dashscope/qwen3-max": {
                "source": "user",
                "input_cost_per_million": 5.0,
                "output_cost_per_million": 10.0,
            }
        }
    }
    cfg = ModelConfig(
        model="dashscope/qwen3-max",
        api_key="sk-test",
        model_identity=ModelIdentity.from_provider_model("dashscope", "qwen3-max"),
    )
    enriched = enrich_model_pricing(cfg, providers_dict)
    assert enriched.model_pricing is not None
    assert enriched.model_pricing.input_cost_per_token == pytest.approx(5.0 / 1_000_000)

    # Global catalog was never mutated: another caller without override still gets vendor tiered pricing.
    assert store.get_catalog_snapshot().source == 'bundled'
    assert sum(cost_per_token("dashscope/qwen3-max", 130_000, 1_000) or ()) == pytest.approx(0.405)


def test_enrich_model_pricing_returns_lightweight_stub_untouched() -> None:
    """Lightweight config stubs (e.g. SimpleNamespace without model_pricing/model_copy) pass through safely."""
    from types import SimpleNamespace

    stub = SimpleNamespace(model="stub")
    assert enrich_model_pricing(stub, {}) is stub  # type: ignore[arg-type]
    assert (
        enrich_model_pricing(
            stub,  # type: ignore[arg-type]
            {"customModelInfo": {"stub": {"source": "user", "input_cost_per_million": 1.0, "output_cost_per_million": 2.0}}},
        )
        is stub
    )
