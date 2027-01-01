"""Agent runtime infrastructure for single-instance execution.

Provides resource management, context lifecycle, storage quota, and monitoring
for a single Agent instance. Follows the framework's three core responsibilities:
resource management, performance optimization, and self-protection.

Subpackages:
- context/: Context lifecycle — cleanup, config, metrics, tracking, reading, offload
- checkpointing/: Checkpointer factory
- events/: Runtime event bus
- cognitive_clock/: Cooperative pause signals for background work
- maintenance/: Global adaptive maintenance scheduling
- quota/: Storage quota management
- install_guard/: Dual-wheel install readiness
- diagnostics/: Doctor and compliance self-audit
- survival/: Memory pressure, resource monitor, startup timing
- paths/: Execution path constants and compression
- artifacts/: Checkpointer protocol
- deps/: Lazy optional dependency install
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.runtime.cognitive_clock import (
        CooperativePauseSignal,
        PauseRequestedError,
        get_global_pause_signal,
    )
    from myrm_agent_harness.runtime.context import (
        ContextCleanupScheduler,
        ContextMetrics,
        FileAccessTracker,
        TransparentFileReader,
        cleanup_context_files_async,
        cleanup_context_files_local,
        cleanup_orphan_context_files,
        cleanup_orphan_context_files_async,
        create_compress_offload_callback,
        get_context_metrics,
        get_file_access_tracker,
        read_context_file_async,
        read_context_file_sync,
        set_context_metrics,
    )
    from myrm_agent_harness.runtime.deps import lazy_deps
    from myrm_agent_harness.runtime.events import BaseEvent, EventBus, IdleTaskProgressEvent, get_event_bus
    from myrm_agent_harness.runtime.maintenance import (
        AgentHealthScore,
        CapacityDenial,
        CapacityTicket,
        DeviceLoadSensor,
        GlobalAdaptiveScheduler,
        MaintenanceTaskType,
        SaaSLoadSensor,
        SystemLoadLevel,
        SystemLoadSnapshot,
        get_maintenance_scheduler,
        init_maintenance_scheduler,
    )
    from myrm_agent_harness.runtime.paths.archive_paths import get_compacted_output_path
    from myrm_agent_harness.runtime.paths.execution_paths import (
        ensure_context_dir_exists,
        get_context_session_dir,
        get_workspace_relative_path,
    )
    from myrm_agent_harness.runtime.quota import QuotaExceededError, SimpleStorageQuotaManager, StorageQuotaChecker
    from myrm_agent_harness.runtime.survival.memory_pressure import (
        MemoryPressureMonitor,
        PressureConfig,
        PressureEvent,
        PressureLevel,
        PressureSubscriber,
        get_memory_pressure_monitor,
        init_memory_pressure_monitor,
    )
    from myrm_agent_harness.runtime.survival.resource_monitor import ResourceMonitor

_EXPORTS: dict[str, tuple[str, str]] = {
    "AgentHealthScore": ("myrm_agent_harness.runtime.maintenance", "AgentHealthScore"),
    "BaseEvent": ("myrm_agent_harness.runtime.events", "BaseEvent"),
    "CapacityDenial": ("myrm_agent_harness.runtime.maintenance", "CapacityDenial"),
    "CapacityTicket": ("myrm_agent_harness.runtime.maintenance", "CapacityTicket"),
    "CooperativePauseSignal": ("myrm_agent_harness.runtime.cognitive_clock", "CooperativePauseSignal"),
    "ContextCleanupScheduler": ("myrm_agent_harness.runtime.context", "ContextCleanupScheduler"),
    "ContextMetrics": ("myrm_agent_harness.runtime.context", "ContextMetrics"),
    "DeviceLoadSensor": ("myrm_agent_harness.runtime.maintenance", "DeviceLoadSensor"),
    "EventBus": ("myrm_agent_harness.runtime.events", "EventBus"),
    "FileAccessTracker": ("myrm_agent_harness.runtime.context", "FileAccessTracker"),
    "GlobalAdaptiveScheduler": ("myrm_agent_harness.runtime.maintenance", "GlobalAdaptiveScheduler"),
    "IdleTaskProgressEvent": ("myrm_agent_harness.runtime.events", "IdleTaskProgressEvent"),
    "lazy_deps": ("myrm_agent_harness.runtime.deps", "lazy_deps"),
    "MaintenanceTaskType": ("myrm_agent_harness.runtime.maintenance", "MaintenanceTaskType"),
    "MemoryPressureMonitor": ("myrm_agent_harness.runtime.survival.memory_pressure", "MemoryPressureMonitor"),
    "PressureConfig": ("myrm_agent_harness.runtime.survival.memory_pressure", "PressureConfig"),
    "PressureEvent": ("myrm_agent_harness.runtime.survival.memory_pressure", "PressureEvent"),
    "PressureLevel": ("myrm_agent_harness.runtime.survival.memory_pressure", "PressureLevel"),
    "PressureSubscriber": ("myrm_agent_harness.runtime.survival.memory_pressure", "PressureSubscriber"),
    "QuotaExceededError": ("myrm_agent_harness.runtime.quota", "QuotaExceededError"),
    "PauseRequestedError": ("myrm_agent_harness.runtime.cognitive_clock", "PauseRequestedError"),
    "ResourceMonitor": ("myrm_agent_harness.runtime.survival.resource_monitor", "ResourceMonitor"),
    "SaaSLoadSensor": ("myrm_agent_harness.runtime.maintenance", "SaaSLoadSensor"),
    "SimpleStorageQuotaManager": ("myrm_agent_harness.runtime.quota", "SimpleStorageQuotaManager"),
    "StorageQuotaChecker": ("myrm_agent_harness.runtime.quota", "StorageQuotaChecker"),
    "SystemLoadLevel": ("myrm_agent_harness.runtime.maintenance", "SystemLoadLevel"),
    "SystemLoadSnapshot": ("myrm_agent_harness.runtime.maintenance", "SystemLoadSnapshot"),
    "TransparentFileReader": ("myrm_agent_harness.runtime.context", "TransparentFileReader"),
    "cleanup_context_files_async": ("myrm_agent_harness.runtime.context", "cleanup_context_files_async"),
    "cleanup_context_files_local": ("myrm_agent_harness.runtime.context", "cleanup_context_files_local"),
    "cleanup_orphan_context_files": ("myrm_agent_harness.runtime.context", "cleanup_orphan_context_files"),
    "cleanup_orphan_context_files_async": ("myrm_agent_harness.runtime.context", "cleanup_orphan_context_files_async"),
    "create_compress_offload_callback": ("myrm_agent_harness.runtime.context", "create_compress_offload_callback"),
    "ensure_context_dir_exists": ("myrm_agent_harness.runtime.paths.execution_paths", "ensure_context_dir_exists"),
    "get_compacted_output_path": ("myrm_agent_harness.runtime.paths.archive_paths", "get_compacted_output_path"),
    "get_context_metrics": ("myrm_agent_harness.runtime.context", "get_context_metrics"),
    "get_context_session_dir": ("myrm_agent_harness.runtime.paths.execution_paths", "get_context_session_dir"),
    "get_event_bus": ("myrm_agent_harness.runtime.events", "get_event_bus"),
    "get_file_access_tracker": ("myrm_agent_harness.runtime.context", "get_file_access_tracker"),
    "get_global_pause_signal": ("myrm_agent_harness.runtime.cognitive_clock", "get_global_pause_signal"),
    "get_maintenance_scheduler": ("myrm_agent_harness.runtime.maintenance", "get_maintenance_scheduler"),
    "get_memory_pressure_monitor": ("myrm_agent_harness.runtime.survival.memory_pressure", "get_memory_pressure_monitor"),
    "get_workspace_relative_path": ("myrm_agent_harness.runtime.paths.execution_paths", "get_workspace_relative_path"),
    "init_maintenance_scheduler": ("myrm_agent_harness.runtime.maintenance", "init_maintenance_scheduler"),
    "init_memory_pressure_monitor": ("myrm_agent_harness.runtime.survival.memory_pressure", "init_memory_pressure_monitor"),
    "read_context_file_async": ("myrm_agent_harness.runtime.context", "read_context_file_async"),
    "read_context_file_sync": ("myrm_agent_harness.runtime.context", "read_context_file_sync"),
    "set_context_metrics": ("myrm_agent_harness.runtime.context", "set_context_metrics"),
}

__all__ = [
    "AgentHealthScore",
    "BaseEvent",
    "CapacityDenial",
    "CapacityTicket",
    "CooperativePauseSignal",
    "ContextCleanupScheduler",
    "ContextMetrics",
    "DeviceLoadSensor",
    "EventBus",
    "FileAccessTracker",
    "GlobalAdaptiveScheduler",
    "IdleTaskProgressEvent",
    "lazy_deps",
    "MaintenanceTaskType",
    "MemoryPressureMonitor",
    "PressureConfig",
    "PressureEvent",
    "PressureLevel",
    "PressureSubscriber",
    "QuotaExceededError",
    "PauseRequestedError",
    "ResourceMonitor",
    "SaaSLoadSensor",
    "SimpleStorageQuotaManager",
    "StorageQuotaChecker",
    "SystemLoadLevel",
    "SystemLoadSnapshot",
    "TransparentFileReader",
    "cleanup_context_files_async",
    "cleanup_context_files_local",
    "cleanup_orphan_context_files",
    "cleanup_orphan_context_files_async",
    "create_compress_offload_callback",
    "ensure_context_dir_exists",
    "get_compacted_output_path",
    "get_context_metrics",
    "get_context_session_dir",
    "get_event_bus",
    "get_file_access_tracker",
    "get_global_pause_signal",
    "get_maintenance_scheduler",
    "get_memory_pressure_monitor",
    "get_workspace_relative_path",
    "init_maintenance_scheduler",
    "init_memory_pressure_monitor",
    "read_context_file_async",
    "read_context_file_sync",
    "set_context_metrics",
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
