"""Agent auxiliary endpoints — secrets, statistics, Turn1 context cost of a draft agent.

[INPUT]
services.agent.agent_service::AgentService (POS: 业务层 Agent CRUD 服务)
services.agent.backends::DatabaseSecretBackend (POS: Agent Secrets 加密存储)
services.agent.builtin_specs.builtin_tool_validation::RequiredBuiltinTools (POS: 内建工具类型)
services.agent.builtin_specs.builtin_tool_wire_cost::toggle_tool_costs (POS: 内置工具开关的实测 token 成本表)
core.skills.loader::create_skill_backend (POS: 与 Agent 运行时同一份技能后端组装，Turn1 预览的技能来源)

[OUTPUT]
- GET    /{agent_id}/secrets: 列出 Agent 机密名称（不含明文）
- POST   /{agent_id}/secrets: 创建/更新 Agent 机密
- DELETE /{agent_id}/secrets/{key_name}: 删除 Agent 机密
- GET    /{agent_id}/statistics: Agent 使用统计（会话/消息/最后使用）
- POST   /evaluate-action-space: 草稿配置的 Turn1 上下文占用：内置工具按开关的实测 token、MCP 服务数、技能 catalog_preview（inline/hidden/search_mounted）

[POS]
Agent 辅助端点。Secrets 管理、使用统计、草稿配置的 Turn1 上下文占用。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security.master_key import VaultLockedError
from app.core.utils.errors import internal_error, not_found_error, validation_error
from app.core.utils.response_utils import success_response
from app.database.connection import get_db
from app.schemas.responses import StandardSuccessResponse
from app.services.agent.agent_service import AgentService
from app.services.agent.backends import DatabaseSecretBackend
from app.services.agent.builtin_specs.builtin_tool_validation import RequiredBuiltinTools
from app.services.agent.builtin_specs.builtin_tool_wire_cost import toggle_tool_costs

router = APIRouter()


class AgentSecretCreate(BaseModel):
    key_name: str
    secret_value: str


class AgentSecretResponse(BaseModel):
    key_name: str


def _get_secret_backend() -> DatabaseSecretBackend:
    """Create a secret backend on demand.

    Secret routes require an unlocked vault, but ordinary agent CRUD must
    remain available even when the vault is still locked.
    """
    try:
        return DatabaseSecretBackend()
    except VaultLockedError as exc:
        raise HTTPException(
            status_code=423,
            detail="Vault is locked. Provide MYRM_MASTER_KEY, configure OS keyring, or unlock via API.",
        ) from exc


@router.get("/{agent_id}/secrets", response_model=StandardSuccessResponse)
async def get_agent_secrets(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """获取智能体的所有机密名称（不返回明文）"""
    try:
        agent = await AgentService.get_agent_by_id(agent_id)
        if not agent:
            raise not_found_error("Agent")

        secret_manager = _get_secret_backend()
        secrets_dict = await secret_manager.get_all_secrets(agent_id)
        keys = list(secrets_dict.keys())
        return success_response(data=[{"key_name": k} for k in keys])
    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(operation="Get agent secrets", exception=e) from e


@router.post("/{agent_id}/secrets", response_model=StandardSuccessResponse)
async def create_agent_secret(
    agent_id: str,
    secret_data: AgentSecretCreate,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """创建或更新智能体机密"""
    if not secret_data.key_name or not secret_data.secret_value:
        raise validation_error("Key name and secret value are required")

    try:
        agent = await AgentService.get_agent_by_id(agent_id)
        if not agent:
            raise not_found_error("Agent")

        secret_manager = _get_secret_backend()
        await secret_manager.save_secret(agent_id, secret_data.key_name, secret_data.secret_value)
        return success_response(data={"key_name": secret_data.key_name})
    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(operation="Create agent secret", exception=e) from e


@router.delete("/{agent_id}/secrets/{key_name}", response_model=StandardSuccessResponse)
async def delete_agent_secret(
    agent_id: str,
    key_name: str,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """删除智能体机密"""
    try:
        agent = await AgentService.get_agent_by_id(agent_id)
        if not agent:
            raise not_found_error("Agent")

        secret_manager = _get_secret_backend()
        success = await secret_manager.delete_secret(agent_id, key_name)
        if not success:
            raise not_found_error("Agent Secret")

        return success_response()
    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(operation="Delete agent secret", exception=e) from e


@router.get("/{agent_id}/statistics", response_model=StandardSuccessResponse)
async def get_agent_statistics(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """获取智能体使用统计（会话数、消息数、最后使用时间）"""
    try:
        agent = await AgentService.get_agent_by_id(agent_id)
        if not agent:
            raise not_found_error("Agent")

        from app.database.models import Chat, Message

        sessions_result = await db.execute(select(func.count(Chat.id)).where(Chat.agent_id == agent_id))
        total_sessions = sessions_result.scalar_one()

        messages_result = await db.execute(
            select(func.count(Message.id)).join(Chat, Message.chat_id == Chat.id).where(Chat.agent_id == agent_id)
        )
        total_messages = messages_result.scalar_one()

        last_chat_result = await db.execute(
            select(Chat.updated_at).where(Chat.agent_id == agent_id).order_by(Chat.updated_at.desc()).limit(1)
        )
        last_used_at = last_chat_result.scalar_one_or_none()

        statistics = {
            "agent_id": agent_id,
            "agent_name": agent.display_name or agent.id,
            "total_sessions": total_sessions,
            "total_messages": total_messages,
            "last_used_at": last_used_at.isoformat() if last_used_at else None,
        }

        return success_response(data=statistics)
    except HTTPException:
        raise
    except Exception as e:
        raise internal_error(operation="Get agent statistics", exception=e) from e


class ActionSpaceEvalRequest(BaseModel):
    skill_ids: list[str]
    skill_configs: dict[str, dict[str, object]] = {}
    mcp_servers: list[str]
    enabled_builtin_tools: RequiredBuiltinTools
    locale: str | None = None


async def _build_catalog_preview(
    skill_ids: list[str],
    skill_configs: dict[str, dict[str, object]],
) -> dict[str, int | bool]:
    """Turn1 bound-skill catalog preview — the skills, resolver and renderer the agent runtime runs.

    The skills come out of the same backend composition the agent factories build (`create_skill_backend` +
    `load_skills`), so a skill counts once, under the name the model sees, with the runtime's availability verdict.
    Workspace, MCP and trust overrides depend on the session and are not part of the preview.
    """
    from myrm_agent_harness.agent.skills.runtime.catalog_display import (
        resolve_catalog_display_skills,
        should_mount_skill_search_tool,
    )
    from myrm_agent_harness.agent.skills.runtime.skill_catalog_delivery import render_bound_skills_catalog
    from myrm_agent_harness.backends.skills.types import SkillMetadata
    from myrm_agent_harness.utils.text_utils import get_token_count

    from app.core.skills.effective_skill_ids import resolve_runtime_skill_ids
    from app.core.skills.loader import create_skill_backend
    from app.core.skills.store.service import skills_service

    runtime_skill_ids = await resolve_runtime_skill_ids(skill_ids)
    skills: list[SkillMetadata] = []
    if runtime_skill_ids:
        user_config = await skills_service.user_config.get_config()
        backend = await create_skill_backend(
            storage=skills_service.storage,
            skill_ids=runtime_skill_ids,
            user_id="default",
            allowed_prebuilt_ids=frozenset(user_config.enabled_prebuilt_ids),
        )
        skills = await backend.load_skills(runtime_skill_ids)

    resolution = resolve_catalog_display_skills(skills, skill_configs=skill_configs)
    rendered = render_bound_skills_catalog(skills, skill_configs=skill_configs)
    search_mounted = bool(skills) and should_mount_skill_search_tool(skills, skill_configs=skill_configs)
    return {
        "inline_count": len(resolution.display_skills),
        "hidden_count": resolution.hidden_skill_count,
        "overflow_count": resolution.overflow_count,
        "catalog_tokens": get_token_count(rendered.xml) if rendered is not None else 0,
        "search_mounted": search_mounted,
    }


@router.post("/evaluate-action-space")
async def evaluate_action_space(
    req: ActionSpaceEvalRequest,
) -> JSONResponse:
    """What the draft agent's tools and skills cost in the model's context at the start of a turn.

    Built-in tools are priced from the measured table, per switched-on toggle, in the caller's language. An MCP
    server's tool definitions are known only once it answers, so servers are counted and not priced.
    """
    try:
        tool_costs = toggle_tool_costs(req.enabled_builtin_tools, req.locale)
        return success_response(
            data={
                "tool_costs": [{"id": cost.toggle_id, "tokens": cost.tokens} for cost in tool_costs],
                "mcp_server_count": len(set(req.mcp_servers)),
                "catalog_preview": await _build_catalog_preview(req.skill_ids, req.skill_configs),
            }
        )
    except Exception as e:
        raise internal_error(operation="Evaluate Action Space", exception=e) from e
