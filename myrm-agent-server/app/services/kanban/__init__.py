"""
[POS] Kanban service — business orchestration for kanban boards, tasks, and dispatch.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.kanban.service import KanbanService
    from app.services.kanban.service_mixins import (
        BoardSummaryData,
        DependencyUnmetError,
        PromoteResult,
        UnmetParentInfo,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "BoardSummaryData": ("app.services.kanban.service_mixins", "BoardSummaryData"),
    "DependencyUnmetError": ("app.services.kanban.service_mixins", "DependencyUnmetError"),
    "KanbanService": ("app.services.kanban.service", "KanbanService"),
    "PromoteResult": ("app.services.kanban.service_mixins", "PromoteResult"),
    "UnmetParentInfo": ("app.services.kanban.service_mixins", "UnmetParentInfo"),
}

__all__ = [
    "BoardSummaryData",
    "DependencyUnmetError",
    "KanbanService",
    "PromoteResult",
    "UnmetParentInfo",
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
