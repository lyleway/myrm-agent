from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.core.channel_bridge import config_cache


@pytest.mark.asyncio
async def test_await_memory_manager_config_invalidation_waits_for_close() -> None:
    close_managers = AsyncMock()

    with (
        patch.object(config_cache, "_invalidate_platform_dedup_llm_cache_sync") as sync_inv,
        patch(
            "app.core.memory.adapters.setup.close_cached_memory_managers",
            close_managers,
        ),
    ):
        await config_cache.await_memory_manager_config_invalidation()

    sync_inv.assert_called_once()
    close_managers.assert_awaited_once()
