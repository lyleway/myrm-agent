"""Task executors package facade.

[INPUT]
- app.tasks.executors.image_executor::ImageTaskExecutor (POS: image task executor)
- app.tasks.executors.video_executor::VideoTaskExecutor (POS: video task executor)

[OUTPUT]
- ImageTaskExecutor, VideoTaskExecutor: lazy re-exports from the executor modules

[POS]
Package facade for task executors; concrete executors load on first attribute access so the task package stays light.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.tasks.executors.image_executor import ImageTaskExecutor
    from app.tasks.executors.video_executor import VideoTaskExecutor

_EXPORTS: dict[str, tuple[str, str]] = {
    "ImageTaskExecutor": ("app.tasks.executors.image_executor", "ImageTaskExecutor"),
    "VideoTaskExecutor": ("app.tasks.executors.video_executor", "VideoTaskExecutor"),
}

__all__ = [
    "ImageTaskExecutor",
    "VideoTaskExecutor",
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
