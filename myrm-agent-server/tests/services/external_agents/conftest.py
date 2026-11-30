"""Fixtures of the chat permission broker's tests: an approvals database, the bus it publishes to, the approvals it opens."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database.models.approval import ApprovalRecord
from app.database.models.base import Base
from app.services.approvals.external_agent_permission import pending_permission_answers
from app.services.approvals.registry import ApprovalRegistry


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'approvals.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def bus(session_factory: async_sessionmaker[AsyncSession]) -> Iterator[MagicMock]:
    @asynccontextmanager
    async def get_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    bus = MagicMock()
    with (
        patch("app.services.approvals.registry.get_session", get_session),
        patch("app.services.approvals.chat_peer_card.get_session", get_session),
        patch("app.services.approvals.registry.get_event_bus", return_value=bus),
        patch.object(ApprovalRegistry, "_sync_copilot_pending", AsyncMock()),
    ):
        yield bus
    assert pending_permission_answers.waiting_count == 0, "a decision left its request waiting"


@pytest.fixture
def created() -> Iterator[list[ApprovalRecord]]:
    """The approvals the broker opens, in order."""
    create = ApprovalRegistry.create_approval
    records: list[ApprovalRecord] = []

    async def spy(**kwargs: object) -> ApprovalRecord:
        record = await create(**kwargs)
        records.append(record)
        return record

    with patch.object(ApprovalRegistry, "create_approval", spy):
        yield records
