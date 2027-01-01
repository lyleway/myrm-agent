"""Code execution module for Agent-in-Sandbox architecture.

Provides code execution capabilities within the current container environment.

Core components:
- ExecutionMode, ExecutionConfig: execution configuration
- CodeExecutor, LocalExecutor: code execution engines
- ExecutionContext, ExecutionResult: execution I/O models
- ExecutionMetrics: cumulative execution statistics
- Workspace, WorkspaceService: session workspace management
- create_workspace_service(): workspace service factory (**required** aggregate ``root_dir``)


[INPUT]
- code_execution.config (POS: code execution configuration layer)
- code_execution.executors (POS: code executor implementations)
- code_execution.factory::create_executor (POS: code executor factory)
- code_execution.workspace (POS: session workspace management)

[OUTPUT]
- ExecutionConfig, ExecutionMode, LocalExecutionConfig, get_execution_config: config types
- CodeExecutor, CodeExecutorMiddleware, LocalExecutor: executor classes
- ExecutionContext, ExecutionResult, ExecutionMetrics: execution I/O models
- MCPConfigItem: MCP server limits an executor reads
- classify_execution_error, get_executor, require_executor, set_executor: executor utilities
- create_executor: executor factory function
- Workspace, WorkspaceService, WorkspaceStatus, create_workspace_service: workspace management

[POS]
Code execution toolkit entry point. Aggregates execution configuration, executor implementations,
workspace management, and factory functions for the Agent-in-Sandbox architecture.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.config import (
        ExecutionConfig,
        ExecutionMode,
        LocalExecutionConfig,
        get_execution_config,
    )
    from myrm_agent_harness.toolkits.code_execution.executors import (
        CodeExecutor,
        CodeExecutorMiddleware,
        ExecutionContext,
        ExecutionMetrics,
        ExecutionResult,
        LocalExecutor,
        MCPConfigItem,
        classify_execution_error,
        get_executor,
        require_executor,
        set_executor,
    )
    from myrm_agent_harness.toolkits.code_execution.factory import create_executor
    from myrm_agent_harness.toolkits.code_execution.git_digest import (
        RepoCommitItem,
        RepoHistoryEvidenceDigest,
        RepoSyncDecision,
        evaluate_repo_sync_policy,
        extract_repo_history_digest,
    )
    from myrm_agent_harness.toolkits.code_execution.sandbox_snapshot import (
        SandboxBootstrapSnapshot,
        format_bootstrap_snapshot_xml,
        generate_sandbox_bootstrap_snapshot,
    )
    from myrm_agent_harness.toolkits.code_execution.workspace import (
        Workspace,
        WorkspaceService,
        WorkspaceStatus,
        create_workspace_service,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "CodeExecutor": ("myrm_agent_harness.toolkits.code_execution.executors", "CodeExecutor"),
    "CodeExecutorMiddleware": ("myrm_agent_harness.toolkits.code_execution.executors", "CodeExecutorMiddleware"),
    "ExecutionConfig": ("myrm_agent_harness.toolkits.code_execution.config", "ExecutionConfig"),
    "ExecutionContext": ("myrm_agent_harness.toolkits.code_execution.executors", "ExecutionContext"),
    "ExecutionMetrics": ("myrm_agent_harness.toolkits.code_execution.executors", "ExecutionMetrics"),
    "ExecutionMode": ("myrm_agent_harness.toolkits.code_execution.config", "ExecutionMode"),
    "ExecutionResult": ("myrm_agent_harness.toolkits.code_execution.executors", "ExecutionResult"),
    "LocalExecutionConfig": ("myrm_agent_harness.toolkits.code_execution.config", "LocalExecutionConfig"),
    "LocalExecutor": ("myrm_agent_harness.toolkits.code_execution.executors", "LocalExecutor"),
    "MCPConfigItem": ("myrm_agent_harness.toolkits.code_execution.executors", "MCPConfigItem"),
    "Workspace": ("myrm_agent_harness.toolkits.code_execution.workspace", "Workspace"),
    "WorkspaceService": ("myrm_agent_harness.toolkits.code_execution.workspace", "WorkspaceService"),
    "WorkspaceStatus": ("myrm_agent_harness.toolkits.code_execution.workspace", "WorkspaceStatus"),
    "classify_execution_error": ("myrm_agent_harness.toolkits.code_execution.executors", "classify_execution_error"),
    "create_executor": ("myrm_agent_harness.toolkits.code_execution.factory", "create_executor"),
    "create_workspace_service": ("myrm_agent_harness.toolkits.code_execution.workspace", "create_workspace_service"),
    "get_execution_config": ("myrm_agent_harness.toolkits.code_execution.config", "get_execution_config"),
    "RepoCommitItem": ("myrm_agent_harness.toolkits.code_execution.git_digest", "RepoCommitItem"),
    "RepoHistoryEvidenceDigest": ("myrm_agent_harness.toolkits.code_execution.git_digest", "RepoHistoryEvidenceDigest"),
    "RepoSyncDecision": ("myrm_agent_harness.toolkits.code_execution.git_digest", "RepoSyncDecision"),
    "extract_repo_history_digest": ("myrm_agent_harness.toolkits.code_execution.git_digest", "extract_repo_history_digest"),
    "evaluate_repo_sync_policy": ("myrm_agent_harness.toolkits.code_execution.git_digest", "evaluate_repo_sync_policy"),
    "get_executor": ("myrm_agent_harness.toolkits.code_execution.executors", "get_executor"),
    "require_executor": ("myrm_agent_harness.toolkits.code_execution.executors", "require_executor"),
    "set_executor": ("myrm_agent_harness.toolkits.code_execution.executors", "set_executor"),
    "SandboxBootstrapSnapshot": ("myrm_agent_harness.toolkits.code_execution.sandbox_snapshot", "SandboxBootstrapSnapshot"),
    "generate_sandbox_bootstrap_snapshot": ("myrm_agent_harness.toolkits.code_execution.sandbox_snapshot", "generate_sandbox_bootstrap_snapshot"),
    "format_bootstrap_snapshot_xml": ("myrm_agent_harness.toolkits.code_execution.sandbox_snapshot", "format_bootstrap_snapshot_xml"),
}

__all__ = [
    "CodeExecutor",
    "CodeExecutorMiddleware",
    "ExecutionConfig",
    "ExecutionContext",
    "ExecutionMetrics",
    "ExecutionMode",
    "ExecutionResult",
    "LocalExecutionConfig",
    "LocalExecutor",
    "MCPConfigItem",
    "Workspace",
    "WorkspaceService",
    "WorkspaceStatus",
    "classify_execution_error",
    "create_executor",
    "create_workspace_service",
    "get_execution_config",
    "RepoCommitItem",
    "RepoHistoryEvidenceDigest",
    "RepoSyncDecision",
    "extract_repo_history_digest",
    "evaluate_repo_sync_policy",
    "get_executor",
    "require_executor",
    "set_executor",
    "SandboxBootstrapSnapshot",
    "generate_sandbox_bootstrap_snapshot",
    "format_bootstrap_snapshot_xml",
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
