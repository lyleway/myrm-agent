"""Tests for R10 Server full provider binding inventory and zero-residual provider cleanup."""

from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from myrm_agent_harness.agent.sub_agents.types import SubagentConfig
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.agents.providers import clear_provider_usage, get_provider_usage
from app.database.models import Base, UserConfig
from app.database.models.agent import Agent
from app.services.agent.provider_binding_inventory import (
    ProviderBindingItem,
    collect_provider_bindings,
)


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_binding_inventory_enumerates_all_agent_moa_subagent_default_slots_and_clears_zero_residual(
    db: AsyncSession,
) -> None:
    target = "acme_gw"
    other = "openai"

    agent_primary = Agent(
        id="agent-primary",
        name="Primary Agent",
        model_selection={
            "providerId": target,
            "model": "acme-flagship",
            "fallbackProviderId": other,
            "fallbackModel": "gpt-4o",
        },
        model_config={"model": "acme-flagship"},
    )
    agent_secondary = Agent(
        id="agent-secondary",
        name="Fallback & MoA Agent",
        model_selection={
            "providerId": other,
            "model": "gpt-4o",
            "fallbackProviderId": target,
            "fallbackModel": "acme-backup",
            "safetyFallbackProviderId": target,
            "safetyFallbackModel": "acme-safe",
            "lightProviderId": target,
            "lightModel": "acme-light",
            "reasoningProviderId": target,
            "reasoningModel": "acme-reason",
        },
        engine_params={
            "moa_overlay": {
                "enabled": True,
                "presets": {
                    "review": {
                        "reference_model_selections": [
                            {"providerId": target, "model": "acme-moa-review"},
                            {"providerId": other, "model": "gpt-4o-mini"},
                        ]
                    }
                },
                "reference_model_selections": [
                    {"providerId": target, "model": "acme-moa-top"},
                ],
            }
        },
    )
    default_cfg = UserConfig(
        id="cfg-default-model",
        config_key="defaultModelConfig",
        version=1,
        last_device_id="test-dev",
        is_encrypted=False,
        config_value={
            "baseModel": {
                "primary": {"providerId": other, "model": "gpt-4o"},
                "fallback": {"providerId": target, "model": "acme-base-fb"},
                "fallbacks": [
                    {"providerId": target, "model": "acme-chain-1"},
                    {"providerId": other, "model": "gpt-4o-mini"},
                ],
            },
            "liteModel": {"primary": None, "fallback": None},
            "fastModeModel": {"primary": {"providerId": target, "model": "acme-fast"}, "fallback": None},
            "visionFallbackModel": {
                "primary": {"providerId": other, "model": "gpt-4o"},
                "fallback": None,
                "fallbacks": [{"providerId": target, "model": "acme-vis-chain"}],
            },
            "videoFallbackModel": {"primary": {"providerId": target, "model": "acme-video"}, "fallback": None},
            "codeModel": {"primary": {"providerId": target, "model": "acme-code"}, "fallback": None},
            "longDocModel": {"primary": None, "fallback": {"providerId": target, "model": "acme-doc-fb"}},
            "backgroundEvolutionModel": {"primary": {"providerId": target, "model": "acme-bg"}, "fallback": None},
            "routingConfig": {
                "enabled": True,
                "lightModel": {"primary": {"providerId": target, "model": "acme-rlight"}, "fallback": None},
                "reasoningModel": {
                    "primary": None,
                    "fallback": {"providerId": target, "model": "acme-rreason"},
                },
            },
        },
    )
    db.add_all([agent_primary, agent_secondary, default_cfg])
    await db.commit()

    fake_presets = {
        "custom-reviewer": SubagentConfig(
            display_name="custom-reviewer",
            description="Review specialist",
            model=f"{target}/acme-subagent",
            system_prompt="Review carefully.",
        )
    }

    with patch("app.services.agent.provider_binding_inventory.load_subagent_presets", return_value=fake_presets):
        usage = await get_provider_usage(target, db)

    assert usage.has_usage is True
    binding_types = {b.binding_type for b in usage.bindings}
    assert {
        "agent_primary",
        "agent_fallback",
        "agent_safety_fallback",
        "agent_routing_light",
        "agent_routing_reasoning",
        "agent_moa_preset",
        "subagent_preset",
        "default_model_slot",
    }.issubset(binding_types)

    default_slot_ids = {b.binding_id for b in usage.bindings if b.binding_type == "default_model_slot"}
    assert "baseModel.fallback" in default_slot_ids
    assert "baseModel.fallbacks[0]" in default_slot_ids
    assert "fastModeModel.primary" in default_slot_ids
    assert "visionFallbackModel.fallbacks[0]" in default_slot_ids
    assert "videoFallbackModel.primary" in default_slot_ids
    assert "codeModel.primary" in default_slot_ids
    assert "longDocModel.fallback" in default_slot_ids
    assert "backgroundEvolutionModel.primary" in default_slot_ids
    assert "routingConfig.lightModel.primary" in default_slot_ids
    assert "routingConfig.reasoningModel.fallback" in default_slot_ids
    assert all(b.deep_link.startswith("/settings/") for b in usage.bindings)

    # Clear usage and confirm zero persisted residual for target, while preserving unrelated `openai` bindings.
    await clear_provider_usage(target, db)

    with patch("app.services.agent.provider_binding_inventory.load_subagent_presets", return_value={}):
        after_target = await get_provider_usage(target, db)
        after_other = await get_provider_usage(other, db)

    assert after_target.has_usage is False
    assert after_target.count == 0
    assert after_target.bindings == []

    # Unrelated provider bindings remain intact and were never silently reassigned to cleared slots.
    other_models = {(b.binding_type, b.model) for b in after_other.bindings}
    assert ("agent_primary", "gpt-4o") in other_models
    assert ("agent_moa_preset", "gpt-4o-mini") in other_models
    assert ("default_model_slot", "gpt-4o") in other_models
    assert ("default_model_slot", "gpt-4o-mini") in other_models


