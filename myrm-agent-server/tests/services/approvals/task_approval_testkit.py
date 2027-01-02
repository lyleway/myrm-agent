"""Shared fixtures and builders for task-bound approval tests.

[INPUT]
- app.database.models.*::Base (POS: ORM schema)
- app.services.approvals.registry::ApprovalRegistry (POS: approval persistence)
- app.services.approvals.task_approval::bind_task_approval (POS: task binding)

[OUTPUT]
- Fixtures db_factory, bus, no_waiters and helpers seed_task, bound_payload, create_task_approval, permission_request

[POS]
tests/services/approvals/task_approval_testkit.py — keeps the task approval test modules focused and within size limits.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.acp.types import PermissionRequest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database.models import Base
from app.database.models.approval import ApprovalRecord
from app.database.models.kanban import KanbanBoardModel, KanbanTaskModel, KanbanTaskRunModel
from app.services.approvals.external_agent_permission import ACTION_TYPE, pending_permission_answers
from app.services.approvals.registry import ApprovalRegistry
from app.services.approvals.task_approval import bind_task_approval

TASK_BOARD = "board-1"
TASK_ID = "task-1"
RUN_ID = "run-1"


@pytest_asyncio.fixture
async def db_factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'approvals.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture(autouse=True)
def bus(db_factory: async_sessionmaker[AsyncSession]) -> Iterator[MagicMock]:
    @asynccontextmanager
    async def get_session() -> AsyncIterator[AsyncSession]:
        async with db_factory() as session:
            yield session

    bus = MagicMock()
    with (
        patch("app.services.approvals.registry.get_session", get_session),
        patch("app.services.approvals.chat_peer_card.get_session", get_session),
        patch("app.services.approvals.registry.get_event_bus", return_value=bus),
        patch.object(ApprovalRegistry, "_sync_copilot_pending", AsyncMock()),
    ):
        yield bus


@pytest.fixture(autouse=True)
def no_waiters() -> Iterator[None]:
    yield
    assert pending_permission_answers.waiting_count == 0, "a test left a permission request waiting"


async def seed_task(
    db: AsyncSession,
    *,
    task_id: str = TASK_ID,
    status: str = "running",
    with_run: bool = True,
    run_id: str = RUN_ID,
    run_ended: bool = False,
) -> None:
    if await db.get(KanbanBoardModel, TASK_BOARD) is None:
        db.add(KanbanBoardModel(id=TASK_BOARD, name="Board"))
    db.add(KanbanTaskModel(id=task_id, board_id=TASK_BOARD, title="Fix login", status=status))
    await db.flush()
    if with_run:
        db.add(
            KanbanTaskRunModel(
                id=run_id,
                task_id=task_id,
                worker_id="w1",
                started_at=datetime.now(timezone.utc),
                ended_at=datetime.now(timezone.utc) if run_ended else None,
            )
        )


def bound_payload(task_id: str = TASK_ID, run_id: str | None = RUN_ID) -> dict[str, object]:
    return bind_task_approval(
        {
            "action_type": ACTION_TYPE,
            "agent": "claude",
            "kind": "execute",
            "command": "pytest -q",
            "subject": "Fix login",
        },
        task_id=task_id,
        run_id=run_id,
    )


async def create_task_approval(
    *,
    task_id: str = TASK_ID,
    run_id: str | None = RUN_ID,
    expires_in: float | None = 600.0,
) -> ApprovalRecord:
    expires_at = None if expires_in is None else datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    return await ApprovalRegistry.create_approval(
        agent_id="default",
        action_type=ACTION_TYPE,
        payload=bound_payload(task_id, run_id),
        reason="claude: pytest -q",
        chat_id=None,
        task_id=task_id,
        expires_at=expires_at,
    )


def permission_request() -> PermissionRequest:
    return PermissionRequest(
        agent="claude",
        session_id="session-1",
        tool_name="Bash",
        kind="execute",
        title="Run tests",
        input={"command": "pytest -q"},
        paths=("/work/repo",),
        tool_call_id="call-1",
    )
