"""Fixtures shared by the tests of this directory: history changes (rewind, undo, retry and the plan sync after them)
and the user a fork belongs to."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
import pytest_asyncio

from tests.support.policy_sqlite import PolicyDb, policy_database


@pytest.fixture
def rewind_collaborators() -> Iterator[None]:
    """Checkpoints, goals and snapshots are not under test in a rewind; the history and the rows it keeps are."""
    with (
        patch("app.services.chat.chat_turn._ChatTurnMixin._invalidate_checkpoint_after_mutation", new_callable=AsyncMock),
        patch("app.services.chat.chat_turn.snapshot_pre_rewind", new_callable=AsyncMock, return_value=None),
        patch("app.services.chat.chat_turn.cleanup_orphan_snapshots", new_callable=AsyncMock),
        patch(
            "app.services.chat.session_continuity_service.pause_active_goal_for_rewind",
            new_callable=AsyncMock,
            return_value=False,
        ),
    ):
        yield


@pytest_asyncio.fixture
async def policy_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[PolicyDb]:
    """A file database running the production transaction policy, which ``ChatService`` reads and writes."""
    async with policy_database(tmp_path / "chat.db", monkeypatch) as db:
        # ``UnitOfWork`` keeps its own reference to the session factory, so patching the connection module is not enough.
        monkeypatch.setattr("app.database.repositories.uow.get_session_factory", lambda: db.factory)
        yield db


@pytest.fixture
def test_user() -> SimpleNamespace:
    """Provide a test user ID (single-user architecture, no User model)."""
    return SimpleNamespace(id=str(uuid4()))
