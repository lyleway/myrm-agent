"""What a chat's pending approvals are for the person holding a paired phone: some they may decide, the rest only counted.

``list_pending_for_chat`` and ``count_pending_for_chat`` answer from one definition of "pending in this chat", so the
list a phone is shown and the number it is told about the rest always add up to what the chat is waiting on.
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database.models.approval import ApprovalRecord
from app.database.models.base import Base
from app.services.approvals.external_agent_permission import ACTION_TYPE
from app.services.approvals.registry import ApprovalRegistry


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'approvals.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture(autouse=True)
def _registry_on_test_db(session_factory: async_sessionmaker[AsyncSession]) -> Iterator[None]:
    @asynccontextmanager
    async def get_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    with patch("app.services.approvals.registry.get_session", get_session):
        yield


async def _seed(
    session_factory: async_sessionmaker[AsyncSession],
    approval_id: str,
    *,
    chat_id: str = "chat-1",
    action_type: str = ACTION_TYPE,
    thread_id: str | None = None,
    status: str = "PENDING",
    minute: int = 0,
) -> None:
    async with session_factory() as db:
        db.add(
            ApprovalRecord(
                id=approval_id,
                agent_id="agent-1",
                chat_id=chat_id,
                thread_id=thread_id,
                action_type=action_type,
                reason="test",
                severity="warning",
                payload={},
                status=status,
                created_at=datetime(2026, 1, 1, 12, minute, tzinfo=timezone.utc),
            )
        )
        await db.commit()


async def _seed_a_busy_chat(session_factory: async_sessionmaker[AsyncSession]) -> None:
    await _seed(session_factory, "late", minute=5)
    await _seed(session_factory, "early", minute=1)
    await _seed(session_factory, "other-chat", chat_id="chat-2")
    await _seed(session_factory, "decided", status="APPROVED")
    await _seed(session_factory, "shell", action_type="shell_command", thread_id="thread-1", minute=3)
    await _seed(session_factory, "inline-draft", action_type="skill_draft", thread_id="thread-2")
    await _seed(session_factory, "background-draft", action_type="skill_draft")


async def test_a_chat_lists_its_own_pending_approvals_of_the_asked_types_oldest_first(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_a_busy_chat(session_factory)

    records = await ApprovalRegistry.list_pending_for_chat("chat-1", {ACTION_TYPE})

    assert [record.id for record in records] == ["early", "late"]


async def test_several_types_are_listed_together(session_factory: async_sessionmaker[AsyncSession]) -> None:
    await _seed_a_busy_chat(session_factory)

    records = await ApprovalRegistry.list_pending_for_chat("chat-1", {ACTION_TYPE, "shell_command"})

    assert [record.id for record in records] == ["early", "shell", "late"]


@pytest.mark.parametrize(("chat_id", "action_types"), [("", {ACTION_TYPE}), ("  ", {ACTION_TYPE}), ("chat-1", set())])
async def test_no_chat_or_no_type_lists_nothing(
    session_factory: async_sessionmaker[AsyncSession], chat_id: str, action_types: set[str]
) -> None:
    await _seed_a_busy_chat(session_factory)

    assert await ApprovalRegistry.list_pending_for_chat(chat_id, action_types) == []


async def test_a_limit_keeps_the_oldest(session_factory: async_sessionmaker[AsyncSession]) -> None:
    await _seed_a_busy_chat(session_factory)

    records = await ApprovalRegistry.list_pending_for_chat("chat-1", {ACTION_TYPE}, limit=1)

    assert [record.id for record in records] == ["early"]


async def test_the_count_leaves_out_the_types_it_is_told_to(session_factory: async_sessionmaker[AsyncSession]) -> None:
    await _seed_a_busy_chat(session_factory)

    assert await ApprovalRegistry.count_pending_for_chat("chat-1") == 4
    assert await ApprovalRegistry.count_pending_for_chat("chat-1", excluding={ACTION_TYPE}) == 2
    assert await ApprovalRegistry.count_pending_for_chat("chat-1", excluding={ACTION_TYPE, "shell_command", "skill_draft"}) == 0


async def test_the_list_and_the_rest_add_up_to_what_the_chat_waits_on(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_a_busy_chat(session_factory)
    asked = {ACTION_TYPE}

    listed = await ApprovalRegistry.list_pending_for_chat("chat-1", asked)
    rest = await ApprovalRegistry.count_pending_for_chat("chat-1", excluding=asked)

    assert len(listed) + rest == await ApprovalRegistry.count_pending_for_chat("chat-1")
