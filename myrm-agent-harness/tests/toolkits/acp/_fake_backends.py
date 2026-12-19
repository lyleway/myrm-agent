"""The options a stand-in backend is handed by the pool, typed once for every stand-in that takes a turn."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypedDict

from myrm_agent_harness.toolkits.acp.context_brief import HistoryProvider
from myrm_agent_harness.toolkits.acp.mcp_servers import McpServerConfig
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import CliSessionStore, PermissionBroker, RuntimeBackend


class BackendTurnOptions(TypedDict, total=False):
    """The keyword options of ``RuntimeBackend.run_turn``; every key is optional there, so every key is here too."""

    mcp_servers: Sequence[McpServerConfig] | None
    images: list[str] | None
    roots: Sequence[str] | None
    permissions: PermissionBroker | None
    history: HistoryProvider | None


class DelegationTurnOptions(BackendTurnOptions, total=False):
    """The keyword options of ``DelegationPool.run_turn``: the backend's options, and the ``mode`` a caller picks."""

    mode: str


class SingleBackendPool(RuntimePool):
    """A pool that gives every turn, persistent or private, the one backend it was built with.

    ``lookups`` records each time the pool was asked for a backend, so a test can show that a turn
    was refused before any backend was reached.
    """

    def __init__(self, backend: RuntimeBackend) -> None:
        super().__init__(max_concurrent=1)
        self._backend = backend
        self.lookups: list[str] = []

    def get(self, name: str, workspace: str) -> RuntimeBackend:
        self.lookups.append(name)
        return self._backend

    def _new_backend(
        self, name: str, workspace: str, *, cli_session_store: CliSessionStore | None = None
    ) -> RuntimeBackend:
        self.lookups.append(name)
        return self._backend
