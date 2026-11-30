"""Agent profile write support: request converters and post-mutation effects.

[INPUT]
- app.core.memory.adapters.policy::memory_policy_from_dict (POS: memory policy dict → AgentMemoryPolicy)
- app.services.event.app_event_bus::get_event_bus (POS: 应用事件总线)
- app.services.agent.profile.profile_resolver::get_agent_profile_resolver (POS: Agent 配置解析缓存，延迟导入以避开与 AgentService 的循环依赖)
- app.core.channel_bridge.setup::reload_skill_command_bindings (POS: CommandRegistry 技能命令绑定重载，延迟导入)

[OUTPUT]
- memory_policy_from_request: 请求 DTO → AgentMemoryPolicy
- command_bindings_from_request: CommandBindingConfig 列表 → harness CommandBinding 列表
- finalize_profile_mutation: 创建/更新/删除/回滚之后的统一收尾（变更事件、解析缓存失效、命令绑定热重载）

[POS]
`AgentService` 与 `ProfileSnapshotService` 共用的写入侧支撑；请求转换与收尾副作用只在此处有一份实现。
"""

import asyncio
import logging

from myrm_agent_harness.backends.profiles.types import CommandBinding
from myrm_agent_harness.toolkits.memory.config import AgentMemoryPolicy

from app.core.memory.adapters.policy import memory_policy_from_dict
from app.database.dto import CommandBindingConfig
from app.services.event.app_event_bus import AppEvent, AppEventType, get_event_bus

logger = logging.getLogger(__name__)


def memory_policy_from_request(raw: object) -> AgentMemoryPolicy | None:
    if raw is None:
        return None
    if hasattr(raw, "model_dump"):
        dumped = raw.model_dump(mode="json", exclude_none=True)
        return memory_policy_from_dict(dumped)
    return None


def command_bindings_from_request(
    raw: list[CommandBindingConfig] | None,
) -> list[CommandBinding] | None:
    """Convert DTO CommandBindingConfig list to harness CommandBinding list."""
    if not raw:
        return None
    return [
        CommandBinding(
            command_name=b.command_name,
            skill_ids=tuple(b.skill_ids),
            description=b.description,
            aliases=tuple(b.aliases),
            instruction=b.instruction,
        )
        for b in raw
    ] or None


def finalize_profile_mutation(agent_id: str, action: str) -> None:
    """Publish the change event, drop the stale resolver cache and reload command bindings."""
    _notify_agent_update(agent_id, action)
    _invalidate_agent_profile_cache(agent_id)
    _reload_command_bindings()


def _invalidate_agent_profile_cache(agent_id: str) -> None:
    """Ensure profile-bound entry points see the newest agent contract immediately."""
    try:
        from app.services.agent.profile.profile_resolver import get_agent_profile_resolver

        get_agent_profile_resolver().invalidate(agent_id)
    except Exception as e:
        logger.warning("Failed to invalidate AgentProfileResolver cache for '%s': %s", agent_id, e)


def _notify_agent_update(agent_id: str, action: str) -> None:
    """发送 Agent 更新事件"""
    try:
        bus = get_event_bus()
        bus.publish(
            AppEvent(
                event_type=AppEventType.AGENT_CONFIG_UPDATED,
                data={"agent_id": agent_id, "action": action},
            )
        )
    except Exception as e:
        logger.error(f"Failed to publish agent update event: {e}")


def _reload_command_bindings() -> None:
    """Schedule async reload of skill command bindings in the CommandRegistry.

    Called after agent create/update/delete when command_bindings may have changed.
    Uses asyncio.create_task to avoid blocking the current sync call path.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    from app.core.channel_bridge.setup import reload_skill_command_bindings

    loop.create_task(reload_skill_command_bindings())
