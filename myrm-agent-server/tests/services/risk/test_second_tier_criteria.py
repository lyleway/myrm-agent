"""Tests for second-tier criteria candidates and baseline quantification (evidence-first)."""

from __future__ import annotations

import pytest

from app.services.risk.second_tier_criteria import (
    SECOND_TIER_CATEGORIES,
    TierCriteriaCandidate,
    evaluate_criteria,
    quantify_baseline,
)


class TestTierCandidates:
    def test_two_categories_defined(self) -> None:
        assert len(SECOND_TIER_CATEGORIES) == 2
        names = {c.name for c in SECOND_TIER_CATEGORIES}
        assert "health_diagnosis" in names
        assert "personal_finance_details" in names

    def test_each_has_false_positive_example(self) -> None:
        """Every candidate must document a known false positive — the evidence-first discipline."""
        for c in SECOND_TIER_CATEGORIES:
            assert c.false_positive_example, f"{c.name} missing false positive example"
            assert len(c.false_positive_example) > 20  # not a stub


class TestEvaluateCriteria:
    def _candidate(self) -> TierCriteriaCandidate:
        return SECOND_TIER_CATEGORIES[0]

    def test_passes_when_no_false_positive(self) -> None:
        assert evaluate_criteria(self._candidate(), ["this is about cooking recipes"]) is True

    def test_fails_on_false_positive(self) -> None:
        """The pattern hint 'diagnosed with' matches a research summary — evidence gate fails."""
        assert evaluate_criteria(self._candidate(), ["she was diagnosed with flu last week"]) is False


class TestQuantifyBaseline:
    def test_empty_data(self) -> None:
        result = quantify_baseline(outbound_messages=[], risk_matches=[])
        assert result["total_outbound"] == 0.0
        assert result["false_block_rate"] == 0.0

    def test_counts_matches(self) -> None:
        result = quantify_baseline(
            outbound_messages=["hello world", "my salary is 50000", "random text"],
            risk_matches=["credential: api_key in url", "credential: token in header"],
        )
        assert result["total_outbound"] == 3.0
        assert result["credential_matches"] == 2.0
        assert result["second_tier_matches"] >= 1.0  # 'salary' appears
        assert 0 < result["false_block_rate"] < 1  # non-trivial rate

    def test_no_second_tier_in_clean_data(self) -> None:
        result = quantify_baseline(
            outbound_messages=["meeting at 3pm", "project update attached"],
            risk_matches=["credential: token"],
        )
        assert result["second_tier_matches"] == 0.0
        assert result["false_block_rate"] == 0.0


class TestSecondTierRiskRouterWiring:
    @pytest.mark.asyncio
    async def test_risk_router_exposes_criteria_and_baseline_readonly(self) -> None:
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

        from app.api.risk.router import router as risk_router
        from app.database.connection import get_db
        from app.database.models.base import Base
        from app.database.models.outbound_action_ledger import OutboundActionLedgerModel

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async with maker() as db:
            db.add(
                OutboundActionLedgerModel(
                    id="ledger-1",
                    channel="slack",
                    target="#general",
                    content_summary="my salary is 50000",
                    content_hash="a" * 64,
                    outcome="delivered",
                )
            )
            await db.commit()

        async def _override_db():
            async with maker() as s:
                yield s

        app = FastAPI()
        app.include_router(risk_router, prefix="/risk")
        app.dependency_overrides[get_db] = _override_db

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/risk/second-tier/criteria")
            assert resp.status_code == 200
            data = resp.json()["data"]
            assert data["default_enforced"] is False
            assert len(data["criteria"]) == 2
            assert data["baseline"]["second_tier_matches"] >= 1.0

            eval_resp = await client.post(
                "/risk/second-tier/evaluate",
                json={"outbound_messages": ["hello world"], "risk_matches": []},
            )
            assert eval_resp.status_code == 200
            eval_data = eval_resp.json()["data"]
            assert eval_data["default_enforced"] is False
            assert all(item["evidence_gate_passed"] is True for item in eval_data["evaluations"])

        await engine.dispose()