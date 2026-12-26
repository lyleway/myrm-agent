"""Cron timestamps keep their instant on a real SQLite file: stored as UTC, read back with the offset, compared by instant.

A column that drops the type, a read that comes back naive, a comparison bound in local wall-clock time, or a stamp that
moves on an unrelated write would each pass the rest of the suite while the recovery anchor or the situation report
silently went wrong, so each of them is pinned here on the real store.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from myrm_agent_harness.toolkits.cron.types import CronJob, JobType, Schedule, ScheduleKind
from sqlalchemy import DateTime, select, text, update

from app.core.cron.adapters.sqlalchemy_store import SqlAlchemyCronStore
from app.database.column_types import UtcDateTime
from app.database.models import CronInflightModel, CronJobModel, CronRunModel, MonitorStateModel
from tests.support.policy_sqlite import policy_database

_CRON_TABLES = (CronJobModel.__table__, CronRunModel.__table__, MonitorStateModel.__table__, CronInflightModel.__table__)
_INSTANT = datetime(2031, 1, 1, tzinfo=UTC)
_EAST = timezone(timedelta(hours=8))


def _job(job_id: str, next_run_at: datetime | None = None) -> CronJob:
    return CronJob(
        id=job_id,
        name=job_id,
        job_type=JobType.ROUTER,
        schedule=Schedule(kind=ScheduleKind.INTERVAL, interval_ms=3_600_000, stagger_ms=0),
        command="__probe__",
        next_run_at=next_run_at,
    )


def test_every_cron_timestamp_column_is_utc_typed() -> None:
    timestamps = [
        column for table in _CRON_TABLES for column in table.columns if isinstance(column.type, (DateTime, UtcDateTime))
    ]

    assert timestamps, "the cron tables must have timestamp columns to check"
    assert [column.name for column in timestamps if not isinstance(column.type, UtcDateTime)] == []


async def test_a_zoned_instant_is_stored_as_utc_and_read_back_with_its_offset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with policy_database(tmp_path / "cron.db", monkeypatch) as db:
        store = SqlAlchemyCronStore()
        await store.save_job(_job("job", next_run_at=_INSTANT.astimezone(_EAST)))

        async with db.factory() as session:
            stored_text = (await session.execute(text("SELECT next_run_at FROM cron_jobs WHERE id = 'job'"))).scalar_one()
        stored = await store.get_job("job")

    assert str(stored_text).startswith("2031-01-01 00:00:00")
    assert stored is not None and stored.next_run_at == _INSTANT
    assert stored.next_run_at is not None and stored.next_run_at.isoformat() == "2031-01-01T00:00:00+00:00"


async def test_a_naive_value_is_written_and_read_back_as_utc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with policy_database(tmp_path / "cron.db", monkeypatch):
        store = SqlAlchemyCronStore()
        await store.save_job(_job("job", next_run_at=datetime(2031, 1, 1)))
        stored = await store.get_job("job")

    assert stored is not None and stored.next_run_at == _INSTANT


async def test_a_zoned_bound_value_is_compared_by_instant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with policy_database(tmp_path / "cron.db", monkeypatch) as db:
        await SqlAlchemyCronStore().save_job(_job("job", next_run_at=_INSTANT))

        async def due_before(bound: datetime) -> list[str]:
            async with db.factory() as session:
                return list((await session.execute(select(CronJobModel.id).where(CronJobModel.next_run_at <= bound))).scalars())

        assert await due_before(_INSTANT.astimezone(_EAST)) == ["job"]
        assert await due_before((_INSTANT - timedelta(seconds=1)).astimezone(_EAST)) == []


async def test_a_write_that_does_not_name_updated_at_leaves_it_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stamp = datetime(2030, 1, 1, tzinfo=UTC)
    async with policy_database(tmp_path / "cron.db", monkeypatch) as db:
        store = SqlAlchemyCronStore()
        created = await store.save_job(_job("job"))
        await store.save_job(replace(created, updated_at=stamp))

        async with db.factory() as session:
            await session.execute(update(CronJobModel).where(CronJobModel.id == "job").values(agent_id=None))
            row = await session.get(CronJobModel, "job")
            assert row is not None
            row.name = "renamed"
            await session.commit()
        stored = await store.get_job("job")

    assert stored is not None and stored.name == "renamed"
    assert stored.updated_at == stamp
