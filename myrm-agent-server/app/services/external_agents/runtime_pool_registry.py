"""Chat-scoped RuntimePool registry for external CLI delegation.

[INPUT]
- myrm_agent_harness.toolkits.acp.runtime.pool::RuntimePool (POS: runtime pool management layer)
- app.services.external_agents.memory_grants::get_memory_grants (POS: The memory credentials of delegated agents, each valid as long as its pool)

[OUTPUT]
- ChatRuntimePoolRegistry: reuse RuntimePool per conversation for CLI --resume across messages
- ChatScopedRuntimePoolFacade: the DelegationPool a chat's delegation entries share; counts its turns as in flight and keeps its pool registered
- get_chat_runtime_pool_registry(): process-wide singleton accessor
- close_runtime_pool_bounded(): revoke a RuntimePool's memory credentials, then close it within a hard time limit, never raising

[POS]
Server 业务层外部 Agent 运行时池生命周期。按 chat 复用 harness RuntimePool；同一后端（agent + 工作区）的 turn 由 RuntimePool 串行，
同一 chat 里不同 agent 的 turn 并行，registry 只记录在途 turn 数；cancel 不计入在途。
idle 计时在 acquire / release / 每次委托 turn 结束时刷新；有在途委托的 chat 与正在 acquire 的 chat 不参与 idle 回收。
idle 超时只释放池里的常驻进程（ACP），池本身与 CLI 后端的 --resume 会话 id 保留：CLI 回合之间没有进程，
整池关闭不释放任何资源，只丢内存里的会话 id（落在 chat 行里的那份由下一个后端续接）。池只在配置变更、删 chat（close_chat）、服务关闭（close_all）时被 close。
关闭后仍握着该池的旧 facade 再委托时，已关闭的 RuntimePool 会懒重建后端；facade 每个委托 turn 先
ensure_tracked 把池重新登记，这些后端才会被 close_chat / close_all 收尾而不是变成孤儿进程。
所有 pool 关闭 / 释放都带上限（_bounded），失联的外部 agent 不会拖死持锁的 registry。
池一关闭，它发给外部 agent 的记忆凭据随即作废（idle 释放不关池，凭据不受影响）；关闭后被重新登记的旧池里的 agent 连不上记忆，回合末会如实告知用户。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeAlias

from app.services.external_agents.memory_grants import get_memory_grants

if TYPE_CHECKING:
    from myrm_agent_harness.api.delegation import HistoryProvider
    from myrm_agent_harness.toolkits.acp.mcp_servers import McpServerConfig
    from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
    from myrm_agent_harness.toolkits.acp.types import PermissionBroker, RuntimeConfig, RuntimeEvent

logger = logging.getLogger(__name__)

_DEFAULT_IDLE_SECONDS = 600.0
# Slowest legitimate close is a CLI backend waiting 5s for SIGTERM before SIGKILL; backends close concurrently.
_POOL_CLOSE_TIMEOUT_SECONDS = 10.0

BuildPoolFn: TypeAlias = Callable[[], Awaitable["RuntimePool"]]


@dataclass
class _ChatPoolEntry:
    pool: RuntimePool
    config_fingerprint: str
    last_used: float
    # True once the idle pass has tried to release the pool's resident processes; cleared by the next use.
    idle_released: bool = False

    def touch(self) -> None:
        self.last_used = time.monotonic()
        self.idle_released = False


async def _bounded(operation: Callable[[], Awaitable[None]], *, action: str, scope: str) -> None:
    """Run one pool teardown step without letting an unresponsive backend wedge the caller.

    The registry runs these while holding its lock, so one backend that never finishes closing would
    freeze every chat. This is the safety net above the per-backend limits (``AcpRuntime`` bounds
    ``session/close`` itself). Timeouts and failures are logged, never raised; cancellation still propagates.
    """
    try:
        async with asyncio.timeout(_POOL_CLOSE_TIMEOUT_SECONDS):
            await operation()
    except TimeoutError:
        logger.warning("runtime_pool_%s_timeout scope=%s timeout_s=%.0f", action, scope, _POOL_CLOSE_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("runtime_pool_%s_failed scope=%s", action, scope, exc_info=True)


async def close_runtime_pool_bounded(pool: RuntimePool, *, scope: str) -> None:
    """Close a pool within the teardown bound (``RuntimePool.close_all`` has none of its own).

    The pool's memory credentials end first: whatever it ran must not reach the user's memory while it is closing.
    """
    get_memory_grants().revoke(pool)
    await _bounded(pool.close_all, action="close", scope=scope)


async def _close_entries(entries: list[tuple[str, _ChatPoolEntry]]) -> None:
    """Close several chat pools concurrently so the worst case stays one timeout, not one per pool."""
    await asyncio.gather(*(close_runtime_pool_bounded(entry.pool, scope=chat) for chat, entry in entries))


class ChatRuntimePoolRegistry:
    """Keeps one RuntimePool per chat while the conversation stays active."""

    def __init__(self, *, idle_seconds: float = _DEFAULT_IDLE_SECONDS) -> None:
        self._idle_seconds = idle_seconds
        self._entries: dict[str, _ChatPoolEntry] = {}
        self._active_turns: dict[str, int] = {}
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def track_turn(self, chat_scope_id: str | None) -> AsyncGenerator[None, None]:
        """Count a delegation turn of this chat as in flight for the length of the block.

        While any turn is in flight the chat's pool is neither released as idle nor replaced by a changed config.
        Turns are not serialized here: the pool queues the ones that share a backend, and turns of different
        agents run side by side. The idle clock restarts when the turn ends, so a delegation that outlived the
        idle window does not get its processes released the moment it finishes.
        """
        if not chat_scope_id:
            yield
            return
        self._active_turns[chat_scope_id] = self._active_turns.get(chat_scope_id, 0) + 1
        try:
            yield
        finally:
            remaining = self._active_turns[chat_scope_id] - 1
            if remaining:
                self._active_turns[chat_scope_id] = remaining
            else:
                del self._active_turns[chat_scope_id]
            self._touch(chat_scope_id)

    async def acquire(
        self,
        chat_scope_id: str,
        config_fingerprint: str,
        build_pool: BuildPoolFn,
    ) -> RuntimePool:
        """Return an existing pool for the chat or create one with ``build_pool``."""
        async with self._lock:
            await self._release_idle_unlocked(in_use=chat_scope_id)
            entry = self._entries.get(chat_scope_id)
            if entry is not None and entry.config_fingerprint == config_fingerprint:
                entry.touch()
                logger.debug("runtime_pool_reuse chat=%s", chat_scope_id)
                return entry.pool

            if entry is not None:
                # The matching-fingerprint case returned above, so reaching here means the config changed.
                if self._is_turn_active(chat_scope_id):
                    logger.warning(
                        "runtime_pool_replace_deferred chat=%s reason=config_changed_active_turn",
                        chat_scope_id,
                    )
                    entry.touch()
                    return entry.pool

                logger.info("runtime_pool_replace chat=%s reason=config_changed", chat_scope_id)
                await close_runtime_pool_bounded(entry.pool, scope=chat_scope_id)

            pool = await build_pool()
            self._entries[chat_scope_id] = _ChatPoolEntry(
                pool=pool,
                config_fingerprint=config_fingerprint,
                last_used=time.monotonic(),
            )
            logger.info("runtime_pool_created chat=%s backends=%d", chat_scope_id, len(pool.available_backends))
            return pool

    async def release(self, chat_scope_id: str) -> None:
        """Mark a chat pool idle after a message completes (does not close CLI)."""
        async with self._lock:
            self._touch(chat_scope_id)

    async def ensure_tracked(
        self,
        chat_scope_id: str,
        config_fingerprint: str,
        pool: RuntimePool,
    ) -> RuntimePool:
        """Return the pool a delegation turn must run on, re-registering ``pool`` if teardown dropped it.

        A closed ``RuntimePool`` stays usable and re-spawns its backends on the next turn. Running on one
        that is no longer registered would leave those processes invisible to ``close_chat`` / ``close_all``.
        The registry is the source of truth: when it already holds a different pool for the chat, use that.
        """
        entry = self._entries.get(chat_scope_id)
        if entry is not None and entry.pool is pool:
            # Lock-free: a turn must not wait behind another chat's slow pool close. The caller's turn is
            # in flight, and the idle release never takes the entry of a chat with an active turn.
            return pool
        async with self._lock:
            entry = self._entries.get(chat_scope_id)
            if entry is not None:
                return entry.pool
            self._entries[chat_scope_id] = _ChatPoolEntry(
                pool=pool,
                config_fingerprint=config_fingerprint,
                last_used=time.monotonic(),
            )
            logger.info("runtime_pool_readopted chat=%s", chat_scope_id)
            return pool

    async def close_chat(self, chat_scope_id: str) -> None:
        """Explicitly tear down a chat pool (e.g. conversation deleted)."""
        async with self._lock:
            entry = self._entries.pop(chat_scope_id, None)
            if entry is not None:
                await close_runtime_pool_bounded(entry.pool, scope=chat_scope_id)
                logger.info("runtime_pool_closed chat=%s", chat_scope_id)

    async def close_all(self) -> None:
        """Shut down every pooled RuntimePool."""
        async with self._lock:
            entries = list(self._entries.items())
            self._entries.clear()
            await _close_entries(entries)

    def _is_turn_active(self, chat_scope_id: str) -> bool:
        """True while any delegation turn of the chat is in flight."""
        return self._active_turns.get(chat_scope_id, 0) > 0

    def _touch(self, chat_scope_id: str) -> None:
        """Restart the idle clock of a chat pool (no-op once the pool is gone)."""
        entry = self._entries.get(chat_scope_id)
        if entry is not None:
            entry.touch()

    async def _release_idle_unlocked(self, *, in_use: str) -> None:
        """Free the resident processes of pools idle past the window; the pools stay registered.

        A CLI backend holds no process between turns, only the session id behind ``--resume``, so dropping
        its pool would lose that id and free nothing. Each due entry is taken out of ``_entries`` while its
        resident backends close, so a turn arriving meanwhile waits in ``ensure_tracked`` for the registry
        lock instead of racing the release. A pool with an in-flight turn is never idle, and neither is the
        pool of ``in_use``, the chat asking for it right now.
        """
        now = time.monotonic()
        due = [
            (chat_scope_id, entry)
            for chat_scope_id, entry in self._entries.items()
            if chat_scope_id != in_use
            and now - entry.last_used > self._idle_seconds
            and not entry.idle_released
            and not self._is_turn_active(chat_scope_id)
        ]
        if not due:
            return
        for chat_scope_id, _ in due:
            del self._entries[chat_scope_id]
        try:
            await asyncio.gather(
                *(_bounded(entry.pool.release_resident, action="release", scope=chat_scope_id) for chat_scope_id, entry in due)
            )
            for _, entry in due:
                entry.idle_released = True
        finally:
            # Also on cancellation: a pool must never stay unregistered, or its processes lose their owner.
            for chat_scope_id, entry in due:
                self._entries[chat_scope_id] = entry
        for chat_scope_id, _ in due:
            logger.info("runtime_pool_released_idle chat=%s idle_s=%.0f", chat_scope_id, self._idle_seconds)


class ChatScopedRuntimePoolFacade:
    """Wraps a RuntimePool so the registry knows which of its chat's turns are in flight.

    Exposes exactly the ``DelegationPool`` surface: anything else (``prompt``, ``get``) would
    run turns the registry cannot see, so it is deliberately not forwarded.
    """

    def __init__(
        self,
        pool: RuntimePool,
        chat_scope_id: str,
        registry: ChatRuntimePoolRegistry,
        config_fingerprint: str,
    ) -> None:
        self._pool = pool
        self._chat_scope_id = chat_scope_id
        self._registry = registry
        self._config_fingerprint = config_fingerprint

    @property
    def available_backends(self) -> list[str]:
        return self._pool.available_backends

    def get_config(self, name: str) -> RuntimeConfig | None:
        return self._pool.get_config(name)

    async def run_turn(
        self,
        name: str,
        prompt: str,
        session_id: str,
        *,
        workspace: str,
        mode: str = "persistent",
        mcp_servers: Sequence[McpServerConfig] | None = None,
        images: list[str] | None = None,
        roots: Sequence[str] | None = None,
        permissions: PermissionBroker | None = None,
        history: HistoryProvider | None = None,
    ) -> AsyncGenerator[RuntimeEvent]:
        async with self._registry.track_turn(self._chat_scope_id):
            self._pool = await self._registry.ensure_tracked(self._chat_scope_id, self._config_fingerprint, self._pool)
            # Closing this generator closes the pool's turn before the turn stops counting as in flight, and the
            # pool holds the backend until its external process has stopped, so the next turn on that backend never
            # starts early.
            async with aclosing(
                self._pool.run_turn(
                    name,
                    prompt,
                    session_id,
                    workspace=workspace,
                    mode=mode,
                    mcp_servers=mcp_servers,
                    images=images,
                    roots=roots,
                    permissions=permissions,
                    history=history,
                )
            ) as events:
                async for event in events:
                    yield event

    async def cancel(self, name: str, session_id: str) -> None:
        # Not a turn: callers invoke cancel from inside an active run_turn loop.
        await self._pool.cancel(name, session_id)


_registry: ChatRuntimePoolRegistry | None = None


def get_chat_runtime_pool_registry() -> ChatRuntimePoolRegistry:
    """Return the process-wide chat RuntimePool registry."""
    global _registry
    if _registry is None:
        _registry = ChatRuntimePoolRegistry()
    return _registry


async def close_external_agent_pool_for_chat(chat_scope_id: str | None) -> None:
    """Tear down pooled external CLI runtimes when a chat session ends."""
    if not chat_scope_id or not chat_scope_id.strip():
        return
    try:
        await get_chat_runtime_pool_registry().close_chat(chat_scope_id.strip())
    except Exception:
        logger.warning(
            "runtime_pool_close_chat_failed chat=%s",
            chat_scope_id,
            exc_info=True,
        )
