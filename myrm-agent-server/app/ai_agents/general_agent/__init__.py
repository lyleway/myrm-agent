"""General Agent模块

基于LangGraph的通用Agent架构，支持完全自主决策。

包含：
- GeneralAgent: 核心通用Agent类
- tools/: 业务工具文件夹
  - web_search_tool: 网络搜索工具
  - web_fetch_tool: 网页抓取工具
- middlewares/: 中间件文件夹
  - smart_prompt_middleware: 智能Prompt中间件
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.ai_agents.general_agent.agent import GeneralAgent

_EXPORTS: dict[str, tuple[str, str]] = {
    "GeneralAgent": ("app.ai_agents.general_agent.agent", "GeneralAgent"),
}

__all__ = [
    "GeneralAgent",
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
