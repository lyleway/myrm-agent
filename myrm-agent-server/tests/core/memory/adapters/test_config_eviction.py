"""A model-config change evicts the cached memory managers and nothing else the process holds.

The embedded Qdrant store is one shared client per path: the FAQ interceptor keeps the one it was built with for as long
as its embedding config is unchanged, so a client closed under it makes every later FAQ check retry and miss. The
cascade manager depends on no model, so a change of models does not rebuild it either. Only process shutdown releases
the cascade manager and the embedded stores.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.vector.qdrant import clear_embedded_stores, create_embedded_store

from app.core.channel_bridge import config_cache
from app.core.memory.adapters import cascade, setup


@pytest.fixture(autouse=True)
async def clean_process_state() -> AsyncIterator[None]:
    yield
    setup._memory_manager_cache.clear()
    await clear_embedded_stores()


def _closable() -> MagicMock:
    holder = MagicMock()
    holder.close = AsyncMock()
    return holder


def _cache_a_manager() -> MagicMock:
    manager = _closable()
    setup._memory_manager_cache[("test-manager",)] = manager
    return manager


async def test_a_config_change_closes_the_cached_managers() -> None:
    manager = _cache_a_manager()

    await config_cache.await_memory_manager_config_invalidation()

    manager.close.assert_awaited_once()
    assert not setup._memory_manager_cache


async def test_a_config_change_leaves_the_shared_embedded_store_usable(tmp_path: Path) -> None:
    store = await create_embedded_store(str(tmp_path / "vector_store"))

    await config_cache.await_memory_manager_config_invalidation()

    assert await store.health_check() is True


async def test_a_config_change_leaves_the_cascade_manager_open() -> None:
    cascade_manager = _closable()

    with patch.object(cascade, "_cascade_manager", cascade_manager):
        await config_cache.await_memory_manager_config_invalidation()

        cascade_manager.close.assert_not_awaited()
        assert cascade._cascade_manager is cascade_manager


async def test_process_shutdown_releases_the_managers_the_cascade_manager_and_the_embedded_stores(
    tmp_path: Path,
) -> None:
    path = str(tmp_path / "vector_store")
    store = await create_embedded_store(path)
    manager = _cache_a_manager()
    cascade_manager = _closable()

    with patch.object(cascade, "_cascade_manager", cascade_manager):
        await setup.shutdown_cached_memory_managers()

    manager.close.assert_awaited_once()
    cascade_manager.close.assert_awaited_once()
    assert await store.health_check() is False
    assert await create_embedded_store(path) is not store
