"""Apply / capture helpers for BuiltExecutionUnit ↔ GeneralAgent wrapper.

[INPUT]
- execution_cache.types::BuiltExecutionUnit (POS: 可复用构建单元)
- app.core.security.session_overlay::SecurityOverlaySpec (POS: 请求级安全覆盖；停靠回合的那一份经单元交给续写它的请求)
- app.ai_agents.general_agent.agent::GeneralAgent (POS: 通用 Agent 核心实现)

[OUTPUT]
- capture_built_unit, apply_built_unit, detach_wrapper_refs

[POS]
execution_cache 单元操作。在 GeneralAgent 与 BuiltExecutionUnit 间迁移重资源引用；停在中断上的回合的安全覆盖也走这条路：
回合收尾时记进单元，续写该回合的恢复请求装配单元时与自己的覆盖取更严的一方。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.security.session_overlay import SecurityOverlaySpec
from app.services.agent.execution_cache.types import BuiltExecutionUnit

if TYPE_CHECKING:
    from myrm_agent_harness.api import SkillAgent

    from app.ai_agents.general_agent.agent import GeneralAgent


def capture_built_unit(agent_wrapper: GeneralAgent, skill_agent: SkillAgent, *, parked: bool = False) -> BuiltExecutionUnit:
    """The unit the wrapper holds; ``parked``: its turn ended at an interrupt that still waits for the answer."""
    return BuiltExecutionUnit(
        skill_agent=skill_agent,
        browser_session=agent_wrapper._browser_session,
        desktop_session=getattr(agent_wrapper, "_desktop_session", None),
        parked_turn_overlay=agent_wrapper.security_overlay if parked else None,
    )


def apply_built_unit(agent_wrapper: GeneralAgent, unit: BuiltExecutionUnit, *, continues_turn: bool) -> None:
    """Give the wrapper the unit's resources; the resume of the turn parked in the unit also continues its security overlay."""
    agent_wrapper.agent = unit.skill_agent
    agent_wrapper._browser_session = unit.browser_session
    if hasattr(agent_wrapper, "_desktop_session"):
        agent_wrapper._desktop_session = unit.desktop_session
    if continues_turn and unit.parked_turn_overlay is not None:
        resuming = agent_wrapper.security_overlay or SecurityOverlaySpec()
        agent_wrapper.security_overlay = resuming.continuing(unit.parked_turn_overlay)


def detach_wrapper_refs(agent_wrapper: GeneralAgent) -> None:
    """Drop wrapper references without closing pooled resources."""
    agent_wrapper.agent = None
    agent_wrapper._browser_session = None
    if hasattr(agent_wrapper, "_desktop_session"):
        agent_wrapper._desktop_session = None
