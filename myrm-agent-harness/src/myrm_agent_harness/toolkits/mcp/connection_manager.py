"""MCP connection manager — persistent warm-session pool.

Architecture:
- Global singleton, initialized at app startup, cleaned up at process exit
- One :class:`MCPConnection` per distinct pool key (``pool_key``); each holds one
  :class:`MCPSessionActor` per server (a warm, already-initialized session)
- Per-``config_hash`` singleflight creation locks so distinct MCP servers spawn
  in parallel without head-of-line blocking, bounded by a process-wide spawn
  semaphore
- Exponential startup backoff circuit breaker (``MCPStartupBackoff``)
- Starts that failed slowly are retried by a background probe (``StartupProbes``) for callers that can go on without
  the server
- Transparent cross-TTL proxy tool rebinding via ``actor_resolver``

[INPUT]
- client::MCPServerConfigProtocol, auth_flow::static_headers (POS: MCP client layer; the headers every request carries)
- session_actor::MCPSessionActor (POS: MCP persistent-session layer)
- placeholders::resolve_stdio_launch (POS: MCP stdio env/cwd/placeholder resolution)
- connection_pool_types (POS: ConnectionStatus, ConnectionMetrics, MCPConnection, MCPStartupBackoff)
- startup_probe::StartupProbes (POS: Internal support module for ``connection_manager.py``; the background retries of the servers whose last start failed slowly)
- pool_key::pool_key (POS: MCP connection pool layer; names the warm connection a config shares)
- auth_state::MCPAuthState (POS: MCP auth layer; whether a server refuses the credentials its transport presents, fed by the status of the transport's responses)
- connection_status::describe_server_runtime (POS: Internal support module for ``connection_manager.py``; the runtime state one server reports)

[OUTPUT]
- MCPConnection: warm per-config connection
- MCPConnectionManager: persistent pool with per-hash singleflight, startup backoff, slow-failure deferral, and TTL recycling
- get_mcp_connection_manager(): global singleton accessor
- get_mcp_connection(): acquire a pooled connection for a config

[POS]
MCP connection pool layer. Manages persistent MCP sessions with health
monitoring and TTL recycling, delivering true per-call connection reuse.
"""

from __future__ import annotations

import asyncio
import logging
import time
import weakref
from contextlib import suppress
from typing import TYPE_CHECKING

from .auth_state import MCPAuthState
from .connection_pool_types import (
    ConnectionMetrics,
    ConnectionStatus,
    MCPConnection,
    MCPServerState,
    MCPStartupBackoff,
)
from .connection_status import describe_server_runtime
from .pool_key import pool_key
from .startup_probe import StartupProbes

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .client import MCPServerConfigProtocol
    from .session_actor import MCPSessionActor
    from .session_actor_types import MCPActorResolver

logger = logging.getLogger(__name__)

_MAX_CONCURRENT_SPAWNS = 8
_DEFAULT_CONNECT_TIMEOUT = 15.0


def _connect_limit(config: Sequence[MCPServerConfigProtocol]) -> float:
    """The longest connect limit among *config*: a start that failed after taking this long was a slow one."""
    limits = (getattr(cfg, "connect_timeout", _DEFAULT_CONNECT_TIMEOUT) for cfg in config)
    return max(limits, default=_DEFAULT_CONNECT_TIMEOUT)


