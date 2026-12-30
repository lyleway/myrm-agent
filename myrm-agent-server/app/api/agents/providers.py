"""
[INPUT]
- app.database.models.agent::Agent (POS: Agent Database Model)
- app.services.agent.provider_binding_inventory (POS: read-only binding inventory & zero-residual cleanup SSOT)
- app.services.agent.profile.profile_resolver::get_agent_profile_resolver (POS: profile cache invalidation)
- app.core.channel_bridge.config_cache::invalidate_user_configs_cache (POS: user config cache invalidation)

[OUTPUT]
- Provider APIs: GET /{provider_id}/usage (full binding inventory), POST /{provider_id}/clear-usage (zero-residual cleanup),
  POST /batch-migrate (optional single-model scoping)

[POS]
Agent provider configuration endpoints for deletion/disable impact analysis, zero-residual cleanup, and batch migration.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.channel_bridge.config_cache import invalidate_user_configs_cache
from app.core.utils.response_utils import success_response
from app.database.connection import get_db
from app.database.models.agent import Agent
from app.schemas.responses import StandardSuccessResponse
from app.services.agent.profile.profile_resolver import get_agent_profile_resolver
from app.services.agent.provider_binding_inventory import (
    BindingType,
    clear_provider_from_agent,
    clear_provider_from_user_configs,
    collect_provider_bindings,
)

router = APIRouter()


class AgentSummary(BaseModel):
    id: str
    name: str
    model: str | None = None


class ProviderBindingSummary(BaseModel):
    binding_type: BindingType
    binding_id: str
    label: str
    provider_id: str
    model: str
    deep_link: str
    slot_key: str | None = None


class ProviderUsageResponse(BaseModel):
    has_usage: bool
    count: int
    agents: list[AgentSummary]
    bindings: list[ProviderBindingSummary] = Field(default_factory=list)


@router.get("/{provider_id}/usage", response_model=ProviderUsageResponse)
async def get_provider_usage(provider_id: str, db: AsyncSession = Depends(get_db)) -> ProviderUsageResponse:
    """Return full read-only binding inventory across Agents, MoA presets, subagent presets, and default model slots."""
    raw_bindings = await collect_provider_bindings(db, provider_id=provider_id)
    binding_summaries = [
        ProviderBindingSummary(
            binding_type=item.binding_type,
            binding_id=item.binding_id,
            label=item.label,
            provider_id=item.provider_id,
            model=item.model,
            deep_link=item.deep_link,
            slot_key=item.slot_key,
        )
        for item in raw_bindings
    ]

    agent_summaries: list[AgentSummary] = []
    seen_agent_ids: set[str] = set()
    for item in raw_bindings:
        if not item.binding_type.startswith("agent_"):
            continue
        agent_id = item.binding_id.split(":", 1)[0]
        if agent_id in seen_agent_ids:
            continue
        seen_agent_ids.add(agent_id)
        agent_summaries.append(AgentSummary(id=agent_id, name=item.label, model=item.model))

    return ProviderUsageResponse(
        has_usage=len(binding_summaries) > 0,
        count=len(binding_summaries),
        agents=agent_summaries,
        bindings=binding_summaries,
    )


class ClearUsageRequest(BaseModel):
    provider_id: str


@router.post("/{provider_id}/clear-usage", response_model=StandardSuccessResponse)
async def clear_provider_usage(provider_id: str, db: AsyncSession = Depends(get_db)):
    """Clear every provider reference across Agent slots, MoA presets, and defaultModelConfig without auto-rebinding."""
    agents = (await db.execute(select(Agent))).scalars().all()
    updated_agent_ids: list[str] = []
    for agent in agents:
        if clear_provider_from_agent(agent, provider_id):
            updated_agent_ids.append(str(agent.id))

    user_cfg_changed = await clear_provider_from_user_configs(db, provider_id)

    if updated_agent_ids or user_cfg_changed:
        await db.commit()
        resolver = get_agent_profile_resolver()
        for aid in updated_agent_ids:
            resolver.invalidate(aid)
        if user_cfg_changed:
            invalidate_user_configs_cache()

    return success_response(
        data={
            "cleared_agents": len(updated_agent_ids),
            "cleared_default_slots": user_cfg_changed,
            "message": f"Cleared provider references from {len(updated_agent_ids)} agents"
            + (" and default model slots" if user_cfg_changed else ""),
        }
    )


class BatchMigrateRequest(BaseModel):
    from_provider_id: str
    to_provider_id: str
    to_model: str
    from_model: str | None = None
    preview: bool = False


class BatchMigratePreviewResponse(BaseModel):
    affected_count: int
    affected_agents: list[dict[str, str]]


class BatchMigrateResponse(BaseModel):
    updated_count: int


@router.post("/batch-migrate")
async def batch_migrate_provider(req: BatchMigrateRequest, db: AsyncSession = Depends(get_db)):
    """Batch migrate agents from one provider (optionally a specific model) to another."""
    stmt = select(Agent).where(Agent.model_selection["providerId"].as_string() == req.from_provider_id)
    result = await db.execute(stmt)
    agents = result.scalars().all()

    affected: list[dict[str, str]] = []
    updated_ids: list[str] = []

    for agent in agents:
        ms = agent.model_selection
        if isinstance(ms, dict):
            current_model = str(ms.get("model", ""))
            if req.from_model and current_model != req.from_model:
                continue
            affected.append({"id": agent.id, "name": agent.name, "current_model": current_model, "new_model": req.to_model})

            if not req.preview:
                new_ms = dict(ms)
                new_ms["providerId"] = req.to_provider_id
                new_ms["model"] = req.to_model
                agent.model_selection = new_ms
                agent.model_config = {"model": req.to_model}
                updated_ids.append(str(agent.id))

    if not req.preview and affected:
        await db.commit()
        resolver = get_agent_profile_resolver()
        for aid in updated_ids:
            resolver.invalidate(aid)

    if req.preview:
        return BatchMigratePreviewResponse(affected_count=len(affected), affected_agents=affected)
    return BatchMigrateResponse(updated_count=len(affected))
