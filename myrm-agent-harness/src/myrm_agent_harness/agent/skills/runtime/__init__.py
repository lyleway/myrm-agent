"""Runtime — skill execution runtime.

提供技能的运行时支持：
- catalog_summary: XML 技能目录与单条目 token 估算（供 HumanMessage ``<bound_skills>``）
- catalog_display: 内联/隐藏技能 SSOT
- skill_catalog_delivery: strip/reinject catalog on first HumanMessage
- attenuator: 信任衰减器
- command_paths: 技能命令路径重写与技能脚本检测
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.skills.runtime.attenuator import AttenuationResult, attenuate_tools
    from myrm_agent_harness.agent.skills.runtime.catalog_display import (
        L1_CATALOG_MAX_TOKENS,
        CatalogDisplayResolution,
        resolve_catalog_display_skills,
    )
    from myrm_agent_harness.agent.skills.runtime.catalog_summary import get_metadata_summary
    from myrm_agent_harness.agent.skills.runtime.command_paths import detect_skill_script_command, rewrite_skill_paths
    from myrm_agent_harness.agent.skills.runtime.skill_catalog_delivery import (
        build_bound_skills_block,
        ensure_skill_catalog_in_messages,
        strip_catalog_blocks,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "L1_CATALOG_MAX_TOKENS": ("myrm_agent_harness.agent.skills.runtime.catalog_display", "L1_CATALOG_MAX_TOKENS"),
    "AttenuationResult": ("myrm_agent_harness.agent.skills.runtime.attenuator", "AttenuationResult"),
    "CatalogDisplayResolution": ("myrm_agent_harness.agent.skills.runtime.catalog_display", "CatalogDisplayResolution"),
    "attenuate_tools": ("myrm_agent_harness.agent.skills.runtime.attenuator", "attenuate_tools"),
    "build_bound_skills_block": ("myrm_agent_harness.agent.skills.runtime.skill_catalog_delivery", "build_bound_skills_block"),
    "detect_skill_script_command": ("myrm_agent_harness.agent.skills.runtime.command_paths", "detect_skill_script_command"),
    "ensure_skill_catalog_in_messages": ("myrm_agent_harness.agent.skills.runtime.skill_catalog_delivery", "ensure_skill_catalog_in_messages"),
    "get_metadata_summary": ("myrm_agent_harness.agent.skills.runtime.catalog_summary", "get_metadata_summary"),
    "resolve_catalog_display_skills": ("myrm_agent_harness.agent.skills.runtime.catalog_display", "resolve_catalog_display_skills"),
    "rewrite_skill_paths": ("myrm_agent_harness.agent.skills.runtime.command_paths", "rewrite_skill_paths"),
    "strip_catalog_blocks": ("myrm_agent_harness.agent.skills.runtime.skill_catalog_delivery", "strip_catalog_blocks"),
}

__all__ = [
    "L1_CATALOG_MAX_TOKENS",
    "AttenuationResult",
    "CatalogDisplayResolution",
    "attenuate_tools",
    "build_bound_skills_block",
    "detect_skill_script_command",
    "ensure_skill_catalog_in_messages",
    "get_metadata_summary",
    "resolve_catalog_display_skills",
    "rewrite_skill_paths",
    "strip_catalog_blocks",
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