@pytest.mark.asyncio
async def test_binding_inventory_supports_cron_extension_collector_hook(db: AsyncSession) -> None:
    async def _fake_cron_collector(_db: AsyncSession, provider_id: str | None) -> list[ProviderBindingItem]:
        if provider_id not in (None, "openai"):
            return []
        return [
            ProviderBindingItem(
                binding_type="cron_job",
                binding_id="cron:daily-brief",
                label="Daily Brief",
                provider_id="openai",
                model="gpt-5-mini",
                deep_link="/settings/agents",
            )
        ]

    with patch("app.services.agent.provider_binding_inventory.load_subagent_presets", return_value={}):
        items = await collect_provider_bindings(db, provider_id="openai", extra_collectors=(_fake_cron_collector,))

    assert len(items) == 1
    assert items[0].binding_type == "cron_job"
    assert items[0].binding_id == "cron:daily-brief"


@pytest.mark.asyncio
async def test_binding_inventory_handles_providers_bundle_json_and_encrypted_user_configs(
    db: AsyncSession,
) -> None:
    import json

    from app.api.agents.providers import (
        BatchMigratePreviewResponse,
        BatchMigrateRequest,
        BatchMigrateResponse,
        batch_migrate_provider,
    )

    # Providers bundle fallback when split `defaultModelConfig` row is absent (JSON-encoded string + encrypted row).
    bundle_payload = {
        "defaultModelConfig": {
            "baseModel": {
                "primary": {"providerId": "bundle_gw", "model": "bundle-m1"},
                "fallback": None,
            }
        }
    }
    db.add(
        UserConfig(
            id="cfg-providers-bundle",
            config_key="providers",
            version=1,
            last_device_id="test-dev",
            is_encrypted=False,
            config_value=json.dumps(bundle_payload),
        )
    )
    db.add(
        Agent(
            id="agent-migrate",
            name="Migrate Agent",
            model_selection={"providerId": "bundle_gw", "model": "old-model"},
            model_config={"model": "old-model"},
        )
    )
    await db.commit()

    with patch("app.services.agent.provider_binding_inventory.load_subagent_presets", return_value={}):
        all_items = await collect_provider_bindings(db, provider_id=None)
        assert any(i.binding_id == "baseModel.primary" and i.provider_id == "bundle_gw" for i in all_items)

        # Single-model scoped batch migration updates only matching model.
        preview = await batch_migrate_provider(
            BatchMigrateRequest(
                from_provider_id="bundle_gw",
                from_model="old-model",
                to_provider_id="openai",
                to_model="gpt-5",
                preview=True,
            ),
            db,
        )
        assert isinstance(preview, BatchMigratePreviewResponse)
        assert preview.affected_count == 1
        applied = await batch_migrate_provider(
            BatchMigrateRequest(
                from_provider_id="bundle_gw",
                from_model="old-model",
                to_provider_id="openai",
                to_model="gpt-5",
                preview=False,
            ),
            db,
        )
        assert isinstance(applied, BatchMigrateResponse)
        assert applied.updated_count == 1

        # Clear remaining bundle_gw bindings from providers bundle row.
        await clear_provider_usage("bundle_gw", db)
        after = await get_provider_usage("bundle_gw", db)
        assert after.has_usage is False

    # Encrypted UserConfig decode/cleanup path via stubbed encryption service.
    class _StubEnc:
        def encrypt(self, obj: object) -> str:
            return "ENC:" + json.dumps(obj)

        def decrypt(self, cipher: str) -> object:
            return json.loads(cipher.removeprefix("ENC:"))

    db.add(
        UserConfig(
            id="cfg-enc-default",
            config_key="defaultModelConfig",
            version=1,
            last_device_id="test-dev",
            is_encrypted=True,
            config_value={"_cipher": "ENC:" + json.dumps({"fastModeModel": {"primary": {"providerId": "enc_gw", "model": "em1"}}})},
        )
    )
    await db.commit()

    with (
        patch("app.services.config.encryption.get_encryption_service", return_value=_StubEnc()),
        patch("app.services.agent.provider_binding_inventory.load_subagent_presets", return_value={}),
    ):
        before_enc = await get_provider_usage("enc_gw", db)
        assert before_enc.count == 1
        await clear_provider_usage("enc_gw", db)
        after_enc = await get_provider_usage("enc_gw", db)
        assert after_enc.count == 0
