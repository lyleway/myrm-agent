"""Observers module.

处理文件变更通知。

[INPUT]
- myrm_agent_harness.agent.meta_tools.file_ops.observers.artifact_observer::ArtifactObserver (POS: artifact change observer)
- myrm_agent_harness.agent.meta_tools.file_ops.observers.base::FileOperationObserver (POS: observer protocol)
- myrm_agent_harness.agent.meta_tools.file_ops.observers.diff_collector::DiffCollectorObserver (POS: diff collector)
- myrm_agent_harness.agent.meta_tools.file_ops.observers.observer_manager::ObserverManager (POS: observer fan-out)
- myrm_agent_harness.agent.meta_tools.file_ops.observers.tracker_observer::TrackerObserver (POS: file tracker)

[OUTPUT]
- ArtifactObserver, FileOperationObserver, DiffCollectorObserver, ObserverManager, TrackerObserver: lazy re-exports

[POS]
Package facade for file-operation observers; submodules load on first attribute access.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.meta_tools.file_ops.observers.artifact_observer import ArtifactObserver
    from myrm_agent_harness.agent.meta_tools.file_ops.observers.base import FileOperationObserver
    from myrm_agent_harness.agent.meta_tools.file_ops.observers.diff_collector import DiffCollectorObserver
    from myrm_agent_harness.agent.meta_tools.file_ops.observers.observer_manager import ObserverManager
    from myrm_agent_harness.agent.meta_tools.file_ops.observers.tracker_observer import TrackerObserver

_EXPORTS: dict[str, tuple[str, str]] = {
    "ArtifactObserver": ("myrm_agent_harness.agent.meta_tools.file_ops.observers.artifact_observer", "ArtifactObserver"),
    "DiffCollectorObserver": ("myrm_agent_harness.agent.meta_tools.file_ops.observers.diff_collector", "DiffCollectorObserver"),
    "FileOperationObserver": ("myrm_agent_harness.agent.meta_tools.file_ops.observers.base", "FileOperationObserver"),
    "ObserverManager": ("myrm_agent_harness.agent.meta_tools.file_ops.observers.observer_manager", "ObserverManager"),
    "TrackerObserver": ("myrm_agent_harness.agent.meta_tools.file_ops.observers.tracker_observer", "TrackerObserver"),
}

__all__ = [
    "ArtifactObserver",
    "DiffCollectorObserver",
    "FileOperationObserver",
    "ObserverManager",
    "TrackerObserver",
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
