"""SkillAgent domain package — SkillAgent implementation and assembly.

[INPUT]
- agent.skills (POS: Skill metadata type)
- skill_agent.factory::create_skill_agent (POS: Agent factory facade re-export)

[OUTPUT]
- SkillAgent: Skill Agent — extends BaseAgent with skill system, hooks, and session lifecycle
- wait_all_background_tasks: Graceful shutdown utility for background tasks
- create_skill_agent(): Public factory entry (re-export)
- SkillAgentReviewMixin / SkillAgentToolsMixin: extension mixins for SkillAgent
- ContextVar getters/setters (get_loaded_skills, set_memory_manager, etc.)

[POS]
SkillAgent domain: the concrete agent class, its mixins, ContextVar session state,
and the factory facade. Internal implementation lives in sibling modules; the
package root is the single import surface for this domain.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.skill_agent.context import (
        add_loaded_skill,
        get_loaded_skills,
        get_memory_manager,
        get_task_intent,
        reset_loaded_skills,
        set_loaded_skills,
        set_memory_manager,
        set_storage_backend,
        set_task_intent,
        track_background_task,
        wait_all_background_tasks,
    )
    from myrm_agent_harness.agent.skill_agent.factory import create_skill_agent
    from myrm_agent_harness.agent.skill_agent.review import SkillAgentReviewMixin
    from myrm_agent_harness.agent.skill_agent.skill_agent import SkillAgent
    from myrm_agent_harness.agent.skill_agent.tools import SkillAgentToolsMixin

_EXPORTS: dict[str, tuple[str, str]] = {
    "SkillAgent": ("myrm_agent_harness.agent.skill_agent.skill_agent", "SkillAgent"),
    "SkillAgentReviewMixin": ("myrm_agent_harness.agent.skill_agent.review", "SkillAgentReviewMixin"),
    "SkillAgentToolsMixin": ("myrm_agent_harness.agent.skill_agent.tools", "SkillAgentToolsMixin"),
    "add_loaded_skill": ("myrm_agent_harness.agent.skill_agent.context", "add_loaded_skill"),
    "create_skill_agent": ("myrm_agent_harness.agent.skill_agent.factory", "create_skill_agent"),
    "get_loaded_skills": ("myrm_agent_harness.agent.skill_agent.context", "get_loaded_skills"),
    "get_memory_manager": ("myrm_agent_harness.agent.skill_agent.context", "get_memory_manager"),
    "get_task_intent": ("myrm_agent_harness.agent.skill_agent.context", "get_task_intent"),
    "reset_loaded_skills": ("myrm_agent_harness.agent.skill_agent.context", "reset_loaded_skills"),
    "set_loaded_skills": ("myrm_agent_harness.agent.skill_agent.context", "set_loaded_skills"),
    "set_memory_manager": ("myrm_agent_harness.agent.skill_agent.context", "set_memory_manager"),
    "set_storage_backend": ("myrm_agent_harness.agent.skill_agent.context", "set_storage_backend"),
    "set_task_intent": ("myrm_agent_harness.agent.skill_agent.context", "set_task_intent"),
    "track_background_task": ("myrm_agent_harness.agent.skill_agent.context", "track_background_task"),
    "wait_all_background_tasks": ("myrm_agent_harness.agent.skill_agent.context", "wait_all_background_tasks"),
}

__all__ = [
    "SkillAgent",
    "SkillAgentReviewMixin",
    "SkillAgentToolsMixin",
    "add_loaded_skill",
    "create_skill_agent",
    "get_loaded_skills",
    "get_memory_manager",
    "get_task_intent",
    "reset_loaded_skills",
    "set_loaded_skills",
    "set_memory_manager",
    "set_storage_backend",
    "set_task_intent",
    "track_background_task",
    "wait_all_background_tasks",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
