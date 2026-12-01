"""Saving a chat title must not lose its write to a writer that commits between its read and its update.

The web client's background auto-save and the IM title generator save the title once and do not retry: a failed save
leaves a log line and the chat keeps its placeholder title. The save reads the chat, updates its title and rebuilds the
conversation-recall rows. Under the deferred-read transaction policy another writer committing in between aborts the
update with SQLITE_BUSY_SNAPSHOT, which ``busy_timeout`` does not cover. The test runs the real transaction policy on a
file database.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.database.models import Chat
from app.services.chat.chat_service import ChatService
from tests.support.policy_sqlite import PolicyDb, policy_database, run_while_another_writer_commits

CHAT_ID = "chat-title-contended"


@pytest_asyncio.fixture
async def policy_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[PolicyDb]:
    async with policy_database(tmp_path / "chat.db", monkeypatch) as db:
        # ``UnitOfWork`` keeps its own reference to the session factory, so patching the connection module is not enough.
        monkeypatch.setattr("app.database.repositories.uow.get_session_factory", lambda: db.factory)
        yield db


@pytest.mark.asyncio
async def test_the_title_keeps_its_write_when_another_writer_commits_first(policy_db: PolicyDb) -> None:
    async with policy_db.factory() as session:
        session.add(Chat(id=CHAT_ID, title="New chat", source="web"))
        await session.commit()

    await run_while_another_writer_commits(policy_db, lambda: ChatService.update_chat_title(CHAT_ID, "Thyroid report"))

    async with policy_db.factory() as session:
        stored = (await session.execute(select(Chat.title).where(Chat.id == CHAT_ID))).scalar_one()
    assert stored == "Thyroid report"
