"""Unit tests for situation section implementations.

Validates SystemHealthSection, PendingRemindersSection, PatternDiscoverySection and DailyWorkSummarySection behavior
including the no-content (None) return path that enables heartbeat skip.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.cron.situation import SituationContext
from myrm_agent_harness.toolkits.cron.stores import InMemoryCronStore
from myrm_agent_harness.toolkits.cron.types import (
    CronJob,
    DeliveryConfig,
    JobStatus,
    JobType,
    Schedule,
    ScheduleKind,
)
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.cron.adapters.situation_sections import (
    DailyWorkSummarySection,
    PatternDiscoverySection,
    PendingRemindersSection,
    SystemHealthSection,
)
from app.database.models import Base, Chat
from app.database.models.approval import ApprovalRecord
from app.database.models.cron import CronRunModel

_CRON_STORE_PATH = "app.core.cron.adapters.setup.get_cron_store"


def _ctx(user_id: str = "user-1") -> SituationContext:
    return SituationContext(
        last_tick_at=datetime.now(UTC) - timedelta(minutes=30),
        agent_id="agent-1",
        user_id=user_id,
    )


def _make_job(
    name: str = "test-job",
    status: JobStatus = JobStatus.ACTIVE,
    consecutive_failures: int = 0,
    schedule_kind: ScheduleKind = ScheduleKind.CRON,
    next_run_at: datetime | None = None,
) -> CronJob:
    return CronJob(
        id=f"job-{name}",
        name=name,
        job_type=JobType.AGENT,
        schedule=Schedule(
            kind=schedule_kind,
            expr="0 * * * *" if schedule_kind == ScheduleKind.CRON else None,
            run_at=next_run_at if schedule_kind == ScheduleKind.ONCE else None,
        ),
        status=status,
        prompt="test",
        delivery=DeliveryConfig(channel="chat"),
        consecutive_failures=consecutive_failures,
        next_run_at=next_run_at,
    )


class TestSystemHealthSection:
    @pytest.mark.asyncio
    async def test_no_failures_returns_none(self) -> None:
        store = AsyncMock()
        store.list_jobs = AsyncMock(
            return_value=[
                _make_job("job-a", consecutive_failures=0),
                _make_job("job-b", consecutive_failures=1),
            ]
        )
        with patch(_CRON_STORE_PATH, return_value=store):
            section = SystemHealthSection()
            result = await section.build(_ctx())
        assert result is None

    @pytest.mark.asyncio
    async def test_failures_above_threshold_returns_content(self) -> None:
        store = AsyncMock()
        store.list_jobs = AsyncMock(
            return_value=[
                _make_job("healthy-job", consecutive_failures=0),
                _make_job("failing-job", consecutive_failures=5),
            ]
        )
        with patch(_CRON_STORE_PATH, return_value=store):
            section = SystemHealthSection()
            result = await section.build(_ctx())
        assert result is not None
        assert "failing-job" in result
        assert "5 consecutive failures" in result

    @pytest.mark.asyncio
    async def test_paused_jobs_ignored(self) -> None:
        store = AsyncMock()
        store.list_jobs = AsyncMock(
            return_value=[
                _make_job("paused-fail", status=JobStatus.PAUSED, consecutive_failures=10),
            ]
        )
        with patch(_CRON_STORE_PATH, return_value=store):
            section = SystemHealthSection()
            result = await section.build(_ctx())
        assert result is None

    @pytest.mark.asyncio
    async def test_empty_job_list_returns_none(self) -> None:
        store = AsyncMock()
        store.list_jobs = AsyncMock(return_value=[])
        with patch(_CRON_STORE_PATH, return_value=store):
            section = SystemHealthSection()
            result = await section.build(_ctx())
        assert result is None
        store.list_jobs.assert_awaited_once_with(limit=200)

    @pytest.mark.asyncio
    async def test_a_failing_system_job_is_reported(self) -> None:
        """Health covers every job, the application's own included; the store lists them by default."""
        store = InMemoryCronStore()
        await store.save_job(_make_job("__heartbeat__", consecutive_failures=4))
        with patch(_CRON_STORE_PATH, return_value=store):
            result = await SystemHealthSection().build(_ctx())
        assert result is not None and "__heartbeat__" in result

    @pytest.mark.asyncio
    async def test_threshold_boundary(self) -> None:
        store = AsyncMock()
        store.list_jobs = AsyncMock(
            return_value=[
                _make_job("boundary-2", consecutive_failures=2),
                _make_job("boundary-3", consecutive_failures=3),
            ]
        )
        with patch(_CRON_STORE_PATH, return_value=store):
            section = SystemHealthSection()
            result = await section.build(_ctx())
        assert result is not None
        assert "boundary-3" in result
        assert "boundary-2" not in result


