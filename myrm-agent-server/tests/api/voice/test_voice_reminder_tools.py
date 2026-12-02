"""Unit and integration tests for Voice-Native Reminder tools (set_reminder, cancel_reminder, list_reminders).

Validates:
1. Realtime & Gemini Live function declarations include reminder tools.
2. Direct execution via BACKGROUND_TOOL_HANDLERS creates/cancels/lists JobType.REMINDER cron jobs.
3. A run notice publishes voice_background_task_done for duplex voice announce.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.cron import CronNotice, CronNoticeKind
from myrm_agent_harness.toolkits.cron.manager import CronManager
from myrm_agent_harness.toolkits.cron.stores import InMemoryCronStore
from myrm_agent_harness.toolkits.cron.types import CronJob, JobType, Schedule, ScheduleKind

from app.api.voice.realtime import RealtimeToolExecRequest, RealtimeToolExecResponse
from app.api.voice.realtime_background import BACKGROUND_TOOL_HANDLERS
from app.api.voice.tool_catalog import build_realtime_tools
from app.api.voice.voice_memory_context import VoiceMemoryContext
from app.core.cron.notifier import publish_cron_notice


@pytest.mark.asyncio
async def test_realtime_tool_catalog_includes_reminder_tools() -> None:
    """Verify set_reminder, cancel_reminder, list_reminders are always declared in Realtime tools."""
    ctx = VoiceMemoryContext(enable_memory=True, enable_wiki=True, enable_conversation_search=True)
    tools = build_realtime_tools(enabled_builtin_tools=(), memory_context=ctx)
    tool_names = {t.name for t in tools}

    assert "set_reminder" in tool_names
    assert "cancel_reminder" in tool_names
    assert "list_reminders" in tool_names


@pytest.mark.asyncio
async def test_gemini_live_includes_reminder_tools() -> None:
    """Verify Gemini Live tool declarations include reminder tools."""
    from app.api.voice.gemini_live import _build_gemini_tools

    ctx = VoiceMemoryContext(enable_memory=True, enable_wiki=False, enable_conversation_search=False)
    tools = _build_gemini_tools(enabled_builtin_tools=(), memory_context=ctx)
    tool_names = {t.name for t in tools}

    assert "set_reminder" in tool_names
    assert "cancel_reminder" in tool_names
    assert "list_reminders" in tool_names


@pytest.mark.asyncio
async def test_set_reminder_execution_relative_minutes() -> None:
    """Test set_reminder with relative minutes_later param."""
    set_reminder_handler = BACKGROUND_TOOL_HANDLERS["set_reminder"]

    mock_job = CronJob(
        id="cron-reminder-123",
        name="Voice Reminder: drink water",
        job_type=JobType.REMINDER,
        schedule=Schedule(kind=ScheduleKind.ONCE, run_at=datetime.now(timezone.utc)),
        prompt="drink water",
    )

    mock_mgr = AsyncMock()
    mock_mgr.create_job.return_value = mock_job

    with patch("app.core.cron.adapters.setup.get_cron_manager", return_value=mock_mgr):
        req = RealtimeToolExecRequest(
            tool_name="set_reminder",
            arguments={"content": "drink water", "minutes_later": 10},
            chat_id="chat-test-voice-1",
        )
        resp = await set_reminder_handler(req)

        assert resp.error is None
        assert resp.result is not None
        data = json.loads(resp.result)
        assert data["success"] is True
        assert data["job_id"] == "cron-reminder-123"
        assert data["content"] == "drink water"

        mock_mgr.create_job.assert_awaited_once()
        call_kwargs = mock_mgr.create_job.call_args.kwargs
        assert call_kwargs["job_type"] == JobType.REMINDER
        assert call_kwargs["prompt"] == "drink water"
        assert call_kwargs["chat_id"] == "chat-test-voice-1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("schedule_time", "expected_utc"),
    [
        ("2031-03-14T09:45:00Z", datetime(2031, 3, 14, 9, 45, tzinfo=timezone.utc)),
        ("2031-03-14T17:45:00+08:00", datetime(2031, 3, 14, 9, 45, tzinfo=timezone.utc)),
        ("2031-03-13T22:45:00-11:00", datetime(2031, 3, 14, 9, 45, tzinfo=timezone.utc)),
    ],
    ids=["z-suffix", "positive-offset", "negative-offset"],
)
async def test_set_reminder_absolute_time_is_reported_as_the_utc_instant(schedule_time: str, expected_utc: datetime) -> None:
    """The confirmation the voice model reads back names the instant that was scheduled, whatever offset it was given."""
    set_reminder_handler = BACKGROUND_TOOL_HANDLERS["set_reminder"]
    mock_job = CronJob(
        id="cron-reminder-456",
        name="Voice Reminder: submit the report",
        job_type=JobType.REMINDER,
        schedule=Schedule(kind=ScheduleKind.ONCE, run_at=expected_utc),
        prompt="submit the report",
    )
    mock_mgr = AsyncMock()
    mock_mgr.create_job.return_value = mock_job

    with patch("app.core.cron.adapters.setup.get_cron_manager", return_value=mock_mgr):
        resp = await set_reminder_handler(
            RealtimeToolExecRequest(
                tool_name="set_reminder",
                arguments={"content": "submit the report", "schedule_time": schedule_time},
                chat_id="chat-test-voice-1",
            )
        )

    assert resp.error is None
    assert resp.result is not None
    data = json.loads(resp.result)
    assert data["scheduled_at"] == expected_utc.isoformat()
    assert data["message"] == "Reminder set for 2031-03-14 09:45:00 UTC"
    scheduled = mock_mgr.create_job.call_args.kwargs["schedule"].run_at
    assert scheduled == expected_utc
    assert scheduled.utcoffset() == timedelta(0)


_STAND_UP_AT = datetime(2031, 3, 14, 9, 45, tzinfo=timezone.utc)


async def _set_reminder(**time_arguments: object) -> tuple[RealtimeToolExecResponse, AsyncMock]:
    """Call ``set_reminder`` with the given time parameters over a recording manager."""
    manager = AsyncMock()
    manager.create_job.return_value = CronJob(
        id="cron-reminder-789",
        name="Voice Reminder: stand up",
        job_type=JobType.REMINDER,
        schedule=Schedule(kind=ScheduleKind.ONCE, run_at=_STAND_UP_AT),
        prompt="stand up",
    )
    with patch("app.core.cron.adapters.setup.get_cron_manager", return_value=manager):
        reply = await BACKGROUND_TOOL_HANDLERS["set_reminder"](
            RealtimeToolExecRequest(
                tool_name="set_reminder",
                arguments={"content": "stand up", **time_arguments},
                chat_id="chat-test-voice-1",
            )
        )
    return reply, manager


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("time_arguments", "named"),
    [
        ({}, "No reminder time was given"),
        ({"schedule_time": "tomorrow at 9"}, "schedule_time 'tomorrow at 9'"),
        ({"schedule_time": "2031-03-14T09:45:00"}, "schedule_time '2031-03-14T09:45:00' has no UTC offset"),
        ({"minutes_later": "soon"}, "minutes_later 'soon'"),
        ({"minutes_later": 0}, "minutes_later 0"),
        ({"minutes_later": -5}, "minutes_later -5"),
        ({"minutes_later": 1e300}, "minutes_later 1e+300"),
        ({"minutes_later": "soon", "schedule_time": "tomorrow"}, "minutes_later 'soon'"),
    ],
    ids=["nothing", "prose", "no-offset", "word", "zero", "negative", "beyond-the-calendar", "both-unreadable"],
)
async def test_set_reminder_refuses_a_time_it_cannot_read_instead_of_picking_one(
    time_arguments: dict[str, object], named: str
) -> None:
    """A reminder at a time nobody asked for is worse than none: the model is told what was wrong and asked again."""
    reply, manager = await _set_reminder(**time_arguments)

    assert reply.result is None
    assert reply.error is not None
    assert named in reply.error
    assert "minutes_later" in reply.error and "schedule_time" in reply.error
    manager.create_job.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("no_duration", ["soon", 0, ""], ids=["word", "zero", "blank"])
async def test_set_reminder_reads_schedule_time_when_minutes_later_carries_no_duration(no_duration: object) -> None:
    """Models fill unused optional parameters with a placeholder; the time they did give is still honoured."""
    reply, manager = await _set_reminder(minutes_later=no_duration, schedule_time="2031-03-14T17:45:00+08:00")

    assert reply.error is None
    assert manager.create_job.call_args.kwargs["schedule"].run_at == _STAND_UP_AT


@pytest.mark.asyncio
async def test_cancel_and_list_reminders() -> None:
    """cancel_reminder removes the job from a real manager; a mocked manager cannot catch swapped arguments."""
    cancel_handler = BACKGROUND_TOOL_HANDLERS["cancel_reminder"]
    list_handler = BACKGROUND_TOOL_HANDLERS["list_reminders"]

    store = InMemoryCronStore()
    mgr = CronManager(store=store, scheduler=MagicMock(), shell_enabled=False)
    schedule = Schedule(kind=ScheduleKind.ONCE, run_at=datetime.now(timezone.utc) + timedelta(hours=1))
    standup = await mgr.create_job("Voice Reminder: team standup", JobType.REMINDER, schedule, prompt="team standup")
    water = await mgr.create_job("Voice Reminder: drink water", JobType.REMINDER, schedule, prompt="drink water")

    with patch("app.core.cron.adapters.setup.get_cron_manager", return_value=mgr):
        # 1. List reminders
        list_resp = await list_handler(
            RealtimeToolExecRequest(tool_name="list_reminders", arguments={}, chat_id="chat-test-voice-1")
        )
        assert list_resp.error is None
        list_data = json.loads(list_resp.result)
        assert list_data["count"] == 2
        assert {reminder["id"] for reminder in list_data["reminders"]} == {standup.id, water.id}

        # 2. Cancel reminder by content match
        cancel_resp = await cancel_handler(
            RealtimeToolExecRequest(tool_name="cancel_reminder", arguments={"content": "standup"}, chat_id="chat-test-voice-1")
        )
        assert cancel_resp.error is None
        cancel_data = json.loads(cancel_resp.result)
        assert cancel_data["cancelled"] is True
        assert cancel_data["job_id"] == standup.id
        assert await store.get_job(standup.id) is None
        assert await store.get_job(water.id) is not None

        # 3. Cancel reminder by id
        cancel_resp = await cancel_handler(
            RealtimeToolExecRequest(tool_name="cancel_reminder", arguments={"reminder_id": water.id}, chat_id="chat-test-voice-1")
        )
        assert cancel_resp.error is None
        assert json.loads(cancel_resp.result)["cancelled"] is True
        assert await store.list_jobs() == []


@pytest.mark.asyncio
async def test_cron_run_notice_triggers_system_notification_with_voice_bg_done() -> None:
    """A run notice publishes SYSTEM_NOTIFICATION with kind=voice_background_task_done."""
    from app.services.event.app_event_bus import AppEventType, get_event_bus

    bus = get_event_bus()
    q = bus.subscribe()

    try:
        await publish_cron_notice(
            CronNotice(
                kind=CronNoticeKind.RUN_SUCCEEDED,
                job_name="Voice Reminder: Drink Water",
                text="Drink water now",
                chat_id="chat-voice-777",
            )
        )

        events = []
        while not q.empty():
            events.append(q.get_nowait())

        # The bus is process-global: keep only this notice's notification, other tests may publish concurrently.
        cron_events = [e for e in events if e.event_type == AppEventType.CRON_UPDATED]
        sys_events = [
            e
            for e in events
            if e.event_type == AppEventType.SYSTEM_NOTIFICATION and e.data["meta_data"]["chat_id"] == "chat-voice-777"
        ]

        assert len(cron_events) >= 1
        assert len(sys_events) >= 1

        sys_event = sys_events[0]
        assert sys_event.data["meta_data"]["kind"] == "voice_background_task_done"
        assert sys_event.data["meta_data"]["chat_id"] == "chat-voice-777"
        assert sys_event.data["meta_data"]["source"] == "cron_reminder"
    finally:
        bus.unsubscribe(q)
