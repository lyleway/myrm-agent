"""Which approval policy a spawned background task asks to run under.

[INPUT]
- app.core.channel_bridge.background_task_handler::ChannelBackgroundTaskHandler (POS: the Kanban-backed spawn of background work)
- app.core.channel_bridge.persistent_background::inherits_approval_policy (POS: how the run entry reads that choice from the task's metadata)

[OUTPUT]
Pins that a task spawned with ``inherit_approval_policy`` is stored with that choice in its metadata, where the run entry
reads it, and that a task spawned without it is stored without: only a spawn that asks to be judged under the saved policy
gets it.

[POS]
tests/core/channel_bridge/test_background_task_handler_policy.py
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.kanban.types import KanbanTask

from app.channels.types import InboundMessage
from app.core.channel_bridge.background_task_handler import ChannelBackgroundTaskHandler
from app.core.channel_bridge.persistent_background import (
    BACKGROUND_SOURCE_BTW,
    BACKGROUND_SOURCE_VOICE,
    inherits_approval_policy,
)

_PROMPT = "Look into it."

_Spawn = Callable[[ChannelBackgroundTaskHandler, InboundMessage], Awaitable[str]]


async def _metadata_stored_by(spawn: _Spawn) -> dict[str, object]:
    """The metadata a task has at the moment the handler saves it, for the spawn ``spawn`` makes."""
    task = KanbanTask(task_id="t1", board_id="board-1", title=_PROMPT)
    stored: list[dict[str, object]] = []

    async def save_task(saved: KanbanTask) -> None:
        stored.append(dict(saved.metadata))

    service = MagicMock()
    service.add_task = AsyncMock(return_value=task)
    service.store.save_task = AsyncMock(side_effect=save_task)
    handler = ChannelBackgroundTaskHandler()
    message = InboundMessage(channel="voice_bridge", sender_id="chat-1", chat_id="chat-1", content="", user_id="local-user")

    with (
        patch("app.services.kanban.KanbanService") as service_class,
        patch.object(handler, "_ensure_system_board", new=AsyncMock(return_value="board-1")),
        patch.object(handler, "_count_running", new=AsyncMock(return_value=0)),
    ):
        service_class.get_instance.return_value = service
        await spawn(handler, message)

    assert len(stored) == 1
    return stored[0]


@pytest.mark.asyncio
async def test_a_task_spawned_to_inherit_the_approval_policy_is_stored_with_that_choice() -> None:
    async def spawn(handler: ChannelBackgroundTaskHandler, message: InboundMessage) -> str:
        return await handler.spawn_background(
            message, _PROMPT, background_source=BACKGROUND_SOURCE_VOICE, inherit_approval_policy=True
        )

    assert inherits_approval_policy(await _metadata_stored_by(spawn))


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [BACKGROUND_SOURCE_BTW, BACKGROUND_SOURCE_VOICE])
async def test_a_task_spawned_without_the_choice_is_stored_without_it(source: str) -> None:
    async def spawn(handler: ChannelBackgroundTaskHandler, message: InboundMessage) -> str:
        return await handler.spawn_background(message, _PROMPT, background_source=source)

    assert not inherits_approval_policy(await _metadata_stored_by(spawn))
