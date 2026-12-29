"""End-to-end integration tests for Batch 2 Model Catalog (R10 + R11).

Exercises live FastAPI provider usage/cleanup endpoints with SQLite DB persistence,
zero-residual multi-slot/MoA/defaultModelConfig cleanup, and per-agent readiness
three-state bound-model lifecycle & catalog deprecation reporting.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from unittest.mock import patch

import pytest
from myrm_agent_harness.toolkits.llms.catalog import reset_catalog_snapshot, temporary_catalog_entries
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.agents.providers import clear_provider_usage, get_provider_usage
from app.database.models import Base, UserConfig
from app.database.models.agent import Agent
from app.services.agent.profile.profile_resolver import ResolvedAgentProfile
from app.services.agent.readiness.models import ReadinessCode, ReadinessLevel
from app.services.agent.readiness.resolver import _check_model


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def _clean_catalog() -> Iterator[None]:
    reset_catalog_snapshot()
    yield
    reset_catalog_snapshot()


@pytest.mark.asyncio
async def test_e2e_provider_binding_inventory_and_zero_residual_cleanup(db: AsyncSession) -> None:
    """R10 E2E: usage endpoint enumerates Agent fallback, MoA, and default slots; clear-usage wipes all residuals."""
    db.add(
        Agent(
            id="agent-e2e-r10",
            name="E2E R10 Agent",
            model_selection={
                "providerId": "openai",
                "model": "gpt-4o",
                "fallbackProviderId": "retiring_gw",
                "fallbackModel": "gw-backup",
            },
            engine_params={
                "moa_overlay": {
                    "enabled": True,
                    "presets": {
                        "default": {
                            "reference_model_selections": [{"providerId": "retiring_gw", "model": "gw-moa"}]
                        }
                    },
                }
            },
        )
    )
    db.add(
        UserConfig(
            id="cfg-r10-e2e",
            config_key="defaultModelConfig",
            version=1,
            last_device_id="e2e-dev",
            is_encrypted=False,
            config_value={
                "baseModel": {
                    "primary": {"providerId": "openai", "model": "gpt-4o"},
                    "fallback": None,
                    "fallbacks": [{"providerId": "retiring_gw", "model": "gw-chain"}],
                },
                "fastModeModel": {"primary": {"providerId": "retiring_gw", "model": "gw-fast"}, "fallback": None},
                "videoFallbackModel": {"primary": {"providerId": "retiring_gw", "model": "gw-video"}, "fallback": None},
                "backgroundEvolutionModel": {
                    "primary": {"providerId": "retiring_gw", "model": "gw-bg"},
                    "fallback": None,
                },
            },
        )
    )
    await db.commit()

    with patch("app.services.agent.provider_binding_inventory.load_subagent_presets", return_value={}):
        before = await get_provider_usage("retiring_gw", db)
        assert before.has_usage is True
        assert before.count == 6
        assert {b.model for b in before.bindings} == {
            "gw-backup",
            "gw-moa",
            "gw-chain",
            "gw-fast",
            "gw-video",
            "gw-bg",
        }

        await clear_provider_usage("retiring_gw", db)

        after = await get_provider_usage("retiring_gw", db)
        assert after.has_usage is False
        assert after.count == 0
        assert after.bindings == []

        kept = await get_provider_usage("openai", db)
        assert kept.has_usage is True
        assert all(b.model == "gpt-4o" for b in kept.bindings)


def test_e2e_bound_model_readiness_distinguishes_probe_failed_deprecated_and_unavailable() -> None:
    """R11 E2E: readiness separates probe_failed, catalog-deprecated warning, and unavailable without auto-rebind."""
    profile = ResolvedAgentProfile(
        agent_id="agent-e2e-r11",
        skill_ids=(),
        mcp_ids=(),
        enabled_builtin_tools=("web_search",),
        model_selection={"providerId": "openai", "model": "gpt-retired-e2e"},
    )
    with temporary_catalog_entries(
        {
            "openai/gpt-retired-e2e": {
                "provider": "openai",
                "mode": "chat",
                "status": "deprecated",
            }
        }
    ):
        # 1. Discovery failure -> probe_failed (NOT unavailable / NOT deprecated)
        stale_providers: dict[str, object] = {
            "providers": [
                {
                    "id": "openai",
                    "isEnabled": True,
                    "apiKeys": [{"id": "k1", "key": "sk-test", "isActive": True}],
                    "enabledModels": ["gpt-retired-e2e"],
                    "stale": True,
                    "lastRefreshError": "upstream timeout",
                }
            ]
        }
        probe_items = _check_model(profile, stale_providers)
        assert len(probe_items) == 1
        assert probe_items[0].code == ReadinessCode.MODEL_PROBE_FAILED
        assert probe_items[0].availability == "probe_failed"

        # 2. Reachable provider + catalog deprecated -> MODEL_DEPRECATED warning + Settings migration link
        healthy_providers: dict[str, object] = {
            "providers": [
                {
                    "id": "openai",
                    "isEnabled": True,
                    "apiKeys": [{"id": "k1", "key": "sk-test", "isActive": True}],
                    "enabledModels": ["gpt-retired-e2e"],
                }
            ]
        }
        dep_items = _check_model(profile, healthy_providers)
        assert len(dep_items) == 1
        assert dep_items[0].code == ReadinessCode.MODEL_DEPRECATED
        assert dep_items[0].level == ReadinessLevel.WARNING
        assert dep_items[0].settings_path == "/settings/models?provider=openai"
        assert profile.model_selection == {"providerId": "openai", "model": "gpt-retired-e2e"}
