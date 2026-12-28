"""The usage window reads ``start`` and ``end`` as instants, whatever offset the client wrote.

SQLite keeps a bare wall-clock time and the driver formats a bound aware value by its wall clock, so a window that kept
the client's offset would move by that offset. ``_parse_date`` puts every bound on UTC before it reaches the query.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.api.statistics.router.usage import _parse_date, get_usage_statistics
from app.core.utils.errors.http import StandardHTTPException
from app.database.models import Base, Chat, Message

_CHAT_ID = "chat-usage-window"
_BEFORE_WINDOW = datetime(2025, 12, 31, 15, 0, tzinfo=UTC)  # 23:00 at UTC+8 on 2025-12-31
_INSIDE_WINDOW = datetime(2025, 12, 31, 17, 0, tzinfo=UTC)  # 01:00 at UTC+8 on 2026-01-01
_USAGE = {"usage": {"prompt_tokens": 60, "completion_tokens": 40, "total_tokens": 100}}


@pytest_asyncio.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)()
    session.add(Chat(id=_CHAT_ID))
    for message_id, moment in (("before", _BEFORE_WINDOW), ("inside", _INSIDE_WINDOW)):
        session.add(
            Message(
                id=message_id,
                chat_id=_CHAT_ID,
                role="assistant",
                content="answer",
                sent_at=moment,
                sent_timezone="UTC",
                created_at=moment,
                extra_data=_USAGE,
            )
        )
    await session.commit()
    yield session
    await session.close()
    await engine.dispose()


async def _calls_in_window(db: AsyncSession, *, start: str | None = None, end: str | None = None) -> int:
    response = await get_usage_statistics(start=start, end=end, db=db)
    return int(json.loads(response.body)["data"]["calls"])


@pytest.mark.parametrize("start", ["2026-01-01T00:00:00+08:00", "2025-12-31T16:00:00Z", "2025-12-31T16:00:00"])
async def test_a_start_with_an_offset_selects_the_messages_at_that_instant(db: AsyncSession, start: str) -> None:
    assert await _calls_in_window(db, start=start) == 1


@pytest.mark.parametrize("end", ["2026-01-01T00:00:00+08:00", "2025-12-31T16:00:00Z", "2025-12-31T16:00:00"])
async def test_an_end_with_an_offset_selects_the_messages_before_that_instant(db: AsyncSession, end: str) -> None:
    assert await _calls_in_window(db, end=end) == 1


def test_a_bound_with_an_offset_is_the_same_instant_in_utc() -> None:
    parsed = _parse_date("2026-01-01T00:00:00+08:00", "start")

    assert parsed == datetime(2025, 12, 31, 16, 0, tzinfo=UTC)
    assert parsed.utcoffset() == timedelta(0)


def test_a_bound_beyond_the_utc_calendar_is_refused_as_invalid() -> None:
    with pytest.raises(StandardHTTPException):
        _parse_date("9999-12-31T23:59:59-05:00", "end")
