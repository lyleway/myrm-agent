"""Which RuntimeBackend runs a registered agent: the backend class that the ``backend_type`` of its config names.

[INPUT]
- myrm_agent_harness.toolkits.acp.types::CliSessionStore, RuntimeBackend, RuntimeConfig (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module)
- myrm_agent_harness.toolkits.acp.runtime.*::AcpRuntime, CliRuntime, CodexRuntime (POS: runtime backend implementations, each imported only when its backend type is created)

[OUTPUT]
- create_runtime: the RuntimeBackend of a registered config, for the workspace it runs in

[POS]
Backend construction for RuntimePool: the one place that maps a config's backend_type to its backend class.
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.acp.types import CliSessionStore, RuntimeBackend, RuntimeConfig


def create_runtime(
    name: str,
    config: RuntimeConfig,
    *,
    workspace: str,
    cli_session_store: CliSessionStore | None = None,
) -> RuntimeBackend:
    """Factory: create the appropriate RuntimeBackend based on config.backend_type."""
    if config.backend_type == "acp":
        from myrm_agent_harness.toolkits.acp.runtime.acp.runtime import AcpRuntime

        return AcpRuntime(name, config, workspace=workspace, session_store=cli_session_store)

    if config.backend_type == "cli":
        from myrm_agent_harness.toolkits.acp.runtime.cli.runtime import CliRuntime

        return CliRuntime(name, config, workspace=workspace, session_store=cli_session_store)

    if config.backend_type == "app_server":
        from myrm_agent_harness.toolkits.acp.runtime.codex.runtime import CodexRuntime

        return CodexRuntime(name, config, workspace=workspace, session_store=cli_session_store)

    msg = f"Unknown backend_type: {config.backend_type!r}"
    raise ValueError(msg)
