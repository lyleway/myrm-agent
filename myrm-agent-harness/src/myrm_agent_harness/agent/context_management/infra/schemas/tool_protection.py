"""[INPUT]
- （无跨模块依赖）

[OUTPUT]
- ToolProtectionConfig / ToolPruneMode / 三个内置保护工具集合（过滤、缓存 TTL 裁剪、主动裁剪各一个）

[POS]
`infra/schemas/` 的工具保护与裁剪白名单配置。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

# Cache-TTL pruning never touches these: a result the agent reads back (file, skill, plan) must stay readable.
BUILTIN_TTL_PROTECTED_TOOLS: frozenset[str] = frozenset(
    {
        "skill_select_tool",
        "todo_write",
        "file_read_tool",
    }
)

# The generic filter never rewrites these: the three above (a rewrite would be read back and rewritten again) plus the
# web tools, which already bound their own result length, so a rewrite only adds a model call. The web tools stay out of
# the TTL set: their old results are still archived by the cache-TTL prune.
BUILTIN_FILTER_PROTECTED_TOOLS: frozenset[str] = BUILTIN_TTL_PROTECTED_TOOLS | {"web_search_tool", "web_fetch_tool"}

BUILTIN_ACTIVE_PRUNE_NEVER_TOOLS: frozenset[str] = frozenset(
    {
        "skill_select_tool",
        "todo_write",
    }
)

DEFAULT_BUSINESS_PROTECTED_TOOLS: set[str] = {
    "memory_search_tool",
}

DEFAULT_SOFT_ONLY_TOOLS: set[str] = set()

ToolPruneMode = Literal["allow", "soft_only", "protect"]


@dataclass
class ToolProtectionConfig:
    """Tool protection configuration.

    Architecture: three built-in sets, one per stage, plus business tool protection.
    - Filter-protected: skill_select, todo_write, file_read (no UECD re-spill / read loop) and web_search, web_fetch
      (they bound their own result length, so a rewrite only adds a model call)
    - TTL-protected: skill_select, todo_write, file_read (the web tools are not: their old results may be archived)
    - Active-prune-never: skill_select, todo_write (never archive placeholders)
    - Business: application-level tools are user-configurable; the memory search tool (memory_search_tool) is protected
      by default, and a business-protected tool counts as protected in all three stages
    - Soft-only: tools that can be trimmed but should not be fully archived

    Cache-TTL pruning uses prune_mode(): TTL-protected tools are never touched,
    soft-only tools can retain visible anchors, and the rest may be archived.
    """

    business_protected: set[str] = field(default_factory=lambda: DEFAULT_BUSINESS_PROTECTED_TOOLS.copy())
    soft_only_tools: set[str] = field(default_factory=lambda: DEFAULT_SOFT_ONLY_TOOLS.copy())
    enable_protection: bool = True

    def _is_protected_by(self, builtin: frozenset[str], tool_name: str) -> bool:
        return self.enable_protection and (tool_name in builtin or tool_name in self.business_protected)

    def is_filter_protected(self, tool_name: str) -> bool:
        return self._is_protected_by(BUILTIN_FILTER_PROTECTED_TOOLS, tool_name)

    def is_ttl_protected(self, tool_name: str) -> bool:
        return self._is_protected_by(BUILTIN_TTL_PROTECTED_TOOLS, tool_name)

    def is_active_prune_never(self, tool_name: str) -> bool:
        return self._is_protected_by(BUILTIN_ACTIVE_PRUNE_NEVER_TOOLS, tool_name)

    def prune_mode(self, tool_name: str) -> ToolPruneMode:
        if self.is_ttl_protected(tool_name):
            return "protect"
        if self.enable_protection and tool_name in self.soft_only_tools:
            return "soft_only"
        return "allow"

    def add_business_protection(self, tool_name: str) -> None:
        self.business_protected.add(tool_name)

    def remove_business_protection(self, tool_name: str) -> None:
        self.business_protected.discard(tool_name)

    @classmethod
    def default(cls) -> ToolProtectionConfig:
        return cls()

    @classmethod
    def builtin_only(cls) -> ToolProtectionConfig:
        return cls(business_protected=set())

    @classmethod
    def disabled(cls) -> ToolProtectionConfig:
        return cls(business_protected=set(), soft_only_tools=set(), enable_protection=False)


TOOL_PROTECTION_CONFIG = ToolProtectionConfig.default()
