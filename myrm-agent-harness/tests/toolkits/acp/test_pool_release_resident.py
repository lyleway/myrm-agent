"""RuntimePool.release_resident: free resident processes, keep per-turn backends and their resume state.

The real-process form of this contract lives in ``test_pool_mock_acp_agent.py`` (ACP process is
released and respawned) and ``runtime/cli/test_pool_resume.py`` (CLI ``--resume`` id survives).
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Unpack
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import (
    BackendCapabilities,
    BackendInfo,
    BackendType,
    CliSessionStore,
    RuntimeBackend,
    RuntimeConfig,
    RuntimeEvent,
)
from tests.toolkits.acp._fake_backends import BackendTurnOptions
from tests.toolkits.acp.host_paths import absolute

_POOL_FACTORY = "myrm_agent_harness.toolkits.acp.runtime.pool.create_runtime"
_WORKSPACE = absolute("tmp", "ws")


class _FakeBackend:
    name = "fake"
    capabilities = BackendCapabilities()
    is_alive = True

    def __init__(self, *, close_error: Exception | None = None) -> None:
        self.closed = False
        self._close_error = close_error

    async def run_turn(
        self, prompt: str, session_id: str, **options: Unpack[BackendTurnOptions]
    ) -> AsyncGenerator[RuntimeEvent]:
        return
        yield  # pragma: no cover - makes this an async generator

    async def cancel(self, session_id: str) -> None:
        return None

    async def resume(self, session_id: str) -> bool:
        return False

    async def get_info(self) -> BackendInfo:
        return BackendInfo(name=self.name)

    async def close(self) -> None:
        self.closed = True
        if self._close_error is not None:
            raise self._close_error


def _fake(backend: RuntimeBackend) -> _FakeBackend:
    """The stand-in behind a backend the pool handed out."""
    assert isinstance(backend, _FakeBackend)
    return backend


class _Factory:
    """Stands in for ``create_runtime`` and remembers every backend it handed out, per name."""

    def __init__(self, *, failing_close: frozenset[str] = frozenset()) -> None:
        self.created: dict[str, list[_FakeBackend]] = {}
        self._failing_close = failing_close

    def __call__(
        self, name: str, config: RuntimeConfig, *, workspace: str, cli_session_store: CliSessionStore | None = None
    ) -> _FakeBackend:
        error = RuntimeError("close failed") if name in self._failing_close else None
        backend = _FakeBackend(close_error=error)
        self.created.setdefault(name, []).append(backend)
        return backend


def _pool(**backend_types: BackendType) -> RuntimePool:
    pool = RuntimePool()
    for name, backend_type in backend_types.items():
        pool.register(name, RuntimeConfig(backend_type=backend_type, command=name))
    return pool


@pytest.mark.asyncio
async def test_release_resident_closes_acp_backends_and_keeps_cli_backends() -> None:
    pool = _pool(resident="acp", per_turn="cli")
    factory = _Factory()

    with patch(_POOL_FACTORY, factory):
        resident = _fake(pool.get("resident", _WORKSPACE))
        per_turn = _fake(pool.get("per_turn", _WORKSPACE))
        await pool.release_resident()

        assert resident.closed
        assert not per_turn.closed
        assert pool.get("per_turn", _WORKSPACE) is per_turn
        # The released ACP backend is recreated lazily by the next turn.
        assert pool.get("resident", _WORKSPACE) is not resident

    assert len(factory.created["resident"]) == 2
    assert len(factory.created["per_turn"]) == 1


@pytest.mark.asyncio
async def test_release_resident_closes_the_acp_backend_of_every_workspace() -> None:
    pool = _pool(resident="acp")
    factory = _Factory()

    with patch(_POOL_FACTORY, factory):
        in_a = _fake(pool.get("resident", absolute("work", "a")))
        in_b = _fake(pool.get("resident", absolute("work", "b")))
        await pool.release_resident()

    assert in_a.closed
    assert in_b.closed


@pytest.mark.asyncio
async def test_release_resident_leaves_a_cli_only_pool_untouched() -> None:
    pool = _pool(first="cli", second="cli")
    factory = _Factory()

    with patch(_POOL_FACTORY, factory):
        backends = [_fake(pool.get("first", _WORKSPACE)), _fake(pool.get("second", _WORKSPACE))]
        await pool.release_resident()

        assert not any(backend.closed for backend in backends)
        assert [_fake(pool.get("first", _WORKSPACE)), _fake(pool.get("second", _WORKSPACE))] == backends


@pytest.mark.asyncio
async def test_release_resident_is_a_noop_before_any_backend_exists() -> None:
    await _pool(resident="acp").release_resident()


@pytest.mark.asyncio
async def test_release_resident_swallows_a_failing_close_and_still_drops_the_backend() -> None:
    pool = _pool(resident="acp")
    factory = _Factory(failing_close=frozenset({"resident"}))

    with patch(_POOL_FACTORY, factory):
        broken = _fake(pool.get("resident", _WORKSPACE))
        await pool.release_resident()

        assert broken.closed
        assert pool.get("resident", _WORKSPACE) is not broken