class TestPendingRemindersSection:
    @pytest.mark.asyncio
    async def test_no_active_reminders_returns_none(self) -> None:
        store = AsyncMock()
        store.list_jobs = AsyncMock(
            return_value=[
                _make_job("paused", status=JobStatus.PAUSED),
            ]
        )
        with patch(_CRON_STORE_PATH, return_value=store):
            section = PendingRemindersSection()
            result = await section.build(_ctx())
        assert result is None

    @pytest.mark.asyncio
    async def test_once_job_with_future_trigger(self) -> None:
        store = AsyncMock()
        future = datetime.now(UTC) + timedelta(hours=2)
        store.list_jobs = AsyncMock(
            return_value=[
                _make_job("reminder", schedule_kind=ScheduleKind.ONCE, next_run_at=future),
            ]
        )
        with patch(_CRON_STORE_PATH, return_value=store):
            section = PendingRemindersSection()
            result = await section.build(_ctx())
        assert result is not None
        assert "reminder" in result
        assert "triggers in" in result

    @pytest.mark.asyncio
    async def test_recurring_with_failures(self) -> None:
        store = AsyncMock()
        store.list_jobs = AsyncMock(
            return_value=[
                _make_job("failing-cron", consecutive_failures=2),
            ]
        )
        with patch(_CRON_STORE_PATH, return_value=store):
            section = PendingRemindersSection()
            result = await section.build(_ctx())
        assert result is not None
        assert "2 consecutive failures" in result

    @pytest.mark.asyncio
    async def test_once_job_past_trigger_excluded(self) -> None:
        """ONCE jobs with next_run_at in the past should not appear."""
        store = AsyncMock()
        past = datetime.now(UTC) - timedelta(hours=1)
        store.list_jobs = AsyncMock(
            return_value=[
                _make_job("past-reminder", schedule_kind=ScheduleKind.ONCE, next_run_at=past),
            ]
        )
        with patch(_CRON_STORE_PATH, return_value=store):
            section = PendingRemindersSection()
            result = await section.build(_ctx())
        assert result is None

    @pytest.mark.asyncio
    async def test_asks_the_store_for_the_users_jobs_only(self) -> None:
        store = AsyncMock()
        store.list_jobs = AsyncMock(return_value=[])
        with patch(_CRON_STORE_PATH, return_value=store):
            await PendingRemindersSection().build(_ctx())
        store.list_jobs.assert_awaited_once_with(include_system=False, limit=50)

    @pytest.mark.asyncio
    async def test_system_jobs_are_not_reminders(self) -> None:
        store = InMemoryCronStore()
        await store.save_job(_make_job("__heartbeat__", consecutive_failures=5))
        with patch(_CRON_STORE_PATH, return_value=store):
            result = await PendingRemindersSection().build(_ctx())
        assert result is None


class TestPatternDiscoverySection:
    @pytest.mark.asyncio
    async def test_recent_patterns_are_listed_with_at_most_three_lines_each(self) -> None:
        manager = object()
        patterns = ["Works late\nSkips lunch\nWalks at noon\nNever shown", "Prefers email"]

        with (
            patch("app.services.agent.platform_config.load_platform_embedding_config", AsyncMock(return_value=None)),
            patch("app.core.memory.adapters.setup.create_memory_manager", AsyncMock(return_value=manager)),
            patch(
                "myrm_agent_harness.toolkits.memory.strategies.pattern_discovery.get_recent_patterns",
                AsyncMock(return_value=patterns),
            ) as recent,
        ):
            report = await PatternDiscoverySection().build(_ctx())

        assert report == "- Works late\n- Skips lunch\n- Walks at noon\n- Prefers email"
        recent.assert_awaited_once_with(manager, limit=3)

    @pytest.mark.asyncio
    async def test_no_discovered_pattern_returns_none(self) -> None:
        with (
            patch("app.services.agent.platform_config.load_platform_embedding_config", AsyncMock(return_value=None)),
            patch("app.core.memory.adapters.setup.create_memory_manager", AsyncMock(return_value=object())),
            patch(
                "myrm_agent_harness.toolkits.memory.strategies.pattern_discovery.get_recent_patterns",
                AsyncMock(return_value=[]),
            ),
        ):
            assert await PatternDiscoverySection().build(_ctx()) is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("embedding", [EmbeddingConfig(model="text-embedding-3-small", api_key="sk-embedding"), None])
    async def test_the_manager_is_the_agents_own_and_follows_the_stored_embedding(
        self, embedding: EmbeddingConfig | None
    ) -> None:
        with (
            patch("app.services.agent.platform_config.load_platform_embedding_config", AsyncMock(return_value=embedding)),
            patch("app.core.memory.adapters.setup.create_memory_manager", AsyncMock(return_value=object())) as create,
            patch(
                "myrm_agent_harness.toolkits.memory.strategies.pattern_discovery.get_recent_patterns",
                AsyncMock(return_value=[]),
            ),
        ):
            await PatternDiscoverySection().build(_ctx())

        binding, passed_embedding = create.await_args_list[-1].args
        assert binding.agent_id == "agent-1"
        assert passed_embedding is embedding
        assert create.await_args_list[-1].kwargs == {"approval_required": False}


