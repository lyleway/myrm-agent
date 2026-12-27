"""Apply / capture helpers for BuiltExecutionUnit ↔ GeneralAgent wrapper.

[INPUT]
- execution_cache.types::BuiltExecutionUnit (POS: 可复用构建单元)
- app.ai_agents.general_agent.agent::GeneralAgent (POS: 通用 Agent 核心实现)

[OUTPUT]
- capture_built_unit, apply_built_unit, detach_wrapper_refs

[POS]
execution_cache 单元操作。在 GeneralAgent 与 BuiltExecutionUnit 间迁移重资源引用。停在中断上的回合的安全覆盖不经单元，
它按聊天存在独立表里（见 app.services.agent.parked_overlay），所以单元回收与进程重启都不影响续写。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.services.agent.execution_cache.types import BuiltExecutionUnit

if TYPE_CHECKING:
    from myrm_agent_harness.api import SkillAgent

    from app.ai_agents.general_agent.agent import GeneralAgent


def capture_built_unit(agent_wrapper: GeneralAgent, skill_agent: SkillAgent) -> BuiltExecutionUnit:
    """The unit the wrapper holds."""
    return BuiltExecutionUnit(
        skill_agent=skill_agent,
        browser_session=agent_wrapper._browser_session,
        desktop_session=getattr(agent_wrapper, "_desktop_session", None),
    )


def apply_built_unit(agent_wrapper: GeneralAgent, unit: BuiltExecutionUnit) -> None:
    """Give the wrapper the unit's resources."""
    agent_wrapper.agent = unit.skill_agent
    agent_wrapper._browser_session = unit.browser_session
    if hasattr(agent_wrapper, "_desktop_session"):
        agent_wrapper._desktop_session = unit.desktop_session


def detach_wrapper_refs(agent_wrapper: GeneralAgent) -> None:
    """Drop wrapper references without closing pooled resources."""
    agent_wrapper.agent = None
    agent_wrapper._browser_session = None
    if hasattr(agent_wrapper, "_desktop_session"):
        agent_wrapper._desktop_session = None
