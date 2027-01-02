"""Kanban task runner subpackage — bridges KanbanTask to the agent execution pipeline.

[POS]
TaskRunner 子域。runner 为 TaskRunner 协议实现（聚合出口），agent_run 为单任务 agent 装配
与流消费，outcomes 为运行结束后的结果裁决，profile/stream/worktree 分别为 agent profile
解析、流式累积与附件、Git worktree 隔离。
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.kanban.task_runner.profile import _ResolvedProfile, resolve_agent_profile
    from app.services.kanban.task_runner.runner import KanbanTaskRunner
    from app.services.kanban.task_runner.stream import _classify_content_type
    from app.services.kanban.task_runner.worktree import cleanup_worktree, resolve_base_dir, resolve_workspace

_EXPORTS: dict[str, tuple[str, str]] = {
    "KanbanTaskRunner": ("app.services.kanban.task_runner.runner", "KanbanTaskRunner"),
    "_ResolvedProfile": ("app.services.kanban.task_runner.profile", "_ResolvedProfile"),
    "_classify_content_type": ("app.services.kanban.task_runner.stream", "_classify_content_type"),
    "cleanup_worktree": ("app.services.kanban.task_runner.worktree", "cleanup_worktree"),
    "resolve_agent_profile": ("app.services.kanban.task_runner.profile", "resolve_agent_profile"),
    "resolve_base_dir": ("app.services.kanban.task_runner.worktree", "resolve_base_dir"),
    "resolve_workspace": ("app.services.kanban.task_runner.worktree", "resolve_workspace"),
}

__all__ = [
    "KanbanTaskRunner",
    "_ResolvedProfile",
    "_classify_content_type",
    "cleanup_worktree",
    "resolve_agent_profile",
    "resolve_base_dir",
    "resolve_workspace",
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
