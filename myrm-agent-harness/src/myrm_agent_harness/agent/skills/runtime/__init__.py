"""Runtime — skill execution runtime.

提供技能的运行时支持：
- catalog_summary: XML 技能目录与单条目 token 估算（供 HumanMessage ``<bound_skills>``）
- catalog_display: 内联/隐藏技能 SSOT
- skill_catalog_delivery: strip/reinject catalog on first HumanMessage
- attenuator: 信任衰减器
- command_paths: 技能命令路径重写与技能脚本检测
"""

from .attenuator import AttenuationResult, attenuate_tools
from .catalog_display import (
    L1_CATALOG_MAX_TOKENS,
    CatalogDisplayResolution,
    resolve_catalog_display_skills,
)
from .catalog_summary import get_metadata_summary
from .command_paths import (
    detect_skill_script_command,
    rewrite_skill_paths,
)
from .skill_catalog_delivery import (
    build_bound_skills_block,
    ensure_skill_catalog_in_messages,
    strip_catalog_blocks,
)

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
