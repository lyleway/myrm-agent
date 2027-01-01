"""Skills runtime — skill execution and management.

框架层技能模块，仅包含：
- runtime: 技能目录摘要、命令路径工具、信任衰减、目录投递
- mcp: MCP 技能生成和执行

业务层技能管理（CRUD、打包、用户配置）位于 app.core.skills。
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.skills.runtime import (
        detect_skill_script_command,
        get_metadata_summary,
        rewrite_skill_paths,
    )
    from myrm_agent_harness.backends.skills.types import SkillMetadata

_EXPORTS: dict[str, tuple[str, str]] = {
    "SkillMetadata": ("myrm_agent_harness.backends.skills.types", "SkillMetadata"),
    "detect_skill_script_command": ("myrm_agent_harness.agent.skills.runtime", "detect_skill_script_command"),
    "get_metadata_summary": ("myrm_agent_harness.agent.skills.runtime", "get_metadata_summary"),
    "rewrite_skill_paths": ("myrm_agent_harness.agent.skills.runtime", "rewrite_skill_paths"),
}

__all__ = [
    "SkillMetadata",
    "detect_skill_script_command",
    "get_metadata_summary",
    "rewrite_skill_paths",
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
