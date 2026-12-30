"""Tests for pricing_override passthrough in DW preflight and subagent _delegate_budget (R4)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from myrm_agent_harness.agent.dynamic_workflow.preflight import _estimate_llm_query_cost
from myrm_agent_harness.agent.meta_tools.spawn_subagent._delegate_batch import TaskRequest
from myrm_agent_harness.agent.meta_tools.spawn_subagent._delegate_budget import _estimate_batch_cost
from myrm_agent_harness.agent.sub_agents.types import SubagentConfig
from myrm_agent_harness.core.config.model_identity import ModelIdentity, ModelPricing, ResolvedModelMetadata
from myrm_agent_harness.utils.token_economics.cost_engine import compute_cost_by_tokens


class _StubCatalog:
    def __init__(self, configs: dict[str, SubagentConfig]) -> None:
        self._configs = configs

    async def resolve(self, type_id: str) -> SubagentConfig | None:
        return self._configs.get(type_id)

    async def list_available(self) -> list[str]:
        return list(self._configs)


def test_preflight_llm_query_cost_uses_parent_pricing_override_and_allows_zero_zero() -> None:
    # Unlisted custom model with $0/$0 override is known with $0.00 cost.
    free_parent = SimpleNamespace(
        llm=SimpleNamespace(
            model_name="ollama/qwen3:8b",
            resolved_metadata=ResolvedModelMetadata(
                identity=ModelIdentity.from_provider_model("ollama", "qwen3:8b"),
                pricing=ModelPricing.from_per_million(0.0, 0.0),
            ),
        )
    )
    total_free, status_free = _estimate_llm_query_cost(free_parent, single_calls=2, batched_calls=1)  # type: ignore[arg-type]
    assert total_free == 0.0
    assert status_free == "actual"

    # Custom pricing override on an existing official model does not mutate official catalog pricing.
    official_before = compute_cost_by_tokens("openai/gpt-4o", 1_000, 1_000).usd
    priced_parent = SimpleNamespace(
        llm=SimpleNamespace(
            model_name="openai/gpt-4o",
            resolved_metadata=ResolvedModelMetadata(
                identity=ModelIdentity.from_provider_model("my_proxy", "gpt-4o"),
                pricing=ModelPricing.from_per_million(50.0, 100.0),
            ),
        )
    )
    total_custom, _ = _estimate_llm_query_cost(priced_parent, single_calls=1, batched_calls=0)  # type: ignore[arg-type]
    expected_single = (800 * 50.0 + 200 * 100.0) / 1_000_000
    assert total_custom == pytest.approx(expected_single)
    assert compute_cost_by_tokens("openai/gpt-4o", 1_000, 1_000).usd == pytest.approx(official_before)


async def test_delegate_batch_cost_inherits_parent_pricing_only_when_inheriting_parent_model() -> None:
    parent_pricing = ModelPricing.from_per_million(10.0, 20.0)
    child_pricing = ModelPricing.from_per_million(1.0, 2.0)

    parent_agent = SimpleNamespace(
        llm=SimpleNamespace(
            model_name="custom_proxy/private-model",
            resolved_metadata=ResolvedModelMetadata(
                identity=ModelIdentity.from_provider_model("custom_proxy", "private-model"),
                pricing=parent_pricing,
            ),
        ),
        token_tracker=None,
        budget_checker=None,
    )

    catalog = _StubCatalog(
        {
            "inheriting_worker": SubagentConfig(
                system_prompt="work",
                model=None,
                budget_tokens=1_000,
            ),
            "custom_child_priced": SubagentConfig(
                system_prompt="work",
                model="custom_proxy/child-model",
                pricing_override=child_pricing,
                budget_tokens=1_000,
            ),
            "custom_child_unpriced": SubagentConfig(
                system_prompt="work",
                model="custom_proxy/unpriced-child-model",
                pricing_override=None,
                budget_tokens=1_000,
            ),
        }
    )

    # 1) Inheriting parent model -> uses parent's pricing_override
    est_inherit = await _estimate_batch_cost(
        parent_agent=parent_agent,  # type: ignore[arg-type]
        catalog=catalog,
        tasks=[TaskRequest(agent_type="inheriting_worker", objective="abcd" * 50)],
    )
    assert est_inherit.status == "admitted"
    assert est_inherit.estimated_cost_usd is not None
    assert est_inherit.estimated_cost_usd > 0.0

    # 2) Child specifies its own model + pre-resolved pricing_override -> uses child's pricing, not parent's
    est_child = await _estimate_batch_cost(
        parent_agent=parent_agent,  # type: ignore[arg-type]
        catalog=catalog,
        tasks=[TaskRequest(agent_type="custom_child_priced", objective="abcd" * 50)],
    )
    assert est_child.status == "admitted"
    assert est_child.estimated_cost_usd is not None
    assert est_child.estimated_cost_usd < est_inherit.estimated_cost_usd

    # 3) Child specifies distinct unpriced model without pricing_override -> must NOT borrow parent's pricing
    est_unpriced = await _estimate_batch_cost(
        parent_agent=parent_agent,  # type: ignore[arg-type]
        catalog=catalog,
        tasks=[TaskRequest(agent_type="custom_child_unpriced", objective="abcd" * 50)],
    )
    assert est_unpriced.status == "unavailable"
    assert est_unpriced.reason == "model_cost_unavailable"
