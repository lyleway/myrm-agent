"""The daily journal gives every time with the UTC offset it was stored in, so the page reads one instant in every zone.

SQLite hands a ``DateTime(timezone=True)`` column back without its offset. Serialized as it is, the text names no zone and the
browser's ``new Date`` reads it as the viewer's own clock: the timeline would print the UTC clock to a viewer east or west of UTC.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.statistics.daily_journal import _fetch_approvals, _fetch_cron_runs, _fetch_kanban_events, _fetch_sessions
from app.database.models import Base, Chat
from app.database.models.approval import ApprovalRecord
from app.database.models.cron import CronRunModel
from app.database.models.kanban import KanbanTaskEventModel

_INSTANT = datetime(2026, 3, 10, 20, 30, 15, tzinfo=UTC)
_INSTANT_TEXT = "2026-03-10T20:30:15+00:00"
_DAY = (datetime(2026, 3, 10, tzinfo=UTC), datetime(2026, 3, 11, tzinfo=UTC))


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_every_source_names_utc_on_each_time(db_session: AsyncSession) -> None:
    db_session.add_all(
        [
            Chat(id="c1", title="Chat", created_at=_INSTANT),
            ApprovalRecord(
                id="a1", agent_id="agent", action_type="bash", status="APPROVED", created_at=_INSTANT, resolved_at=_INSTANT
            ),
            ApprovalRecord(
                id="a2",
                agent_id="agent",
                action_type="bash",
                status="PENDING",
                created_at=_INSTANT + timedelta(seconds=1),
                resolved_at=None,
            ),
            CronRunModel(id="r1", job_id="j1", started_at=_INSTANT, finished_at=_INSTANT, duration_ms=1, status="success"),
            KanbanTaskEventModel(task_id="t1", kind="created", created_at=_INSTANT),
        ]
    )
    await db_session.commit()
    start, end = _DAY

    sessions = await _fetch_sessions(db_session, start, end, None)
    approvals = await _fetch_approvals(db_session, start, end)
    cron_runs = await _fetch_cron_runs(db_session, start, end)
    kanban_events = await _fetch_kanban_events(db_session, start, end)

    assert [row["started_at"] for row in sessions] == [_INSTANT_TEXT]
    assert [(row["created_at"], row["resolved_at"]) for row in approvals] == [
        (_INSTANT_TEXT, _INSTANT_TEXT),
        ("2026-03-10T20:30:16+00:00", None),
    ]
    assert [row["started_at"] for row in cron_runs] == [_INSTANT_TEXT]
    assert [row["created_at"] for row in kanban_events] == [_INSTANT_TEXT]
