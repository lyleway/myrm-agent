"""Cron times read back from a real SQLite file carry their UTC offset on every surface that shows them.

The REST job route, the heartbeat panel, the voice reminder list and the situation report each read a job's time from the
SQL store. A column that read a time back naive would show it without an offset, and the situation report would fail its
subtraction and drop its section without a word.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from myrm_agent_harness.toolkits.cron import CronConfig, CronManager, CronScheduler
from myrm_agent_harness.toolkits.cron.situation import SituationContext
from myrm_agent_harness.toolkits.cron.types import CronJob, JobResult, JobType, Schedule, ScheduleKind

from app.api.cron.routes import heartbeat_router, helpers, jobs_router
from app.api.voice.realtime import RealtimeToolExecRequest
from app.api.voice.realtime_background import BACKGROUND_TOOL_HANDLERS
from app.core.cron.adapters import setup
from app.core.cron.adapters.situation_sections import PendingRemindersSection
from app.core.cron.adapters.sqlalchemy_store import SqlAlchemyCronStore
from tests.support.policy_sqlite import policy_database


class _NoDelivery:
    async def deliver(self, job: CronJob, result: JobResult) -> None:
        del job, result


@pytest_asyncio.fixture
async def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[SqlAlchemyCronStore]:
    async with policy_database(tmp_path / "cron.db", monkeypatch):
        cron_store = SqlAlchemyCronStore()
        scheduler = CronScheduler(store=cron_store, runners={}, delivery=_NoDelivery(), config=CronConfig())
        manager = CronManager(cron_store, scheduler, shell_enabled=True)
        monkeypatch.setattr(helpers, "_get_manager", lambda: manager)
        monkeypatch.setattr(setup, "get_cron_manager", lambda: manager)
        monkeypatch.setattr(setup, "get_cron_store", lambda: cron_store)
        yield cron_store


def _reminder(run_at: datetime) -> CronJob:
    return CronJob(
        id="stretch",
        name="Voice Reminder: Stretch",
        job_type=JobType.REMINDER,
        schedule=Schedule(kind=ScheduleKind.ONCE, run_at=run_at),
        prompt="Stretch",
        next_run_at=run_at,
    )


def _assert_carries_utc_offset(text: str | None) -> None:
    # Pydantic writes UTC as "Z" and isoformat as "+00:00"; both name a zero offset, a naive time names none.
    assert text is not None
    assert datetime.fromisoformat(text).utcoffset() == timedelta(0), f"no UTC offset in {text!r}"


async def test_the_job_route_reads_the_next_run_back_with_its_utc_offset(store: SqlAlchemyCronStore) -> None:
    app = FastAPI()
    app.include_router(jobs_router, prefix="/cron")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(
            "/cron/",
            json={
                "name": "digest",
                "job_type": "agent",
                "schedule": {"kind": "interval", "interval_ms": 300_000},
                "prompt": "check",
            },
        )
        assert created.status_code == 201
        read = await client.get(f"/cron/{created.json()['id']}")

    assert read.status_code == 200
    _assert_carries_utc_offset(read.json()["next_run_at"])


async def test_the_heartbeat_status_reads_its_next_check_back_with_its_utc_offset(store: SqlAlchemyCronStore) -> None:
    app = FastAPI()
    app.include_router(heartbeat_router, prefix="/cron")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        enabled = await client.post("/cron/heartbeat/enable", json={})
        assert enabled.status_code == 200
        status = await client.get("/cron/heartbeat/status")

    assert status.status_code == 200
    _assert_carries_utc_offset(status.json()["next_run_at"])


async def test_the_voice_reminder_list_reads_the_next_run_back_with_its_utc_offset(store: SqlAlchemyCronStore) -> None:
    await store.save_job(_reminder(datetime.now(UTC) + timedelta(hours=3)))

    response = await BACKGROUND_TOOL_HANDLERS["list_reminders"](
        RealtimeToolExecRequest(tool_name="list_reminders", arguments={}),
    )

    assert response.error is None and response.result is not None
    [reminder] = json.loads(response.result)["reminders"]
    _assert_carries_utc_offset(reminder["next_run_at"])


async def test_the_situation_report_keeps_a_pending_reminder_it_reads_from_the_store(store: SqlAlchemyCronStore) -> None:
    await store.save_job(_reminder(datetime.now(UTC) + timedelta(hours=3)))

    section = await PendingRemindersSection().build(SituationContext(last_tick_at=None, agent_id="agent", user_id="user"))

    assert section == '- "Voice Reminder: Stretch" — triggers in 3.0h'
