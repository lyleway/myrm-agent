"""Tests for artifact app ai_proxy custom pricing, $0/$0 free models, and isolation (R4)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, BaseMessage
from myrm_agent_harness.api.config import ModelIdentity, ModelPricing, ResolvedModelMetadata
from myrm_agent_harness.utils.token_economics.cost_engine import compute_cost_by_tokens
from myrm_agent_harness.utils.token_economics.multidim_budget import BudgetDimension, MultidimensionalBudgetGuard
from myrm_agent_harness.utils.token_economics.tracker import record_token_usage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database.models import Base
from app.services.artifact_apps import ai_proxy, ai_usage
from app.services.artifact_apps.ai_proxy import AiRejected, AiRequest, run_ai
from app.services.budget.budget_day import budget_day_start_utc

_REQUEST = AiRequest(prompt="Summarize this note.", system=None, max_tokens=256)


class _StubModel:
    def __init__(
        self,
        *,
        model_name: str,
        resolved_metadata: ResolvedModelMetadata | None = None,
        reported_cost_usd: float = 0.0,
    ) -> None:
        self.model_name = model_name
        self.custom_llm_provider = None
        self.resolved_metadata = resolved_metadata
        self._reported_cost_usd = reported_cost_usd
        self.seen: list[tuple[list[BaseMessage], int]] = []

    async def ainvoke(self, input: list[BaseMessage], *, max_tokens: int) -> AIMessage:
        self.seen.append((input, max_tokens))
        record_token_usage(
            {"prompt_tokens": 20, "completion_tokens": 5},
            cost_usd=self._reported_cost_usd,
            cost_status="actual",
        )
        return AIMessage(content="OK")


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[MultidimensionalBudgetGuard]:
    daily = MultidimensionalBudgetGuard(daily=BudgetDimension(limit_usd=10.0))
    monkeypatch.setattr(ai_proxy, "should_block_execution", AsyncMock(return_value=False))
    monkeypatch.setattr(ai_proxy, "get_budget_guard", AsyncMock(return_value=daily))
    monkeypatch.setattr(ai_proxy, "get_budget_guard_sync", lambda: daily)
    yield daily


async def test_free_zero_zero_pricing_is_admitted_and_charged_zero(
    db: AsyncSession,
    guard: MultidimensionalBudgetGuard,
) -> None:
    meta = ResolvedModelMetadata(
        identity=ModelIdentity.from_provider_model("ollama", "qwen3:8b"),
        pricing=ModelPricing.from_per_million(0.0, 0.0),
    )
    model = _StubModel(model_name="ollama/qwen3:8b", resolved_metadata=meta, reported_cost_usd=0.0)

    result = await run_ai(db, "app-free", _REQUEST, model)

    assert result.text == "OK"
    assert result.cost_usd == 0.0
    assert len(model.seen) == 1
    assert await ai_usage.spent_since(db, budget_day_start_utc(), "app-free") == 0.0


async def test_custom_pricing_override_applies_without_polluting_official_model(
    db: AsyncSession,
    guard: MultidimensionalBudgetGuard,
) -> None:
    baseline_official = compute_cost_by_tokens("openai/gpt-4o", 1_000, 1_000)
    assert baseline_official.is_known

    # Custom proxy overrides gpt-4o at $100/$200 per million tokens -> much higher upper bound.
    custom_pricing = ModelPricing.from_per_million(100.0, 200.0)
    meta = ResolvedModelMetadata(
        identity=ModelIdentity.from_provider_model("my_proxy", "gpt-4o"),
        pricing=custom_pricing,
    )
    model = _StubModel(model_name="openai/gpt-4o", resolved_metadata=meta, reported_cost_usd=0.025)

    reserved = ai_proxy._upper_bound_cost(model, _REQUEST)
    prompt_tokens = len(_REQUEST.prompt.encode()) + ai_proxy._FRAMING_TOKENS
    expected = prompt_tokens * (100.0 / 1_000_000) + _REQUEST.max_tokens * (200.0 / 1_000_000)
    assert reserved == pytest.approx(expected)

    result = await run_ai(db, "app-custom", _REQUEST, model)
    assert result.text == "OK"
    assert result.cost_usd == pytest.approx(0.025)

    # Official catalog pricing for openai/gpt-4o remains untouched.
    after_official = compute_cost_by_tokens("openai/gpt-4o", 1_000, 1_000)
    assert after_official.usd == pytest.approx(baseline_official.usd)


async def test_unknown_unpriced_model_without_override_is_still_rejected(
    db: AsyncSession,
    guard: MultidimensionalBudgetGuard,
) -> None:
    model = _StubModel(model_name="custom_gateway/unlisted-unpriced-model")

    with pytest.raises(AiRejected) as exc_info:
        await run_ai(db, "app-unpriced", _REQUEST, model)

    assert exc_info.value.code == "unavailable"
    assert model.seen == []