_NOW = datetime(2026, 3, 11, 9, 0, tzinfo=UTC)
_YESTERDAY = datetime(2026, 3, 10, tzinfo=UTC)


@pytest_asyncio.fixture
async def history_db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def _daily_summary(db: AsyncSession) -> str | None:
    """The summary the section builds at ``_NOW`` over ``db``."""

    @asynccontextmanager
    async def session() -> AsyncIterator[AsyncSession]:
        yield db

    clock = MagicMock(wraps=datetime)
    clock.now.return_value = _NOW
    with (
        patch("app.database.connection.get_session", session),
        patch("app.core.cron.adapters.situation_sections.datetime", clock),
    ):
        return await DailyWorkSummarySection().build(_ctx())


def _chat(chat_id: str, created_at: datetime, *, tokens: int = 0, usd: float = 0.0, deleted: bool = False) -> Chat:
    return Chat(
        id=chat_id,
        title=chat_id,
        created_at=created_at,
        total_tokens=tokens,
        total_usd=usd,
        deleted_at=created_at if deleted else None,
    )


class TestDailyWorkSummarySection:
    @pytest.mark.asyncio
    async def test_a_day_without_activity_returns_none(self, history_db: AsyncSession) -> None:
        history_db.add(_chat("today", _NOW - timedelta(hours=1), tokens=500))
        await history_db.commit()

        assert await _daily_summary(history_db) is None

    @pytest.mark.asyncio
    async def test_only_yesterdays_live_sessions_are_counted(self, history_db: AsyncSession) -> None:
        history_db.add_all(
            [
                _chat("morning", _YESTERDAY + timedelta(hours=8), tokens=12_345, usd=0.5),
                _chat("last-second", _YESTERDAY + timedelta(hours=23, minutes=59, seconds=59), tokens=1_000, usd=0.25),
                _chat("deleted", _YESTERDAY + timedelta(hours=10), tokens=999, usd=9.0, deleted=True),
                _chat("the-day-before", _YESTERDAY - timedelta(seconds=1), tokens=777, usd=7.0),
                _chat("midnight-today", _YESTERDAY + timedelta(days=1), tokens=555, usd=5.0),
            ]
        )
        await history_db.commit()

        assert await _daily_summary(history_db) == "- 2 sessions | 13,345 tokens | $0.75"

    @pytest.mark.asyncio
    async def test_approvals_and_cron_runs_of_yesterday_are_added_when_there_are_any(self, history_db: AsyncSession) -> None:
        history_db.add_all(
            [
                _chat("morning", _YESTERDAY + timedelta(hours=8), tokens=100, usd=0.1),
                ApprovalRecord(
                    id="a1", agent_id="agent", action_type="bash", status="APPROVED", created_at=_YESTERDAY + timedelta(hours=10)
                ),
                ApprovalRecord(
                    id="a2", agent_id="agent", action_type="bash", status="APPROVED", created_at=_YESTERDAY + timedelta(hours=15)
                ),
                ApprovalRecord(
                    id="a3", agent_id="agent", action_type="bash", status="APPROVED", created_at=_YESTERDAY + timedelta(days=1)
                ),
                *[
                    CronRunModel(
                        id=f"r{index}",
                        job_id="job",
                        started_at=_YESTERDAY + timedelta(hours=index),
                        finished_at=_YESTERDAY + timedelta(hours=index),
                        duration_ms=1,
                        status="success",
                    )
                    for index in (1, 2, 3)
                ],
                CronRunModel(
                    id="r-before",
                    job_id="job",
                    started_at=_YESTERDAY - timedelta(seconds=1),
                    finished_at=_YESTERDAY,
                    duration_ms=1,
                    status="success",
                ),
            ]
        )
        await history_db.commit()

        assert await _daily_summary(history_db) == (
            "- 1 sessions | 100 tokens | $0.10\n- 2 approvals resolved\n- 3 cron executions"
        )