class MCPConnectionManager:
    """Global singleton pool of warm MCP connections."""

    _instance: MCPConnectionManager | None = None
    _init_lock = asyncio.Lock()

    def __init__(self, ttl: int = 600, cleanup_interval: int = 60) -> None:
        self._connections: dict[str, MCPConnection] = {}
        self._ttl = ttl
        self._cleanup_interval = cleanup_interval
        self._cleanup_task: asyncio.Task[None] | None = None
        self._started = False
        self._create_lock = asyncio.Lock()
        self._create_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
        self._spawn_semaphore: asyncio.Semaphore | None = None
        self._create_lock_loop: asyncio.AbstractEventLoop | None = None
        self._backoff = MCPStartupBackoff()
        self._probes = StartupProbes()
        self._auth_states: dict[str, MCPAuthState] = {}
        logger.info("[MCPConnectionManager] Initialized")

    def _sync_loop_primitives(self) -> None:
        """Reset loop-bound locks and semaphores when the running event loop changes."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._create_lock_loop is not loop:
            self._create_lock = asyncio.Lock()
            self._create_locks.clear()
            self._spawn_semaphore = asyncio.Semaphore(_MAX_CONCURRENT_SPAWNS)
            self._create_lock_loop = loop

    def _get_create_lock(self, config_hash: str | None = None) -> asyncio.Lock:
        """Return a per-``config_hash`` singleflight creation lock bound to the running loop."""
        self._sync_loop_primitives()
        if config_hash is None:
            return self._create_lock
        lock = self._create_locks.get(config_hash)
        if lock is None:
            lock = asyncio.Lock()
            self._create_locks[config_hash] = lock
        return lock

    def _get_spawn_semaphore(self) -> asyncio.Semaphore:
        """Return a loop-bound semaphore capping concurrent server startups."""
        self._sync_loop_primitives()
        if self._spawn_semaphore is None:
            self._spawn_semaphore = asyncio.Semaphore(_MAX_CONCURRENT_SPAWNS)
        return self._spawn_semaphore

    def _ensure_cleanup_running(self) -> None:
        """Restart the TTL cleanup task if it died with a previous event loop."""
        if not self._started:
            return
        task = self._cleanup_task
        if task is None or task.done():
            with suppress(RuntimeError):
                self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    @classmethod
    async def get_instance(cls) -> MCPConnectionManager:
        """Return the global singleton, starting it on first access."""
        if cls._instance is None:
            async with cls._init_lock:
                if cls._instance is None:
                    cls._instance = cls()
                    await cls._instance.start()
        return cls._instance

    @classmethod
    def peek_instance(cls) -> MCPConnectionManager | None:
        """Return the global singleton if one exists, without creating it (status reads must not start a pool)."""
        return cls._instance

    def auth_state_for(self, server_name: str) -> MCPAuthState:
        """The refusal state every session of *server_name* shares, kept after the session that met a refusal is gone."""
        state = self._auth_states.get(server_name)
        if state is None:
            state = self._auth_states[server_name] = MCPAuthState(server_name)
        return state

    def needs_authorization(self, server_name: str) -> bool:
        """True while the server's latest response refused our credentials, whether or not a session is alive."""
        state = self._auth_states.get(server_name)
        return state is not None and state.required

    def servers_needing_authorization(self) -> list[str]:
        """Names of every server whose latest response refused our credentials."""
        return [name for name, state in self._auth_states.items() if state.required]

    async def start(self) -> None:
        """Start the background TTL cleanup loop."""
        if self._started:
            return
        self._started = True
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())
        logger.info("[MCPConnectionManager] Cleanup task started")

    async def stop(self) -> None:
        """Stop the cleanup loop and close all connections."""
        if not self._started:
            return
        self._started = False
        if self._cleanup_task:
            self._cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._cleanup_task
            self._cleanup_task = None
        await self.close_all()
        logger.info("[MCPConnectionManager] Stopped")

    async def get_connection(
        self,
        config: Sequence[MCPServerConfigProtocol],
        *,
        defer_slow_failures: bool = False,
    ) -> MCPConnection:
        """Get (or lazily create) the warm connection for ``config``.

        ``defer_slow_failures`` is for callers that can go on without the server: a config whose latest start failed
        after taking its connect limit is refused at once while a background probe retries it, and the first call
        after the probe succeeded finds it warm. A caller that needs the server now, a tool call, starts it itself.
        """
        self._ensure_cleanup_running()
        config_hash = pool_key(config)

        existing = self._connections.get(config_hash)
        if existing is not None:
            if not existing.is_bound_to_current_loop():
                logger.info(
                    "[MCPConnectionManager] Event loop changed; rebuilding connection %s",
                    config_hash[:16],
                )
                self._connections.pop(config_hash, None)
            elif await existing.health_check():
                logger.info(
                    "[MCPConnectionManager] Reusing connection %s (used %d, age %ds)",
                    config_hash[:16],
                    existing.metrics.use_count,
                    int(time.time() - existing.metrics.created_at),
                )
                return existing
            else:
                logger.warning(
                    "[MCPConnectionManager] Connection unhealthy, recreating: %s",
                    config_hash[:16],
                )
                await existing.close()
                self._connections.pop(config_hash, None)

        if defer_slow_failures:
            self._probes.defer_slow_failure(config_hash, self._backoff, lambda: self.get_connection(list(config)))

        async with self._get_create_lock(config_hash):
            existing = self._connections.get(config_hash)
            if existing is not None and existing.is_bound_to_current_loop() and await existing.health_check():
                return existing
            self._backoff.check_allowed(config_hash)
            async with self._get_spawn_semaphore():
                started = time.monotonic()
                try:
                    conn = await self._create_connection(config, config_hash)
                except Exception as exc:
                    slow = time.monotonic() - started >= _connect_limit(config)
                    self._backoff.record_failure(config_hash, str(exc), tuple(cfg.name for cfg in config), slow=slow)
                    raise
                self._backoff.record_success(config_hash)
                return conn

    def _make_actor_resolver(
        self,
        config: Sequence[MCPServerConfigProtocol],
        server_name: str,
    ) -> MCPActorResolver:
        """Build a lazy resolver that re-acquires a warm actor after TTL eviction."""
        config_snapshot = list(config)

        async def _resolve() -> MCPSessionActor | None:
            conn = await self.get_connection(config_snapshot)
            return conn._resolve_actor(server_name)

        return _resolve

    async def _create_connection(
        self,
        config: Sequence[MCPServerConfigProtocol],
        config_hash: str,
    ) -> MCPConnection:
        """Spin up one warm session actor per server and pool the connection."""
        from .auth_flow import static_headers
        from .session_actor import MCPSessionActor

        logger.info("[MCPConnectionManager] Creating connection: %s", config_hash[:16])

        spawned_actors: list[MCPSessionActor] = []

        async def _spawn(cfg: MCPServerConfigProtocol) -> tuple[str, MCPSessionActor]:
            from .placeholders import resolve_stdio_launch

            extra_params = getattr(cfg, "extra_params", None)
            command, args, stdio_env, stdio_cwd = resolve_stdio_launch(
                cfg.command,
                cfg.args,
                extra_params if isinstance(extra_params, dict) else None,
            )
            plugin_root = (
                extra_params.get("plugin_root")
                if isinstance(extra_params, dict) and isinstance(extra_params.get("plugin_root"), str)
                else None
            )
            conn_dict: dict[str, object] = {
                "transport": cfg.type,
                "url": cfg.url,
                "headers": static_headers(cfg),
                "command": command,
                "args": args,
                "env": stdio_env,
                "cwd": stdio_cwd,
            }
            if plugin_root is not None:
                conn_dict["plugin_root"] = plugin_root
            for tls_key in ("ssl_verify", "client_cert", "client_key", "client_key_password"):
                tls_val = getattr(cfg, tls_key, None)
                if tls_val is not None:
                    conn_dict[tls_key] = tls_val

            actor = MCPSessionActor(
                cfg.name,
                conn_dict,
                connect_timeout=getattr(cfg, "connect_timeout", _DEFAULT_CONNECT_TIMEOUT),
                execute_timeout=getattr(cfg, "execute_timeout", 120.0),
                max_output_chars=getattr(cfg, "max_output_chars", 100_000),
                tool_include=getattr(cfg, "tool_include", None),
                tool_exclude=getattr(cfg, "tool_exclude", None),
                keepalive_interval=getattr(cfg, "keepalive_interval", None),
                auth_provider=getattr(cfg, "auth_provider", None),
                elicitation_handler=getattr(cfg, "elicitation_handler", None),
                actor_resolver=self._make_actor_resolver(config, cfg.name),
                auth_state=self.auth_state_for(cfg.name),
            )
            await actor.start()
            spawned_actors.append(actor)
            return cfg.name, actor

        actors: dict[str, MCPSessionActor] = {}
        try:
            results = await asyncio.gather(*(_spawn(cfg) for cfg in config), return_exceptions=True)

            errors: list[str] = []
            for result in results:
                if isinstance(result, BaseException):
                    errors.append(str(result))
                    continue
                name, actor = result
                actors[name] = actor

            if not actors:
                raise RuntimeError(f"All MCP servers failed to start: {'; '.join(errors)}")
            if errors:
                logger.warning(
                    "[MCPConnectionManager] %d/%d MCP server(s) failed to start: %s",
                    len(errors),
                    len(results),
                    "; ".join(errors),
                )

            conn = MCPConnection(config_hash, actors)
            self._connections[config_hash] = conn
            total_tools = sum(len(actor.tools) for actor in actors.values())
            logger.info(
                "[MCPConnectionManager] Connection ready: %s (servers: %d, tools: %d)",
                config_hash[:16],
                len(actors),
                total_tools,
            )
            return conn
        except BaseException:
            if spawned_actors:
                await asyncio.gather(*(actor.close() for actor in spawned_actors), return_exceptions=True)
            raise

    async def _cleanup_loop(self) -> None:
        """Background loop that recycles idle (TTL-expired) connections."""
        while self._started:
            try:
                await asyncio.sleep(self._cleanup_interval)
                await self._cleanup_expired()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("[MCPConnectionManager] Cleanup error: %s", e)

    async def _cleanup_expired(self) -> None:
        """Close and drop connections idle beyond the TTL."""
        expired = [config_hash for config_hash, conn in self._connections.items() if conn.is_expired(self._ttl)]
        for config_hash in expired:
            conn = self._connections.pop(config_hash)
            await conn.close()
            logger.info(
                "[MCPConnectionManager] Expired connection cleaned: %s (used %d times)",
                config_hash[:16],
                conn.metrics.use_count,
            )
        if expired:
            logger.info("[MCPConnectionManager] Cleaned %d expired connections", len(expired))

    async def close_all(self) -> None:
        """Stop the background probes, close every pooled connection and reset backoff and refusal state."""
        logger.info(
            "[MCPConnectionManager] Closing all connections (%d total)",
            len(self._connections),
        )
        await self._probes.cancel_all()
        await asyncio.gather(
            *(conn.close() for conn in self._connections.values()),
            return_exceptions=True,
        )
        self._connections.clear()
        self._backoff.clear_all()
        self._auth_states.clear()

    def refresh_server_auth(self, server_name: str) -> bool:
        """The credentials of *server_name* changed: forget its refusal and startup cooldown and reconnect its sessions.

        Returns whether a live session was asked to reconnect. A server without one is not connected here; its next
        connection takes the new credentials from the auth provider.
        """
        self._backoff.clear_server(server_name)
        state = self._auth_states.get(server_name)
        if state is not None:
            state.reset()
        reconnecting = False
        for conn in self._connections.values():
            if conn.status != ConnectionStatus.CLOSED and conn.refresh_server_auth(server_name):
                reconnecting = True
        if reconnecting:
            logger.info(
                "[MCPConnectionManager] Reconnecting sessions of server '%s' after its credentials changed", server_name
            )
        return reconnecting

    def get_stats(self) -> dict[str, object]:
        """Return pool-wide statistics for observability."""
        return {
            "total_connections": len(self._connections),
            "started": self._started,
            "ttl": self._ttl,
            "connections": {config_hash[:16]: conn.get_stats() for config_hash, conn in self._connections.items()},
        }

    def get_server_runtime_status(self, server_name: str) -> dict[str, object]:
        """Query granular runtime status for an MCP server across active connections.

        Returns standard MCPServerState and execution metrics.
        """
        return describe_server_runtime(
            self._connections.values(),
            self._backoff,
            server_name,
            auth_required=self.needs_authorization(server_name),
        )

    def __repr__(self) -> str:
        return f"<MCPConnectionManager connections={len(self._connections)} started={self._started}>"


async def get_mcp_connection_manager() -> MCPConnectionManager:
    """Get the global MCP connection manager singleton."""
    return await MCPConnectionManager.get_instance()


async def get_mcp_connection(
    config: Sequence[MCPServerConfigProtocol],
) -> MCPConnection:
    """Acquire a warm pooled connection for the given MCP config."""
    manager = await get_mcp_connection_manager()
    return await manager.get_connection(config)


__all__ = [
    "ConnectionMetrics",
    "ConnectionStatus",
    "MCPConnection",
    "MCPConnectionManager",
    "MCPServerState",
    "MCPStartupBackoff",
    "get_mcp_connection",
    "get_mcp_connection_manager",
]
