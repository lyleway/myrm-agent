"""Bash tool module.

Provides persistent Bash session with DI-based execution orchestration.
See _ARCH.md for file index and module structure.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.meta_tools.bash._executor.executor import BashExecutionError, BashExecutor
    from myrm_agent_harness.agent.meta_tools.bash._tool.formatting import read_exit_code
    from myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool import create_bash_code_execute_tool
    from myrm_agent_harness.agent.meta_tools.bash.bash_process_tools import (
        BASH_PROCESS_TOOL_NAME,
        create_bash_process_tool,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "BASH_PROCESS_TOOL_NAME": ("myrm_agent_harness.agent.meta_tools.bash.bash_process_tools", "BASH_PROCESS_TOOL_NAME"),
    "BashExecutionError": ("myrm_agent_harness.agent.meta_tools.bash._executor.executor", "BashExecutionError"),
    "BashExecutor": ("myrm_agent_harness.agent.meta_tools.bash._executor.executor", "BashExecutor"),
    "create_bash_code_execute_tool": ("myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool", "create_bash_code_execute_tool"),
    "create_bash_process_tool": ("myrm_agent_harness.agent.meta_tools.bash.bash_process_tools", "create_bash_process_tool"),
    "read_exit_code": ("myrm_agent_harness.agent.meta_tools.bash._tool.formatting", "read_exit_code"),
}

__all__ = [
    "BASH_PROCESS_TOOL_NAME",
    "BashExecutionError",
    "BashExecutor",
    "create_bash_code_execute_tool",
    "create_bash_process_tool",
    "read_exit_code",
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
