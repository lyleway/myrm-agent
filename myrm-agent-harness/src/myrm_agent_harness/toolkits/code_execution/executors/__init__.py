"""Executors module for Agent-in-Sandbox mode.

Provides LocalExecutor for in-container code execution.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.executors.base import (
        CodeExecutor,
        ExecutionContext,
        ExecutionMetrics,
        ExecutionResult,
        MCPConfigItem,
        get_executor,
        require_executor,
        set_executor,
    )
    from myrm_agent_harness.toolkits.code_execution.executors.local import LocalExecutor
    from myrm_agent_harness.toolkits.code_execution.executors.middleware import CodeExecutorMiddleware
    from myrm_agent_harness.toolkits.code_execution.executors.models import classify_execution_error

_EXPORTS: dict[str, tuple[str, str]] = {
    "CodeExecutor": ("myrm_agent_harness.toolkits.code_execution.executors.base", "CodeExecutor"),
    "CodeExecutorMiddleware": ("myrm_agent_harness.toolkits.code_execution.executors.middleware", "CodeExecutorMiddleware"),
    "ExecutionContext": ("myrm_agent_harness.toolkits.code_execution.executors.base", "ExecutionContext"),
    "ExecutionMetrics": ("myrm_agent_harness.toolkits.code_execution.executors.base", "ExecutionMetrics"),
    "ExecutionResult": ("myrm_agent_harness.toolkits.code_execution.executors.base", "ExecutionResult"),
    "LocalExecutor": ("myrm_agent_harness.toolkits.code_execution.executors.local", "LocalExecutor"),
    "MCPConfigItem": ("myrm_agent_harness.toolkits.code_execution.executors.base", "MCPConfigItem"),
    "classify_execution_error": ("myrm_agent_harness.toolkits.code_execution.executors.models", "classify_execution_error"),
    "get_executor": ("myrm_agent_harness.toolkits.code_execution.executors.base", "get_executor"),
    "require_executor": ("myrm_agent_harness.toolkits.code_execution.executors.base", "require_executor"),
    "set_executor": ("myrm_agent_harness.toolkits.code_execution.executors.base", "set_executor"),
}

__all__ = [
    "CodeExecutor",
    "CodeExecutorMiddleware",
    "ExecutionContext",
    "ExecutionMetrics",
    "ExecutionResult",
    "LocalExecutor",
    "MCPConfigItem",
    "classify_execution_error",
    "get_executor",
    "require_executor",
    "set_executor",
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
