"""Wiki compilation pipeline.

[INPUT]
- .compiler::WikiCompiler (POS: LLM-powered wiki compilation engine)
- .pending::WikiPendingEditsManager (POS: HITL pending edits manager)

[OUTPUT]
- WikiCompiler, WikiPendingEditsManager

[POS]
Wiki 编译流水线入口包。聚合导出 LLM 编译引擎与待定编辑变更管理器。
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.wiki.pipeline.compiler import WikiCompiler
    from myrm_agent_harness.toolkits.wiki.pipeline.pending import WikiPendingEditsManager

_EXPORTS: dict[str, tuple[str, str]] = {
    "WikiCompiler": ("myrm_agent_harness.toolkits.wiki.pipeline.compiler", "WikiCompiler"),
    "WikiPendingEditsManager": ("myrm_agent_harness.toolkits.wiki.pipeline.pending", "WikiPendingEditsManager"),
}

__all__ = [
    "WikiCompiler",
    "WikiPendingEditsManager",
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
