"""The language a Realtime or Gemini Live voice session's background task reports in.

These entrances carry no session language, so the task takes the language the user chose for the app (the source the
channel slash commands and cron delivery notes read), and its chat notices follow it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.voice.realtime import RealtimeToolExecRequest
from app.api.voice.realtime_background import BACKGROUND_TOOL_HANDLERS
from app.core.channel_bridge.background_task_handler import ChannelBackgroundTaskHandler


@contextmanager
def _kanban_behind(handler: ChannelBackgroundTaskHandler, user_locale: str) -> Iterator[MagicMock]:
    """A real task handler on a mocked Kanban service, with the user's saved app language set to ``user_locale``."""
    svc = MagicMock()
    svc.add_task = AsyncMock(return_value=MagicMock(task_id="task-1"))
    handler._system_board_id = "board_sys"
    with (
        patch("app.services.kanban.KanbanService") as service_cls,
        patch.object(handler, "_count_running", new_callable=AsyncMock, return_value=0),
        patch("app.api.voice.realtime_background._get_handler", return_value=handler),
        patch("app.core.channel_bridge.locale_provider.resolve_user_locale", new_callable=AsyncMock) as resolve,
    ):
        service_cls.get_instance.return_value = svc
        resolve.return_value = user_locale
        yield svc


@pytest.mark.asyncio
@pytest.mark.parametrize("user_locale", ["zh-CN", "en"])
async def test_the_task_records_the_users_app_language(user_locale: str) -> None:
    request = RealtimeToolExecRequest(
        tool_name="run_background_task",
        arguments={"task": "整理本周的会议纪要"},
        chat_id="chat-1",
    )
    with _kanban_behind(ChannelBackgroundTaskHandler(), user_locale) as svc:
        response = await BACKGROUND_TOOL_HANDLERS["run_background_task"](request)

    assert response.error is None
    task_metadata = svc.add_task.await_args.kwargs["metadata_patch"]
    assert task_metadata["channel"] == "realtime_voice"
    assert task_metadata["locale"] == user_locale
