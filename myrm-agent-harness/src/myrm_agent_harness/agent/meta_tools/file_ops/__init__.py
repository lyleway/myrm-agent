"""File operations tool module.

提供文件查看、写入、编辑能力。

架构特性：
- core/: 核心业务逻辑（FileOperationService、OperationContext、ResultFormatter）
- strategies/: 文件系统策略（Local、WorkspaceFS、MCP）
- validators/: 验证器责任链（Path、Size、Permission）
- observers/: 观察者模式（Artifact、Tracker）
- utils/: 工具函数（路径处理、文件工具）

工具列表：
- file_read_tool: 读取文件（支持批量、MCP）
- file_write_tool: 创建新文件（自动注册 Artifact）
- file_edit_tool: 精确编辑文件（防止多重匹配）
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.meta_tools.file_ops.file_edit_tool import create_file_edit_tool
    from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import create_file_read_tool
    from myrm_agent_harness.agent.meta_tools.file_ops.file_write_tool import create_file_write_tool

_EXPORTS: dict[str, tuple[str, str]] = {
    "create_file_edit_tool": ("myrm_agent_harness.agent.meta_tools.file_ops.file_edit_tool", "create_file_edit_tool"),
    "create_file_read_tool": ("myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool", "create_file_read_tool"),
    "create_file_write_tool": ("myrm_agent_harness.agent.meta_tools.file_ops.file_write_tool", "create_file_write_tool"),
}

__all__ = [
    "create_file_edit_tool",
    "create_file_read_tool",
    "create_file_write_tool",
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
