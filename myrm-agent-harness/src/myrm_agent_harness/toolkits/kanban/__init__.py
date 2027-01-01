"""Kanban multi-task scheduling toolkit.

Protocol-first design: the framework defines dispatch logic, CRUD management,
agent tools, and 2 protocols.  Concrete storage backends and task runners
are injected by the application layer.

Provides:
- KanbanDispatcher: event-driven multi-task scheduler with heartbeat/zombie/auto-block
- KanbanStore: persistence protocol (boards, tasks, claims, runs, events)
- TaskRunner: task execution protocol
- InMemoryKanbanStore: built-in in-memory store for development and testing
- build_task_context: worker context assembly helper for TaskRunner implementors
- Domain types: KanbanBoard, KanbanTask, TaskEdge, TaskStatus, TaskPriority, BlockKind,
  BoardSettings, TaskClaim, TaskRun, TaskRunOutcome, TaskEvent, TaskEventKind
- create_kanban_tools: agent tool factory
- get_worker_lifecycle_guidance: pure function for worker system prompt injection

[INPUT]
- .dispatch_gate::DispatchGate (POS: The question asked before a READY task is claimed.)
- .dispatcher::KanbanDispatcher (POS: Event-driven multi-task scheduler.)
- .kanban_agent_tools::create_kanban_tools (POS: Agent tools for kanban task management.)
- .protocols (POS: Protocols for the kanban toolkit.)
- .stores::InMemoryKanbanStore (POS: In-memory KanbanStore implementation.)
- .types (POS: Kanban domain types.)

[OUTPUT]
- KanbanDispatcher, KanbanStore, TaskRunner, DispatchGate: core components
- InMemoryKanbanStore: built-in reference store
- Domain types: KanbanBoard, KanbanTask, TaskEdge, TaskStatus, TaskPriority,
  BoardSettings, TaskClaim, TaskRun, TaskRunOutcome, TaskEvent, TaskEventKind
- create_kanban_tools: agent tool factory
- get_worker_lifecycle_guidance: worker lifecycle guidance generator

[POS]
Kanban toolkit entry point. Aggregates dispatcher, protocols, built-in
implementations, and data models for the protocol-first kanban framework.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.kanban.context_builder import build_multimodal_query, build_task_context
    from myrm_agent_harness.toolkits.kanban.diagnostics import (
        DiagnosticAction,
        DiagnosticContext,
        DiagnosticEngine,
        DiagnosticRule,
        TaskDiagnostic,
        TaskDiagnosticSeverity,
    )
    from myrm_agent_harness.toolkits.kanban.dispatch_gate import DispatchGate
    from myrm_agent_harness.toolkits.kanban.dispatcher import KanbanDispatcher
    from myrm_agent_harness.toolkits.kanban.kanban_agent_tools import (
        KanbanToolMode,
        create_kanban_tools,
        get_worker_lifecycle_guidance,
    )
    from myrm_agent_harness.toolkits.kanban.protocols import KanbanStore, SpecifyOutcome, TaskRunner, TaskSpecifier
    from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
    from myrm_agent_harness.toolkits.kanban.types import (
        BlockKind,
        BoardSettings,
        KanbanBoard,
        KanbanTask,
        TaskAttachment,
        TaskClaim,
        TaskEdge,
        TaskEvent,
        TaskEventKind,
        TaskExecutionOutcome,
        TaskExecutionResult,
        TaskPriority,
        TaskRun,
        TaskRunOutcome,
        TaskStatus,
        TaskTimeoutError,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "BlockKind": ("myrm_agent_harness.toolkits.kanban.types", "BlockKind"),
    "BoardSettings": ("myrm_agent_harness.toolkits.kanban.types", "BoardSettings"),
    "DiagnosticAction": ("myrm_agent_harness.toolkits.kanban.diagnostics", "DiagnosticAction"),
    "DiagnosticContext": ("myrm_agent_harness.toolkits.kanban.diagnostics", "DiagnosticContext"),
    "DiagnosticEngine": ("myrm_agent_harness.toolkits.kanban.diagnostics", "DiagnosticEngine"),
    "DiagnosticRule": ("myrm_agent_harness.toolkits.kanban.diagnostics", "DiagnosticRule"),
    "DispatchGate": ("myrm_agent_harness.toolkits.kanban.dispatch_gate", "DispatchGate"),
    "InMemoryKanbanStore": ("myrm_agent_harness.toolkits.kanban.stores", "InMemoryKanbanStore"),
    "KanbanBoard": ("myrm_agent_harness.toolkits.kanban.types", "KanbanBoard"),
    "KanbanDispatcher": ("myrm_agent_harness.toolkits.kanban.dispatcher", "KanbanDispatcher"),
    "KanbanStore": ("myrm_agent_harness.toolkits.kanban.protocols", "KanbanStore"),
    "KanbanTask": ("myrm_agent_harness.toolkits.kanban.types", "KanbanTask"),
    "KanbanToolMode": ("myrm_agent_harness.toolkits.kanban.kanban_agent_tools", "KanbanToolMode"),
    "SpecifyOutcome": ("myrm_agent_harness.toolkits.kanban.protocols", "SpecifyOutcome"),
    "TaskAttachment": ("myrm_agent_harness.toolkits.kanban.types", "TaskAttachment"),
    "TaskClaim": ("myrm_agent_harness.toolkits.kanban.types", "TaskClaim"),
    "TaskDiagnostic": ("myrm_agent_harness.toolkits.kanban.diagnostics", "TaskDiagnostic"),
    "TaskDiagnosticSeverity": ("myrm_agent_harness.toolkits.kanban.diagnostics", "TaskDiagnosticSeverity"),
    "TaskEdge": ("myrm_agent_harness.toolkits.kanban.types", "TaskEdge"),
    "TaskEvent": ("myrm_agent_harness.toolkits.kanban.types", "TaskEvent"),
    "TaskEventKind": ("myrm_agent_harness.toolkits.kanban.types", "TaskEventKind"),
    "TaskExecutionOutcome": ("myrm_agent_harness.toolkits.kanban.types", "TaskExecutionOutcome"),
    "TaskExecutionResult": ("myrm_agent_harness.toolkits.kanban.types", "TaskExecutionResult"),
    "TaskPriority": ("myrm_agent_harness.toolkits.kanban.types", "TaskPriority"),
    "TaskRun": ("myrm_agent_harness.toolkits.kanban.types", "TaskRun"),
    "TaskRunOutcome": ("myrm_agent_harness.toolkits.kanban.types", "TaskRunOutcome"),
    "TaskRunner": ("myrm_agent_harness.toolkits.kanban.protocols", "TaskRunner"),
    "TaskSpecifier": ("myrm_agent_harness.toolkits.kanban.protocols", "TaskSpecifier"),
    "TaskStatus": ("myrm_agent_harness.toolkits.kanban.types", "TaskStatus"),
    "TaskTimeoutError": ("myrm_agent_harness.toolkits.kanban.types", "TaskTimeoutError"),
    "build_multimodal_query": ("myrm_agent_harness.toolkits.kanban.context_builder", "build_multimodal_query"),
    "build_task_context": ("myrm_agent_harness.toolkits.kanban.context_builder", "build_task_context"),
    "create_kanban_tools": ("myrm_agent_harness.toolkits.kanban.kanban_agent_tools", "create_kanban_tools"),
    "get_worker_lifecycle_guidance": ("myrm_agent_harness.toolkits.kanban.kanban_agent_tools", "get_worker_lifecycle_guidance"),
}

__all__ = [
    "BlockKind",
    "BoardSettings",
    "DiagnosticAction",
    "DiagnosticContext",
    "DiagnosticEngine",
    "DiagnosticRule",
    "DispatchGate",
    "InMemoryKanbanStore",
    "KanbanBoard",
    "KanbanDispatcher",
    "KanbanStore",
    "KanbanTask",
    "KanbanToolMode",
    "SpecifyOutcome",
    "TaskAttachment",
    "TaskClaim",
    "TaskDiagnostic",
    "TaskDiagnosticSeverity",
    "TaskEdge",
    "TaskEvent",
    "TaskEventKind",
    "TaskExecutionOutcome",
    "TaskExecutionResult",
    "TaskPriority",
    "TaskRun",
    "TaskRunOutcome",
    "TaskRunner",
    "TaskSpecifier",
    "TaskStatus",
    "TaskTimeoutError",
    "build_multimodal_query",
    "build_task_context",
    "create_kanban_tools",
    "get_worker_lifecycle_guidance",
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
