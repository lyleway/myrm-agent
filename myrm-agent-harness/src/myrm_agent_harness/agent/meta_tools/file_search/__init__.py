"""File search tool module.

提供文件名搜索和内容搜索能力。
增强安全性：正则表达式验证、资源限制。

[INPUT]
- myrm_agent_harness.agent.meta_tools.file_search.glob_tool::create_glob_tool (POS: filename glob tool factory)
- myrm_agent_harness.agent.meta_tools.file_search.grep_tool::create_grep_tool (POS: content search tool factory)
- myrm_agent_harness.agent.meta_tools.file_search.regex_validator::RegexValidator (POS: bounded regex validation)

[OUTPUT]
- create_glob_tool, create_grep_tool, RegexValidator: lazy re-exports

[POS]
Package facade for file search tools; submodules load on first attribute access.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.meta_tools.file_search.glob_tool import create_glob_tool
    from myrm_agent_harness.agent.meta_tools.file_search.grep_tool import create_grep_tool
    from myrm_agent_harness.agent.meta_tools.file_search.regex_validator import RegexValidator

_EXPORTS: dict[str, tuple[str, str]] = {
    "RegexValidator": ("myrm_agent_harness.agent.meta_tools.file_search.regex_validator", "RegexValidator"),
    "create_glob_tool": ("myrm_agent_harness.agent.meta_tools.file_search.glob_tool", "create_glob_tool"),
    "create_grep_tool": ("myrm_agent_harness.agent.meta_tools.file_search.grep_tool", "create_grep_tool"),
}

__all__ = [
    "RegexValidator",
    "create_glob_tool",
    "create_grep_tool",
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
