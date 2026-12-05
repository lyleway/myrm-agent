"""Slow-failure deferral of the MCP pool: a start that hung is retried off the caller's time.

``StartupProbes`` is driven directly for its registry rules. ``MCPConnectionManager`` is driven at its
``_create_connection`` boundary, so a stall can be scripted without waiting for one; the real-process counterpart is
``tests/agent/_factory/test_mcp_routing_slow_failure_integration.py``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.mcp import startup_probe as probe_module
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import (
    MCPConnection,
    MCPConnectionManager,
    MCPStartupBackoff,
)
from myrm_agent_harness.toolkits.mcp.pool_key import pool_key
from myrm_agent_harness.toolkits.mcp.startup_probe import StartupProbes

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.mcp.session_actor import MCPSessionActor


class _Actor:
    """The part of ``MCPSessionActor`` that a warm pooled connection reads."""

    last_activity = 0.0

    def is_healthy(self) -> bool:
        return True

    async def close(self) -> None:
        return None


def _cfg(name: str = "srv", *, connect_timeout: float = 15.0) -> MCPConfig:
    return MCPConfig(name=name, type="stdio", command="echo", connect_timeout=connect_timeout)


def _warm(config_hash: str, name: str = "srv") -> MCPConnection:
    return MCPConnection(config_hash, {name: cast("MCPSessionActor", _Actor())})


def _slow_failed(config_hash: str = "hash") -> MCPStartupBackoff:
    """A backoff whose cooldown has already passed and whose latest failed start was slow."""
    backoff = MCPStartupBackoff(schedule=(0.0,))
    backoff.record_failure(config_hash, "boom", slow=True)
    return backoff


def _remember_slow_failure(manager: MCPConnectionManager, config: list[MCPConfig]) -> None:
    manager._backoff.record_failure(pool_key(config), "boom", tuple(cfg.name for cfg in config), slow=True)


async def _until(predicate: Callable[[], bool], *, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


@pytest.fixture
async def manager() -> AsyncIterator[MCPConnectionManager]:
    """A pool whose cooldown has always passed, so the next caller after a failure may start at once."""
    pool = MCPConnectionManager()
    pool._backoff = MCPStartupBackoff(schedule=(0.0,))
    yield pool
    await pool.close_all()


class TestSlowFailureMemory:
    def test_the_latest_failure_decides_whether_it_was_slow(self) -> None:
        backoff = MCPStartupBackoff()
        assert backoff.slow_failure_error("hash") is None

        backoff.record_failure("hash", "hung", slow=True)
        assert backoff.slow_failure_error("hash") == "hung"

        backoff.record_failure("hash", "refused")
        assert backoff.slow_failure_error("hash") is None

    def test_a_success_or_a_cleared_server_ends_it(self) -> None:
        backoff = MCPStartupBackoff()
        backoff.record_failure("a", "hung", ("alpha",), slow=True)
        backoff.record_failure("b", "hung", ("beta",), slow=True)

        backoff.record_success("a")
        backoff.clear_server("beta")

        assert backoff.slow_failure_error("a") is None
        assert backoff.slow_failure_error("b") is None


class TestStartupProbes:
    async def test_a_start_that_did_not_fail_slowly_is_left_to_its_caller(self) -> None:
        probes, backoff = StartupProbes(), MCPStartupBackoff(schedule=(0.0,))
        backoff.record_failure("hash", "refused")
        started = False

        async def start() -> object:
            nonlocal started
            started = True
            return None

        probes.defer_slow_failure("hash", backoff, start)  # a failure that was not slow
        probes.defer_slow_failure("unknown", backoff, start)  # a key that never failed
        await asyncio.sleep(0.01)

        assert not started

    async def test_the_cooldown_refuses_as_it_does_any_caller_and_starts_no_probe(self) -> None:
        probes, backoff = StartupProbes(), MCPStartupBackoff()
        backoff.record_failure("hash", "boom", slow=True)
        started = False

        async def start() -> object:
            nonlocal started
            started = True
            return None

        with pytest.raises(RuntimeError, match=r"startup backoff cooldown.*boom"):
            probes.defer_slow_failure("hash", backoff, start)
        await asyncio.sleep(0.01)

        assert not started

    async def test_one_probe_runs_per_key_however_many_callers_defer(self) -> None:
        probes, backoff = StartupProbes(), _slow_failed()
        starts = 0
        release = asyncio.Event()

        async def start() -> object:
            nonlocal starts
            starts += 1
            await release.wait()
            return None

        for _ in range(3):
            with pytest.raises(RuntimeError, match=r"retried in the background after a slow failed start: boom"):
                probes.defer_slow_failure("hash", backoff, start)
        await asyncio.sleep(0.02)

        assert starts == 1
        release.set()
        await probes.cancel_all()

    async def test_a_probe_that_finished_is_followed_by_a_new_one_at_the_next_deferral(self) -> None:
        probes, backoff = StartupProbes(), _slow_failed()
        starts = 0

        async def start() -> object:
            nonlocal starts
            starts += 1
            return None

        with pytest.raises(RuntimeError):
            probes.defer_slow_failure("hash", backoff, start)
        await _until(lambda: starts == 1)

        with pytest.raises(RuntimeError):
            probes.defer_slow_failure("hash", backoff, start)
        await _until(lambda: starts == 2)
        await probes.cancel_all()

    async def test_a_probe_that_fails_is_logged_and_never_raised_into_a_caller(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        probes, backoff = StartupProbes(), _slow_failed()

        async def start() -> object:
            raise RuntimeError("still hung")

        with caplog.at_level(logging.WARNING, logger=probe_module.logger.name):
            with pytest.raises(RuntimeError, match="retried in the background"):
                probes.defer_slow_failure("hash", backoff, start)
            await _until(lambda: "still hung" in caplog.text)

        assert "Background start of hash failed: still hung" in caplog.text

    def test_a_probe_pending_on_another_event_loop_does_not_stand_in_for_one_on_this_loop(self) -> None:
        """A loop that ended with its probe pending would otherwise defer the server for good."""
        probes, backoff = StartupProbes(), _slow_failed()

        async def forever() -> object:
            await asyncio.Event().wait()
            return None

        async def defer_and_wait_for_the_start() -> None:
            started = asyncio.Event()

            async def start() -> object:
                started.set()
                return None

            with pytest.raises(RuntimeError):
                probes.defer_slow_failure("hash", backoff, start)
            await asyncio.wait_for(started.wait(), timeout=5.0)

        other_loop = asyncio.new_event_loop()
        stale = other_loop.create_task(forever())
        probes._tasks["hash"] = stale
        try:
            asyncio.run(defer_and_wait_for_the_start())
        finally:
            stale.cancel()
            other_loop.run_until_complete(asyncio.gather(stale, return_exceptions=True))
            other_loop.close()

    async def test_cancel_all_waits_for_the_cleanup_of_the_probes_it_cancels(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        probes, backoff = StartupProbes(), _slow_failed()
        running = asyncio.Event()
        cleaned = False

        async def start() -> object:
            nonlocal cleaned
            running.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.01)  # releasing a process takes time
                cleaned = True
            return None

        with caplog.at_level(logging.WARNING, logger=probe_module.logger.name):
            with pytest.raises(RuntimeError):
                probes.defer_slow_failure("hash", backoff, start)
            await asyncio.wait_for(running.wait(), timeout=5.0)
            await probes.cancel_all()
            assert cleaned
            await probes.cancel_all()  # nothing is left to cancel

        assert "failed" not in caplog.text, "a cancelled probe is not a failed one"


class TestPoolClassifiesAndDefers:
    async def test_a_start_that_failed_after_its_connect_limit_is_a_slow_failure(
        self, manager: MCPConnectionManager
    ) -> None:
        config = [_cfg(connect_timeout=1.0)]

        async def hang_then_fail(cfg: list[MCPConfig], config_hash: str) -> MCPConnection:
            await asyncio.sleep(1.05)
            raise RuntimeError("never answered")

        with patch.object(manager, "_create_connection", hang_then_fail), pytest.raises(RuntimeError):
            await manager.get_connection(config)

        assert manager._backoff.slow_failure_error(pool_key(config)) == "never answered"

    async def test_a_start_that_failed_at_once_is_not_a_slow_failure(self, manager: MCPConnectionManager) -> None:
        config = [_cfg(connect_timeout=1.0)]

        async def refuse(cfg: list[MCPConfig], config_hash: str) -> MCPConnection:
            raise RuntimeError("command not found")

        with patch.object(manager, "_create_connection", refuse), pytest.raises(RuntimeError):
            await manager.get_connection(config)

        assert manager._backoff.slow_failure_error(pool_key(config)) is None

    async def test_a_caller_that_does_not_defer_starts_the_server_itself(self, manager: MCPConnectionManager) -> None:
        config = [_cfg()]
        _remember_slow_failure(manager, config)
        starts = 0

        async def start(cfg: list[MCPConfig], config_hash: str) -> MCPConnection:
            nonlocal starts
            starts += 1
            return _warm(config_hash)

        with patch.object(manager, "_create_connection", start):
            conn = await manager.get_connection(config)

        assert conn.config_hash == pool_key(config)
        assert starts == 1
        assert manager._backoff.slow_failure_error(pool_key(config)) is None

    async def test_a_successful_probe_leaves_the_server_warm_for_the_next_deferring_caller(
        self, manager: MCPConnectionManager
    ) -> None:
        config = [_cfg()]
        config_hash = pool_key(config)
        _remember_slow_failure(manager, config)
        starts = 0

        async def start(cfg: list[MCPConfig], key: str) -> MCPConnection:
            nonlocal starts
            starts += 1
            conn = manager._connections[key] = _warm(key)
            return conn

        with patch.object(manager, "_create_connection", start):
            with pytest.raises(RuntimeError, match="retried in the background"):
                await manager.get_connection(config, defer_slow_failures=True)
            await _until(lambda: config_hash in manager._connections)
            warm = await manager.get_connection(config, defer_slow_failures=True)

        assert warm is manager._connections[config_hash]
        assert starts == 1
        assert manager._backoff.slow_failure_error(config_hash) is None

    async def test_only_the_config_that_failed_slowly_is_deferred(self, manager: MCPConnectionManager) -> None:
        slow, healthy = [_cfg("slow")], [_cfg("healthy")]
        _remember_slow_failure(manager, slow)

        async def start(cfg: list[MCPConfig], key: str) -> MCPConnection:
            return _warm(key, cfg[0].name)

        with patch.object(manager, "_create_connection", start):
            conn = await manager.get_connection(healthy, defer_slow_failures=True)

        assert conn.config_hash == pool_key(healthy)

    async def test_the_cooldown_is_refused_as_before_and_starts_no_probe(self) -> None:
        pool = MCPConnectionManager()  # the cooldown after a first failure is one second
        config = [_cfg()]
        _remember_slow_failure(pool, config)
        starts = 0

        async def start(cfg: list[MCPConfig], key: str) -> MCPConnection:
            nonlocal starts
            starts += 1
            return _warm(key)

        with patch.object(pool, "_create_connection", start):
            with pytest.raises(RuntimeError, match=r"startup backoff cooldown.*boom"):
                await pool.get_connection(config, defer_slow_failures=True)
            await asyncio.sleep(0.02)

        assert starts == 0

    async def test_refreshed_credentials_end_the_deferral(self, manager: MCPConnectionManager) -> None:
        config = [_cfg()]
        _remember_slow_failure(manager, config)

        manager.refresh_server_auth("srv")

        async def start(cfg: list[MCPConfig], key: str) -> MCPConnection:
            return _warm(key)

        with patch.object(manager, "_create_connection", start):
            conn = await manager.get_connection(config, defer_slow_failures=True)

        assert conn.config_hash == pool_key(config)

    async def test_close_all_cancels_a_running_probe_and_waits_for_its_cleanup(
        self, manager: MCPConnectionManager
    ) -> None:
        config = [_cfg()]
        _remember_slow_failure(manager, config)
        running = asyncio.Event()
        cleaned = False

        async def hung_start(cfg: list[MCPConfig], key: str) -> MCPConnection:
            nonlocal cleaned
            running.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.01)  # releasing a process takes time
                cleaned = True
            return _warm(key)

        with patch.object(manager, "_create_connection", hung_start):
            with pytest.raises(RuntimeError, match="retried in the background"):
                await manager.get_connection(config, defer_slow_failures=True)
            await asyncio.wait_for(running.wait(), timeout=5.0)
            await manager.close_all()

        assert cleaned
        assert not manager._connections
        assert manager._backoff.slow_failure_error(pool_key(config)) is None
