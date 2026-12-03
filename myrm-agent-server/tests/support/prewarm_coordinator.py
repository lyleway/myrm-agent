"""Stand-ins the turn prewarm coordinator tests share: a chat's params and the brief a prewarm carries."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

COORDINATOR = "app.services.agent.execution_cache.prewarm.coordinator"
PREVIEW: dict[str, object] = {"snapshot_id": "snap-1", "items": []}
SNAPSHOT: dict[str, object] = {"snapshot_id": "snap-1"}


def chat_params(chat_id: str, *, enable_memory: bool = False, incognito: bool = False) -> MagicMock:
    """The params of a turn in ``chat_id`` that reach the coordinator."""
    params = MagicMock()
    params.chat_id = chat_id
    params.agent_id = "default"
    params.incognito_mode = incognito
    params.enable_memory = enable_memory
    return params


async def settle(*tasks: asyncio.Task[object]) -> None:
    """Cancel ``tasks`` and wait until every one of them has ended."""
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
