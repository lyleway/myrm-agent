"""Main-agent todo progress meta-tool — workspace-backed todos for multi-step tasks.

[INPUT]
- progress.schemas::TodoItem, TodoStore (POS: todo data models)
- progress.storage::read/write workspace todos (POS: SSOT persistence)
- progress.todo_write_tool::create_todo_write_tool (POS: LangChain tool factory)

[OUTPUT]
- Public progress API re-exports for agent wiring

[POS]
Package entry for main-agent todo progress meta-tool (planning builtin group).
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoItem, TodoStatus, TodoStore
    from myrm_agent_harness.agent.meta_tools.progress.storage import (
        read_todos_sync_from_workspace,
        todos_path,
        workspace_todos_exist,
        write_todos_sync_to_workspace,
    )
    from myrm_agent_harness.agent.meta_tools.progress.todo_write_tool import create_todo_write_tool

_EXPORTS: dict[str, tuple[str, str]] = {
    "TodoItem": ("myrm_agent_harness.agent.meta_tools.progress.schemas", "TodoItem"),
    "TodoStatus": ("myrm_agent_harness.agent.meta_tools.progress.schemas", "TodoStatus"),
    "TodoStore": ("myrm_agent_harness.agent.meta_tools.progress.schemas", "TodoStore"),
    "create_todo_write_tool": ("myrm_agent_harness.agent.meta_tools.progress.todo_write_tool", "create_todo_write_tool"),
    "read_todos_sync_from_workspace": ("myrm_agent_harness.agent.meta_tools.progress.storage", "read_todos_sync_from_workspace"),
    "todos_path": ("myrm_agent_harness.agent.meta_tools.progress.storage", "todos_path"),
    "workspace_todos_exist": ("myrm_agent_harness.agent.meta_tools.progress.storage", "workspace_todos_exist"),
    "write_todos_sync_to_workspace": ("myrm_agent_harness.agent.meta_tools.progress.storage", "write_todos_sync_to_workspace"),
}

__all__ = [
    "TodoItem",
    "TodoStatus",
    "TodoStore",
    "create_todo_write_tool",
    "read_todos_sync_from_workspace",
    "todos_path",
    "workspace_todos_exist",
    "write_todos_sync_to_workspace",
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
