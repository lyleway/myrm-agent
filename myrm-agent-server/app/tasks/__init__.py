"""Task management module.

[INPUT]
- .cleanup::cleanup_old_tasks
- .events::TaskEventBus, task_event_bus
- .executors.image_executor::ImageTaskExecutor
- .executors.video_executor::VideoTaskExecutor
- .serializer::serialize_media_task
- .worker::TaskExecutor, TaskWorker

[OUTPUT]
- cleanup_old_tasks, ImageTaskExecutor, serialize_media_task, TaskEventBus, task_event_bus, TaskExecutor, TaskWorker, VideoTaskExecutor

[POS]
Task management domain in app/tasks/.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.tasks.cleanup import cleanup_old_tasks
    from app.tasks.events import TaskEventBus, task_event_bus
    from app.tasks.executors.image_executor import ImageTaskExecutor
    from app.tasks.executors.video_executor import VideoTaskExecutor
    from app.tasks.serializer import serialize_media_task
    from app.tasks.worker import TaskExecutor, TaskWorker

_EXPORTS: dict[str, tuple[str, str]] = {
    "ImageTaskExecutor": ("app.tasks.executors.image_executor", "ImageTaskExecutor"),
    "VideoTaskExecutor": ("app.tasks.executors.video_executor", "VideoTaskExecutor"),
    "TaskExecutor": ("app.tasks.worker", "TaskExecutor"),
    "TaskWorker": ("app.tasks.worker", "TaskWorker"),
    "TaskEventBus": ("app.tasks.events", "TaskEventBus"),
    "task_event_bus": ("app.tasks.events", "task_event_bus"),
    "cleanup_old_tasks": ("app.tasks.cleanup", "cleanup_old_tasks"),
    "serialize_media_task": ("app.tasks.serializer", "serialize_media_task"),
}

__all__ = [
    "ImageTaskExecutor",
    "VideoTaskExecutor",
    "TaskExecutor",
    "TaskWorker",
    "TaskEventBus",
    "task_event_bus",
    "cleanup_old_tasks",
    "serialize_media_task",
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
