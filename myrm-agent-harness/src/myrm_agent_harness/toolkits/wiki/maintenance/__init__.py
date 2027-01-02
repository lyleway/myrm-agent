"""Wiki maintenance package.

[INPUT]
- .linter::WikiLinter (POS: Wiki health maintenance core engine)
- .modes::MaintainMode (POS: maintain mode enum)

[OUTPUT]
- WikiLinter, MaintainMode

[POS]
Wiki 维护与体检模块入口包。聚合导出巡检维护器与运行模式。
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.wiki.maintenance.linter import WikiLinter
    from myrm_agent_harness.toolkits.wiki.maintenance.modes import MaintainMode

_EXPORTS: dict[str, tuple[str, str]] = {
    "MaintainMode": ("myrm_agent_harness.toolkits.wiki.maintenance.modes", "MaintainMode"),
    "WikiLinter": ("myrm_agent_harness.toolkits.wiki.maintenance.linter", "WikiLinter"),
}

__all__ = [
    "MaintainMode",
    "WikiLinter",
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
