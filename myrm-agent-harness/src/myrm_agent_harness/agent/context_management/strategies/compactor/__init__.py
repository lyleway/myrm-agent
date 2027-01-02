"""Compactor subpackage: priority-aware message compression.

[INPUT]
- chat_history: 待压缩消息列表（含 tool 消息对）

[OUTPUT]
- compress_messages_async(): 消息压缩（工具消息对合并）
- deduplicate_tool_results(): 工具结果去重

[POS]
Priority-aware context compaction strategies. Groups tool messages, deduplicates
results, and applies integrity-safe compression to fit the active context window.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.context_management.strategies.compactor.compact_rules import COMPACT_RULES
    from myrm_agent_harness.agent.context_management.strategies.compactor.compactor import (
        compress_messages_async,
        compress_tool_message_async,
        find_tool_message_pairs,
    )
    from myrm_agent_harness.agent.context_management.strategies.compactor.deduplication import deduplicate_tool_results
    from myrm_agent_harness.agent.context_management.strategies.compactor.integrity_guard import (
        ensure_tool_pair_integrity,
    )
    from myrm_agent_harness.agent.context_management.strategies.compactor.pre_compact_context import (
        PRE_COMPACT_RECALL_MARKER,
        apply_pre_compact_after_protected_head,
        prepend_pre_compact_message,
    )
    from myrm_agent_harness.agent.context_management.strategies.compactor.smart_fallback import apply_smart_fallback

_EXPORTS: dict[str, tuple[str, str]] = {
    "COMPACT_RULES": ("myrm_agent_harness.agent.context_management.strategies.compactor.compact_rules", "COMPACT_RULES"),
    "PRE_COMPACT_RECALL_MARKER": ("myrm_agent_harness.agent.context_management.strategies.compactor.pre_compact_context", "PRE_COMPACT_RECALL_MARKER"),
    "apply_pre_compact_after_protected_head": ("myrm_agent_harness.agent.context_management.strategies.compactor.pre_compact_context", "apply_pre_compact_after_protected_head"),
    "apply_smart_fallback": ("myrm_agent_harness.agent.context_management.strategies.compactor.smart_fallback", "apply_smart_fallback"),
    "compress_messages_async": ("myrm_agent_harness.agent.context_management.strategies.compactor.compactor", "compress_messages_async"),
    "compress_tool_message_async": ("myrm_agent_harness.agent.context_management.strategies.compactor.compactor", "compress_tool_message_async"),
    "deduplicate_tool_results": ("myrm_agent_harness.agent.context_management.strategies.compactor.deduplication", "deduplicate_tool_results"),
    "ensure_tool_pair_integrity": ("myrm_agent_harness.agent.context_management.strategies.compactor.integrity_guard", "ensure_tool_pair_integrity"),
    "find_tool_message_pairs": ("myrm_agent_harness.agent.context_management.strategies.compactor.compactor", "find_tool_message_pairs"),
    "prepend_pre_compact_message": ("myrm_agent_harness.agent.context_management.strategies.compactor.pre_compact_context", "prepend_pre_compact_message"),
}

__all__ = [
    "COMPACT_RULES",
    "PRE_COMPACT_RECALL_MARKER",
    "apply_pre_compact_after_protected_head",
    "apply_smart_fallback",
    "compress_messages_async",
    "compress_tool_message_async",
    "deduplicate_tool_results",
    "ensure_tool_pair_integrity",
    "find_tool_message_pairs",
    "prepend_pre_compact_message",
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
