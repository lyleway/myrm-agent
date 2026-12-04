"""Chat-scoped execution cache for built SkillAgent units.

[INPUT]
- app.config.settings::settings (POS: Aggregate exit of the settings package (`app.config.settings`).)
- app.services.agent.execution_cache.types::BuiltExecutionUnit (POS: execution_cache 类型层。定义 pooled/ephemeral 模式与可复用构建单元。)
- app.services.agent.execution_cache.fingerprint::build_execution_scope_key (POS: execution_cache 指纹层。)

[OUTPUT]
- ChatAgentExecutionCache: reuse BuiltExecutionUnit per chat+agent scope; the unit a turn parked in at an interrupt is kept for the call that continues it
- get_execution_cache(): process-wide singleton
- close_execution_cache_for_chat(): chat delete hook

[POS]
execution_cache 缓存注册表。维护 chat+agent 作用域的 BuiltExecutionUnit 池
（acquire/release/refresh/guard_turn/idle-evict），进程级 singleton。单元上还有东西在跑（另一个回合持有回合锁，或单元 agent 起的
子智能体仍在运行）时，既不因指纹变化替换、也不按空闲回收：拆单元会结束它们正在跑的步骤。
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TypeAlias

from app.config.settings import settings
from app.services.agent.execution_cache.types import BuiltExecutionUnit

logger = logging.getLogger(__name__)

_DEFAULT_IDLE_SECONDS = 1800.0
_IDLE_REAPER_MAX_INTERVAL_SECONDS = 60.0

BuildUnitFn: TypeAlias = Callable[[], Awaitable[BuiltExecutionUnit]]


@dataclass
class _CacheEntry:
    unit: BuiltExecutionUnit
    config_fingerprint: str
    last_used: float
    # The scope's latest turn ended at an interrupt that still waits for its answer (set by ``release``).
    parked: bool = False


class ChatAgentExecutionCache:
    """Keeps one BuiltExecutionUnit per chat scope while the conversation stays active."""

    def __init__(self, *, idle_seconds: float | None = None) -> None:
        self._idle_seconds = (
            idle_seconds
            if idle_seconds is not None
            else getattr(
                getattr(settings, "execution_cache", None),
                "idle_reclaim_timeout_seconds",
                _DEFAULT_IDLE_SECONDS,
            )
        )
        self._entries: dict[str, _CacheEntry] = {}
        self._turn_locks: dict[str, asyncio.Lock] = {}
        self._lock = asyncio.Lock()
        self._idle_reaper_task: asyncio.Task[None] | None = None
        self._reclaimed_count = 0

    @property
    def idle_seconds(self) -> float:
        return self._idle_seconds

    @property
    def warm_entry_count(self) -> int:
        return len(self._entries)

    @property
    def reclaimed_count(self) -> int:
        return self._reclaimed_count

    def _ensure_idle_reaper(self) -> None:
        if self._idle_seconds <= 0:
            return
        if self._idle_reaper_task is not None and not self._idle_reaper_task.done():
            return
        self._idle_reaper_task = asyncio.create_task(
            self._idle_reaper_loop(),
            name="execution-cache-idle-reaper",
        )

    async def _idle_reaper_loop(self) -> None:
        interval = min(
            _IDLE_REAPER_MAX_INTERVAL_SECONDS,
            max(0.01, self._idle_seconds / 2),
        )
        try:
            while True:
                await asyncio.sleep(interval)
                async with self._lock:
                    await self._evict_idle_unlocked()
        except asyncio.CancelledError:
            return

    @asynccontextmanager
    async def guard_turn(self, scope_key: str | None) -> AsyncGenerator[None, None]:
        if not scope_key:
            yield
            return
        turn_lock = self._turn_locks.setdefault(scope_key, asyncio.Lock())
        async with turn_lock:
            yield

    async def acquire(
        self,
        scope_key: str,
        config_fingerprint: str,
        build_unit: BuildUnitFn,
        *,
        holds_turn_guard: bool = False,
        reuse_parked: bool = False,
    ) -> BuiltExecutionUnit:
        """Return the scope's unit, replacing it when the config fingerprint changed.

        While another turn holds the scope's turn guard, or a subagent the unit's agent started still runs (a
        detached one outlives the turn that made it), the replacement is deferred and the unit is returned: closing
        it would end the turn's or the subagent's work, and the next ``acquire`` that finds the unit idle replaces it.
        ``holds_turn_guard`` marks the caller as the guard holder itself: the guard serializes the turns of a scope,
        so no other turn is using the unit, which a running subagent still keeps from being replaced.

        ``reuse_parked`` is for callers that continue an interrupted turn instead of starting one (the resume
        of its answer, a prewarm): the unit the turn parked in (``release(parked=True)``) is returned whatever
        its fingerprint, because the call waiting on the answer acts on the browser tab and the tools inside
        that unit, and a unit built from the caller's own, possibly leaner, config would close them.
        """
        self._ensure_idle_reaper()
        async with self._lock:
            await self._evict_idle_unlocked()
            entry = self._entries.get(scope_key)
            if entry is not None and entry.config_fingerprint == config_fingerprint:
                entry.last_used = time.monotonic()
                logger.warning("execution_cache_reuse scope=%s", scope_key)
                return entry.unit

            if entry is not None and reuse_parked and entry.parked:
                entry.last_used = time.monotonic()
                logger.warning("execution_cache_reuse_parked scope=%s", scope_key)
                return entry.unit

            if entry is not None:
                busy = self._busy_reason(scope_key, entry, holds_turn_guard=holds_turn_guard)
                if entry.config_fingerprint != config_fingerprint and busy is not None:
                    logger.warning(
                        "execution_cache_replace_deferred scope=%s reason=config_changed_%s",
                        scope_key,
                        busy,
                    )
                    entry.last_used = time.monotonic()
                    logger.warning("execution_cache_reuse scope=%s", scope_key)
                    return entry.unit

                logger.warning(
                    "execution_cache_replace scope=%s reason=%s",
                    scope_key,
                    "config_changed" if entry.config_fingerprint != config_fingerprint else "missing",
                )
                # Unlink before closing: a failing teardown or build must not leave a closed unit in the
                # cache for a later acquire to hand out again.
                del self._entries[scope_key]
                await entry.unit.teardown()

            unit = await build_unit()
            self._entries[scope_key] = _CacheEntry(
                unit=unit,
                config_fingerprint=config_fingerprint,
                last_used=time.monotonic(),
            )
            logger.warning("execution_cache_created scope=%s", scope_key)
            return unit

    async def is_warm(self, scope_key: str, config_fingerprint: str) -> bool:
        async with self._lock:
            entry = self._entries.get(scope_key)
            return entry is not None and entry.config_fingerprint == config_fingerprint

    async def release(self, scope_key: str, *, parked: bool = False) -> None:
        """Mark the end of a turn; ``parked`` says it ended at an interrupt that still waits for its answer.

        Takes no ``_lock``, like ``refresh_unit``: both only set fields of an existing entry and never await. A finishing
        turn therefore does not queue behind another chat's unit build (``acquire`` holds the lock across it), and a
        cancellation has no suspension point inside them to land in.
        """
        entry = self._entries.get(scope_key)
        if entry is not None:
            entry.last_used = time.monotonic()
            entry.parked = parked

    async def refresh_unit(self, scope_key: str, unit: BuiltExecutionUnit) -> None:
        """Persist wrapper mutations (browser and desktop sessions) into the cache entry; lock-free, see ``release``."""
        entry = self._entries.get(scope_key)
        if entry is not None:
            entry.unit = unit
            entry.last_used = time.monotonic()

    async def snapshot_warm_units(self) -> list[tuple[str, BuiltExecutionUnit]]:
        """Return a snapshot of all warm scope keys and their execution units."""
        async with self._lock:
            return [(scope_key, entry.unit) for scope_key, entry in self._entries.items()]

    async def is_scope_turn_active(self, scope_key: str) -> bool:
        """True when a turn is actively holding the per-scope turn lock."""
        turn_lock = self._turn_locks.get(scope_key)
        return turn_lock is not None and turn_lock.locked()

    async def close_scope(self, scope_key: str) -> None:
        async with self._lock:
            entry = self._entries.pop(scope_key, None)
            self._turn_locks.pop(scope_key, None)
            if entry is not None:
                await entry.unit.teardown()
                logger.info("execution_cache_closed scope=%s", scope_key)

    async def close_scopes_for_chat(self, chat_id: str) -> None:
        """Close every cached scope for one chat (all agent profiles)."""
        prefix = f"{chat_id.strip()}:"
        async with self._lock:
            keys = [key for key in self._entries if key.startswith(prefix)]
        for key in keys:
            await self.close_scope(key)

    async def close_all(self) -> None:
        async with self._lock:
            for scope_key, entry in list(self._entries.items()):
                try:
                    await entry.unit.teardown()
                except Exception:
                    logger.warning("execution_cache_close_all_failed scope=%s", scope_key, exc_info=True)
            self._entries.clear()
            self._turn_locks.clear()
        reaper = self._idle_reaper_task
        self._idle_reaper_task = None
        if reaper is not None and not reaper.done():
            reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reaper

    def _busy_reason(self, scope_key: str, entry: _CacheEntry, *, holds_turn_guard: bool = False) -> str | None:
        """What still runs on the entry's unit, ``None`` when nothing does.

        ``active_turn``: a turn other than the caller's holds the scope's guard. ``running_children``: a subagent the
        unit's agent started, a detached one past its parent's turn included, still runs; its steps run in the unit's
        executor and shell, and closing the unit ends the step each of them is in.
        """
        turn_lock = self._turn_locks.get(scope_key)
        if not holds_turn_guard and turn_lock is not None and turn_lock.locked():
            return "active_turn"
        if entry.unit.has_running_children():
            return "running_children"
        return None

    async def _evict_idle_unlocked(self) -> None:
        if self._idle_seconds <= 0:
            return
        now = time.monotonic()
        stale_keys: list[str] = []
        for scope_key, entry in self._entries.items():
            if now - entry.last_used <= self._idle_seconds:
                continue
            if self._busy_reason(scope_key, entry) is None:
                stale_keys.append(scope_key)
            else:
                # A unit is idle once nothing runs on it: its clock starts again when its work ends.
                entry.last_used = now
        evicted_entries: list[tuple[str, _CacheEntry]] = []
        for scope_key in stale_keys:
            evicted = self._entries.pop(scope_key, None)
            if evicted is not None:
                self._turn_locks.pop(scope_key, None)
                evicted_entries.append((scope_key, evicted))

        if not evicted_entries:
            return

        for scope_key, entry in evicted_entries:
            try:
                await entry.unit.teardown()
                self._reclaimed_count += 1
                logger.info(
                    "execution_cache_evicted_idle scope=%s idle_s=%.0f",
                    scope_key,
                    self._idle_seconds,
                )
            except Exception:
                logger.warning(
                    "execution_cache_evict_teardown_failed scope=%s",
                    scope_key,
                    exc_info=True,
                )

        # Trigger garbage collection to reclaim memory back to OS
        gc.collect()


_registry: ChatAgentExecutionCache | None = None


def get_execution_cache() -> ChatAgentExecutionCache:
    global _registry
    if _registry is None:
        _registry = ChatAgentExecutionCache()
    return _registry


def _reset_execution_cache_for_testing() -> None:
    """Drop process singleton so the next access binds asyncio locks to the active loop."""
    global _registry
    _registry = None


async def close_execution_cache_for_chat(chat_id: str | None, *, agent_id: str | None = None) -> None:
    if not chat_id or not chat_id.strip():
        return
    from app.services.agent.execution_cache.fingerprint import build_execution_scope_key

    scope = build_execution_scope_key(chat_id, agent_id)
    if scope is None:
        return
    try:
        await get_execution_cache().close_scope(scope)
    except Exception:
        logger.warning("execution_cache_close_chat_failed scope=%s", scope, exc_info=True)


async def close_execution_cache_for_chat_all_agents(chat_id: str | None) -> None:
    """Close every cached scope whose key starts with ``chat_id:``."""
    if not chat_id or not chat_id.strip():
        return
    try:
        await get_execution_cache().close_scopes_for_chat(chat_id.strip())
    except Exception:
        logger.warning("execution_cache_close_chat_failed chat=%s", chat_id, exc_info=True)
