"""A stored task time is read as UTC wherever the background tasks list and detail are built, on a machine in any time zone.

SQLite hands a datetime back without a zone although the app wrote it as UTC. Read as local time it comes out as many hours
off as the machine's offset: on a UTC+8 machine the Background Tasks panel said a task created a second ago was created eight
hours ago, and a Kanban task sorted eight hours older than a shell job started at the same moment.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.kanban.types import TaskStatus

from app.channels.types import InboundMessage

# The wall-clock time SQLite returns, with no zone: UTC in the stored value.
_CREATED = datetime(2026, 12, 2, 3, 33, 34)
_COMPLETED = datetime(2026, 12, 2, 3, 40, 0)
_CREATED_EPOCH = _CREATED.replace(tzinfo=UTC).timestamp()
_COMPLETED_EPOCH = _COMPLETED.replace(tzinfo=UTC).timestamp()


@pytest.fixture
def utc_plus_eight() -> Iterator[None]:
    """The machine's local zone is UTC+8, where reading a zoneless value as local time is eight hours off."""
    if not hasattr(time, "tzset"):
        pytest.skip("needs time.tzset to change the machine's zone")
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "Asia/Shanghai"
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


def _stored_task() -> SimpleNamespace:
    """A finished voice task as the Kanban store returns it from SQLite."""
    return SimpleNamespace(
        task_id="t1",
        title="remind me",
        description="remind me",
        status=TaskStatus.COMPLETED,
        error="",
        metadata={"background_source": "voice", "chat_id": "chat1", "user_id": "uid1"},
        created_at=_CREATED,
        completed_at=_COMPLETED,
    )


def _kanban_service(task: SimpleNamespace) -> MagicMock:
    service = MagicMock()
    service.store.list_tasks = AsyncMock(return_value=[task])
    service.store.get_task = AsyncMock(return_value=task)
    service.store.list_events = AsyncMock(return_value=[])
    return service


@pytest.mark.asyncio
async def test_the_list_reads_stored_times_as_utc(utc_plus_eight: None) -> None:
    from app.api.background_tasks.router import _list_agent_tasks

    handler = MagicMock()
    handler._ensure_system_board = AsyncMock(return_value="board")
    with (
        patch("app.api.background_tasks.router.get_background_task_handler", return_value=handler),
        patch("app.services.kanban.KanbanService.get_instance", return_value=_kanban_service(_stored_task())),
    ):
        [row] = await _list_agent_tasks()

    assert (row.created_at, row.completed_at) == (_CREATED_EPOCH, _COMPLETED_EPOCH)


@pytest.mark.asyncio
async def test_the_detail_reads_stored_times_as_utc(utc_plus_eight: None) -> None:
    from app.api.background_tasks.router import get_background_task

    with (
        patch("app.api.background_tasks.router.get_background_task_handler", return_value=MagicMock()),
        patch("app.services.kanban.KanbanService.get_instance", return_value=_kanban_service(_stored_task())),
    ):
        row = await get_background_task("t1")

    assert (row.created_at, row.completed_at) == (_CREATED_EPOCH, _COMPLETED_EPOCH)


@pytest.mark.asyncio
async def test_the_slash_command_list_reads_stored_times_as_utc(utc_plus_eight: None) -> None:
    from app.core.channel_bridge.background_task_handler import ChannelBackgroundTaskHandler

    handler = ChannelBackgroundTaskHandler()
    handler._system_board_id = "board"
    message = InboundMessage(channel="test", sender_id="user1", chat_id="chat1", content="", user_id="uid1")
    with patch("app.services.kanban.KanbanService.get_instance", return_value=_kanban_service(_stored_task())):
        [info] = await handler.list_background(message)

    assert (info.created_at, info.completed_at) == (_CREATED_EPOCH, _COMPLETED_EPOCH)
