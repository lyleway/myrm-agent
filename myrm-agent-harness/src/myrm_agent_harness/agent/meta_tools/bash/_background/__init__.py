"""Background bash process registry package.

Public symbols: :class:`BackgroundProcessInfo`, :class:`BackgroundProcessRegistry`,
:class:`BackgroundQuotaError`, :class:`FinishListener`, :class:`ProgressListener`,
:func:`get_background_registry`.
See _ARCH.md for module index.

[POS]
Background bash process registry facade re-exporting registry + types.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.meta_tools.bash._background.registry import (
        BackgroundProcessRegistry,
        get_background_registry,
    )
    from myrm_agent_harness.agent.meta_tools.bash._background.types import (
        BackgroundProcessInfo,
        BackgroundQuotaError,
        FinishListener,
        ProgressListener,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "BackgroundProcessInfo": ("myrm_agent_harness.agent.meta_tools.bash._background.types", "BackgroundProcessInfo"),
    "BackgroundProcessRegistry": ("myrm_agent_harness.agent.meta_tools.bash._background.registry", "BackgroundProcessRegistry"),
    "BackgroundQuotaError": ("myrm_agent_harness.agent.meta_tools.bash._background.types", "BackgroundQuotaError"),
    "FinishListener": ("myrm_agent_harness.agent.meta_tools.bash._background.types", "FinishListener"),
    "ProgressListener": ("myrm_agent_harness.agent.meta_tools.bash._background.types", "ProgressListener"),
    "get_background_registry": ("myrm_agent_harness.agent.meta_tools.bash._background.registry", "get_background_registry"),
}

__all__ = [
    "BackgroundProcessInfo",
    "BackgroundProcessRegistry",
    "BackgroundQuotaError",
    "FinishListener",
    "ProgressListener",
    "get_background_registry",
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
