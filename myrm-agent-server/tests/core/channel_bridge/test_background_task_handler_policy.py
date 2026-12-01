"""Which approval policy a spawned background task asks to run under, and that the task starts out with that choice.

[INPUT]
- app.core.channel_bridge.background_task_handler::ChannelBackgroundTaskHandler (POS: the Kanban-backed spawn of background work)
- app.core.channel_bridge.persistent_background::inherits_approval_policy (POS: how the run entry reads that choice from the task's metadata)
- app.services.kanban::KanbanService (POS: the Kanban business service; here the real one, with a live dispatcher)

[OUTPUT]
Pins that a task spawned with ``inherit_approval_policy`` is created with that choice in its metadata, where the run
entry reads it, and that a task spawned without it is created without: only a spawn that asks to be judged under the
saved policy gets it. Pins that a task is created complete: a live dispatcher runs it while the spawn's later writes
are still waiting on the store, and that first run already reads the choice and the chat its notice goes to.

[POS]
tests/core/channel_bridge/test_background_task_handler_policy.py
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.kanban.types import KANBAN_SOURCE_CHAT_METADATA_KEY, KanbanTask, TaskExecutionResult

from app.channels.types import InboundMessage
from app.core.channel_bridge.background_task_handler import ChannelBackgroundTaskHandler
from app.core.channel_bridge.persistent_background import (
    BACKGROUND_SOURCE_BTW,
    BACKGROUND_SOURCE_VOICE,
    inherits_approval_policy,
)
from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.services.kanban import KanbanService

_PROMPT = "Look into it."
_CHAT_ID = "chat-1"
_RUN_TIMEOUT_SECONDS = 10.0

_Spawn = Callable[[ChannelBackgroundTaskHandler, InboundMessage], Awaitable[str]]


def _message() -> InboundMessage:
    return InboundMessage(channel="voice_bridge", sender_id=_CHAT_ID, chat_id=_CHAT_ID, content="", user_id="local-user")


async def _metadata_created_by(spawn: _Spawn) -> dict[str, object]:
    """The metadata ``add_task`` is given for the spawn ``spawn`` makes."""
    add_task = AsyncMock(return_value=KanbanTask(task_id="t1", board_id="board-1", title=_PROMPT))
    handler = ChannelBackgroundTaskHandler()

    with (
        patch("app.services.kanban.KanbanService") as service_class,
        patch.object(handler, "_ensure_system_board", new=AsyncMock(return_value="board-1")),
        patch.object(handler, "_count_running", new=AsyncMock(return_value=0)),
    ):
        service_class.get_instance.return_value = MagicMock(add_task=add_task)
        await spawn(handler, _message())

    assert add_task.await_args is not None
    metadata: dict[str, object] = add_task.await_args.kwargs["metadata_patch"]
    return metadata


@pytest.mark.asyncio
async def test_a_task_spawned_to_inherit_the_approval_policy_is_created_with_that_choice() -> None:
    async def spawn(handler: ChannelBackgroundTaskHandler, message: InboundMessage) -> str:
        return await handler.spawn_background(
            message, _PROMPT, background_source=BACKGROUND_SOURCE_VOICE, inherit_approval_policy=True
        )

    assert inherits_approval_policy(await _metadata_created_by(spawn))


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [BACKGROUND_SOURCE_BTW, BACKGROUND_SOURCE_VOICE])
async def test_a_task_spawned_without_the_choice_is_created_without_it(source: str) -> None:
    async def spawn(handler: ChannelBackgroundTaskHandler, message: InboundMessage) -> str:
        return await handler.spawn_background(message, _PROMPT, background_source=source)

    assert not inherits_approval_policy(await _metadata_created_by(spawn))


class _FirstRun:
    """The runner behind the dispatcher: keeps the metadata its first task has when the dispatcher hands it over."""

    def __init__(self) -> None:
        self.metadata: dict[str, object] | None = None
        self.started = asyncio.Event()

    async def run(self, task: KanbanTask) -> TaskExecutionResult:
        if self.metadata is None:
            self.metadata = dict(task.metadata)
        self.started.set()
        return TaskExecutionResult.success("done")


@dataclass(frozen=True)
class _LiveBoard:
    """A board of the real service whose dispatcher is running and hands its tasks to ``runner``."""

    service: KanbanService
    board_id: str
    runner: _FirstRun


@pytest.fixture
async def live_board(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_LiveBoard]:
    service = KanbanService()
    # The handler reaches the service through ``get_instance``.
    monkeypatch.setattr(KanbanService, "_instance", service)
    board = await service.create_board(f"policy-{uuid.uuid4().hex[:8]}")
    runner = _FirstRun()
    await service.start_dispatcher(board.board_id, runner)
    yield _LiveBoard(service, board.board_id, runner)
    await service.shutdown()
    await service.store.delete_board(board.board_id)


def _park_writes_after_the_first(store: SqlAlchemyKanbanStore, until: asyncio.Event, monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the first write of a task through and hold every later one until ``until`` is set.

    A busy database serves the dispatcher's reads ahead of a spawn's follow-up writes; here a write that follows the
    creation of the queued task reaches the store only after the dispatcher has run the task.
    """
    save_task = store.save_task
    writes = 0

    async def save_task_when_released(task: KanbanTask) -> KanbanTask:
        nonlocal writes
        writes += 1
        if writes > 1:
            await asyncio.wait_for(until.wait(), timeout=_RUN_TIMEOUT_SECONDS)
        return await save_task(task)

    monkeypatch.setattr(store, "save_task", save_task_when_released)


@pytest.mark.asyncio
async def test_a_spawned_task_is_complete_the_first_time_a_dispatcher_runs_it(
    live_board: _LiveBoard, monkeypatch: pytest.MonkeyPatch
) -> None:
    _park_writes_after_the_first(live_board.service.store, live_board.runner.started, monkeypatch)
    handler = ChannelBackgroundTaskHandler()
    monkeypatch.setattr(handler, "_system_board_id", live_board.board_id)

    await handler.spawn_background(_message(), _PROMPT, background_source=BACKGROUND_SOURCE_VOICE, inherit_approval_policy=True)
    await asyncio.wait_for(live_board.runner.started.wait(), timeout=_RUN_TIMEOUT_SECONDS)

    first_run = live_board.runner.metadata
    assert first_run is not None
    assert inherits_approval_policy(first_run)
    assert first_run["background_source"] == BACKGROUND_SOURCE_VOICE
    assert first_run[KANBAN_SOURCE_CHAT_METADATA_KEY] == _CHAT_ID
