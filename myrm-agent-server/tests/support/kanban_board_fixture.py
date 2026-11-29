"""[INPUT]
- app.core.kanban.adapters.sqlalchemy_store::SqlAlchemyKanbanStore (POS: kanban storage; imported when the fixture runs)

[OUTPUT]
- board_id: explicit-request fixture, a stored kanban board a test can put tasks on, deleted after the test

[POS]
Registered in the top-level conftest like the other support fixtures, so the application is imported only by the
tests that ask for the board.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest_asyncio


@pytest_asyncio.fixture
async def board_id() -> AsyncIterator[str]:
    from myrm_agent_harness.toolkits.kanban.types import KanbanBoard

    from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore

    store = SqlAlchemyKanbanStore()
    board = await store.save_board(KanbanBoard(board_id=f"board-{uuid.uuid4().hex[:12]}", name="Test board"))
    yield board.board_id
    await store.delete_board(board.board_id)
