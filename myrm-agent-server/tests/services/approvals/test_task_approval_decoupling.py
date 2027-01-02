"""Kanban task approvals are decoupled from chats: task_id owner migration, source-chat freedom, termination wake and readonly phone hint.

[INPUT]
- app.database.models.approval::ApprovalRecord, app.database.models.kanban::KanbanBoardModel/KanbanTaskModel/KanbanTaskRunModel (POS: task approval storage)
- app.services.approvals.registry::ApprovalRegistry (POS: approval lifecycle under test)
- app.services.external_agents.permission_broker::ChatPermissionBroker (POS: task permission request creator)
- app.remote_access.mobile_hub_payload::count_pending_task_approvals (POS: paired-phone readonly hint)

[OUTPUT]
- Pins the kt.id idempotent 7-class migration, task approval chat_id=NULL/task_id identity without chat busy blocking, termination withdrawal waking waiters, and the readonly mobile boundary.

[POS]
tests/services/approvals/test_task_approval_decoupling.py
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from myrm_agent_harness.toolkits.acp.types import PermissionVerdict
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.remote_access.router import mobile_sessions
from app.database import migrations
from app.database.migrations import (
    INDEX_STATEMENTS,
    MIGRATE_TASK_APPROVAL_OWNER_SQL,
    MIGRATION_STATEMENTS,
)
from app.database.models import Base
from app.database.models.approval import ApprovalRecord
from app.database.models.chat import Chat
from app.database.models.kanban import KanbanTaskModel
from app.remote_access.mobile_gate import (
    is_mobile_remote_api_path,
    pair_token_authorizes_path,
    resolve_pair_identity,
)
from app.remote_access.mobile_hub_payload import count_pending_task_approvals
from app.remote_access.pairing import (
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    create_pairing_token,
)
from app.remote_access.trust_zone import TrustZone
from app.services.agent.stream_session.orchestrator import _count_pending_approvals
from app.services.approvals.external_agent_permission import (
    ACTION_TYPE,
    TASK_APPROVAL_BINDING_KEY,
    pending_permission_answers,
)
from app.services.approvals.registry import ApprovalRegistry
from app.services.event.app_event_bus import AppEventType
from app.services.external_agents.permission_broker import ChatPermissionBroker
from app.services.kanban.task_approvals import withdraw_task_approvals
from tests.services.approvals.task_approval_testkit import (
    RUN_ID,
    TASK_BOARD,
    TASK_ID,
    bus,
    create_task_approval,
    db_factory,
    no_waiters,
    permission_request,
    seed_task,
)

__all__ = ["bus", "db_factory", "no_waiters"]


def _legacy_record(
    record_id: str,
    chat_id: str | None,
    *,
    action_type: str = ACTION_TYPE,
    task_id: str | None = None,
) -> ApprovalRecord:
    return ApprovalRecord(
        id=record_id,
        agent_id="default",
        chat_id=chat_id,
        task_id=task_id,
        action_type=action_type,
        status="PENDING",
        payload={},
    )


class TestTaskOwnerMigration:
    @pytest.mark.asyncio
    async def test_only_task_only_legacy_rows_move_once_and_rerun_changes_nothing(
        self, db_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        async with db_factory() as db:
            from app.database.models.kanban import KanbanBoardModel

            db.add(KanbanBoardModel(id=TASK_BOARD, name="Board"))
            db.add_all(
                [
                    KanbanTaskModel(id="task-only", board_id=TASK_BOARD, title="Only task", status="running"),
                    KanbanTaskModel(id="shared-id", board_id=TASK_BOARD, title="Shared", status="running"),
                    KanbanTaskModel(id="task-bound", board_id=TASK_BOARD, title="Bound", status="running"),
                    KanbanTaskModel(id="task-other", board_id=TASK_BOARD, title="Other", status="running"),
                    Chat(id="chat-only", title="Real chat"),
                    Chat(id="shared-id", title="Colliding chat"),
                ]
            )
            await db.flush()
            db.add_all(
                [
                    _legacy_record("task-only", "task-only"),
                    _legacy_record("chat-only", "chat-only"),
                    _legacy_record("collision", "shared-id"),
                    _legacy_record("orphan", "ghost"),
                    _legacy_record("null-chat", None),
                    _legacy_record("already-bound", "task-bound", task_id="task-bound"),
                    _legacy_record("other-action", "task-other", action_type="shell_command"),
                ]
            )
            await db.commit()

        async with db_factory() as db:
            rows = (await db.execute(select(ApprovalRecord.id, ApprovalRecord.chat_id, ApprovalRecord.task_id))).all()
            snapshot = {row_id: (chat_id, task_id) for row_id, chat_id, task_id in rows}
            assert {
                "task-only",
                "chat-only",
                "collision",
                "orphan",
                "null-chat",
                "already-bound",
                "other-action",
            } == set(snapshot)

            first = await db.execute(text(MIGRATE_TASK_APPROVAL_OWNER_SQL))
            await db.commit()
            assert getattr(first, "rowcount", None) == 1

            rows = (await db.execute(select(ApprovalRecord.id, ApprovalRecord.chat_id, ApprovalRecord.task_id))).all()
            after = {row_id: (chat_id, task_id) for row_id, chat_id, task_id in rows}
            assert after == {**snapshot, "task-only": (None, "task-only")}
            assert {row_id for row_id, (_, task_id) in after.items() if task_id is not None} == {
                "task-only",
                "already-bound",
            }

            replay = await db.execute(text(MIGRATE_TASK_APPROVAL_OWNER_SQL))
            await db.commit()
            assert getattr(replay, "rowcount", None) == 0
            rows = (await db.execute(select(ApprovalRecord.id, ApprovalRecord.chat_id, ApprovalRecord.task_id))).all()
            assert {row_id: (chat_id, task_id) for row_id, chat_id, task_id in rows} == after

    def test_migration_and_index_are_registered_after_the_column_statement(self) -> None:
        alter = "ALTER TABLE approvals ADD COLUMN task_id VARCHAR(255)"
        index = "CREATE INDEX IF NOT EXISTS ix_approvals_task_id ON approvals(task_id)"
        assert MIGRATION_STATEMENTS.count(alter) == 1
        assert MIGRATION_STATEMENTS.count(MIGRATE_TASK_APPROVAL_OWNER_SQL) == 1
        assert INDEX_STATEMENTS.count(index) == 1
        assert MIGRATION_STATEMENTS.index(alter) < MIGRATION_STATEMENTS.index(MIGRATE_TASK_APPROVAL_OWNER_SQL)

    @pytest.mark.asyncio
    async def test_ledger_upgrade_adds_nullable_task_id_index_and_migrates_legacy_row(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.database.models.kanban import KanbanBoardModel

        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as db:
                db.add(KanbanBoardModel(id="b1", name="Board"))
                db.add(KanbanTaskModel(id="t1", board_id="b1", title="Legacy", status="running"))
                await db.commit()
            async with engine.begin() as conn:
                await conn.execute(text("DROP INDEX IF EXISTS ix_approvals_task_id"))
                await conn.execute(text("ALTER TABLE approvals DROP COLUMN task_id"))
                await conn.execute(
                    text(
                        "INSERT INTO approvals (id, agent_id, chat_id, action_type, status, severity, payload, created_at, updated_at) "
                        "VALUES ('legacy-1', 'default', 't1', 'external_agent_permission', 'PENDING', 'warning', '{}', "
                        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    )
                )
            full = list(migrations.MIGRATION_STATEMENTS)
            alter_at = next(i for i, stmt in enumerate(full) if stmt == "ALTER TABLE approvals ADD COLUMN task_id VARCHAR(255)")
            monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", full[:alter_at])
            await migrations.run_migrations(engine)
            monkeypatch.setattr(migrations, "MIGRATION_STATEMENTS", full)
            await migrations.run_migrations(engine)

            async with engine.connect() as conn:
                columns = {row[1]: (row[2], row[3]) for row in await conn.execute(text("PRAGMA table_info(approvals)"))}
                assert columns["task_id"] == ("VARCHAR(255)", 0)
                row = (await conn.execute(text("SELECT chat_id, task_id FROM approvals WHERE id='legacy-1'"))).one()
                assert (row[0], row[1]) == (None, "t1")

            full_indexes = list(migrations.INDEX_STATEMENTS)
            index_at = full_indexes.index("CREATE INDEX IF NOT EXISTS ix_approvals_task_id ON approvals(task_id)")
            monkeypatch.setattr(migrations, "INDEX_STATEMENTS", full_indexes[:index_at])
            await migrations.create_indexes(engine)
            monkeypatch.setattr(migrations, "INDEX_STATEMENTS", full_indexes)
            await migrations.create_indexes(engine)
            async with engine.connect() as conn:
                indexes = {row[1] for row in await conn.execute(text("PRAGMA index_list(approvals)"))}
            assert "ix_approvals_task_id" in indexes
        finally:
            await engine.dispose()


class TestTaskApprovalIdentity:
    @pytest.mark.asyncio
    async def test_task_permission_approval_writes_chat_id_none_task_id_and_never_blocks_source_chat(
        self, db_factory: async_sessionmaker[AsyncSession], bus: MagicMock
    ) -> None:
        async with db_factory() as db:
            await seed_task(db)
            db.add(Chat(id="source-chat-1", title="Source chat"))
            await db.commit()

        broker = ChatPermissionBroker(
            agent_id="default",
            chat_id=None,
            task_id=TASK_ID,
            task_run_id=RUN_ID,
            workspace="/work/repo",
            subject="Fix login",
            ttl_seconds=30,
        )
        decision = asyncio.create_task(broker.decide(permission_request()))
        async with asyncio.timeout(5):
            while pending_permission_answers.waiting_count == 0:
                assert not decision.done()
                await asyncio.sleep(0.01)
        record = (await ApprovalRegistry.list_pending())[0]

        assert (record.chat_id, record.task_id, record.action_type) == (None, TASK_ID, ACTION_TYPE)
        binding = record.payload.get(TASK_APPROVAL_BINDING_KEY)
        assert isinstance(binding, dict)
        assert binding["task_id"] == TASK_ID
        assert await ApprovalRegistry.count_pending_for_chat("source-chat-1") == 0
        assert await _count_pending_approvals("source-chat-1") == 0
        assert await ApprovalRegistry.count_pending_task_approvals() == 1
        created_event = next(
            event.data
            for (event,), _ in bus.publish.call_args_list
            if event.event_type == AppEventType.APPROVAL_REQUIRED
        )
        assert (created_event["chat_id"], created_event["task_id"]) == (None, TASK_ID)

        await ApprovalRegistry.resolve_approval(record.id, "approve")
        assert await asyncio.wait_for(decision, timeout=5) == PermissionVerdict(allowed=True)


class TestTerminationWithdrawal:
    @pytest.mark.asyncio
    async def test_withdraw_by_task_id_wakes_waiting_permission_answer_immediately(
        self, db_factory: async_sessionmaker[AsyncSession], bus: MagicMock
    ) -> None:
        async with db_factory() as db:
            await seed_task(db)
            await db.commit()
        record = await create_task_approval()
        waiter = pending_permission_answers.expect(record.id)

        assert await withdraw_task_approvals(TASK_ID, note="Withdrawn: task was cancelled") == 1
        verdict = await asyncio.wait_for(waiter, timeout=2)
        assert verdict.allowed is False
        stored = await ApprovalRegistry.get_approval(record.id)
        assert stored is not None and stored.status == "CANCELLED"
        assert "Withdrawn: task was cancelled" in (stored.reason or "")
        resolved_event = next(
            event.data
            for (event,), _ in bus.publish.call_args_list
            if event.event_type == AppEventType.APPROVAL_RESOLVED
        )
        assert (resolved_event["action"], resolved_event["decision"]) == ("withdrawn", "CANCELLED")
        assert await withdraw_task_approvals(TASK_ID, note="again") == 0
        assert await ApprovalRegistry.withdraw_pending_for_task("   ", note="empty") == 0

    @pytest.mark.asyncio
    async def test_cancel_and_replan_withdraw_task_approvals(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from myrm_agent_harness.toolkits.kanban.protocols import (
            PlanRevisionOutcome,
            PlanRevisionSpec,
            TaskRevisionItem,
        )
        from myrm_agent_harness.toolkits.kanban.types import KanbanTask, TaskStatus

        from app.services.kanban import move_orchestrator, replan_ops

        withdraw = AsyncMock(return_value=1)
        monkeypatch.setattr(move_orchestrator, "withdraw_task_approvals", withdraw)
        task = KanbanTask(task_id="t1", board_id="b1", title="Run", status=TaskStatus.RUNNING)
        store = MagicMock()
        store.get_task = AsyncMock(return_value=task)
        dispatcher = MagicMock()
        dispatcher.cancel_execution = AsyncMock(return_value=True)
        assert await move_orchestrator.cancel_task_execution(store, {"b1": dispatcher}, "t1") is True
        withdraw.assert_awaited_once_with("t1", note="Withdrawn: task execution was cancelled")

        withdraw.reset_mock()
        monkeypatch.setattr(replan_ops, "withdraw_task_approvals", withdraw)
        store.list_children = AsyncMock(return_value=[])
        store.revise_plan = AsyncMock(
            return_value=PlanRevisionOutcome(ok=True, board_id="b1", removed_task_ids=("t1",))
        )
        spec = PlanRevisionSpec(board_id="b1", task_changes=(TaskRevisionItem(action="remove", task_id="t1"),))
        outcome = await replan_ops.revise_plan(store, {}, spec, wake_dispatcher=lambda _board_id: None)
        assert outcome.ok is True
        withdraw.assert_awaited_once_with("t1", note="Withdrawn: task was removed or changed by plan revision")


class TestMobileReadonlyBoundary:
    @pytest.mark.asyncio
    async def test_hub_payload_reports_pending_task_approvals_without_chat_approvals(
        self, db_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async with db_factory() as db:
            await seed_task(db)
            await db.commit()
        await create_task_approval()
        assert await count_pending_task_approvals() == 1

        gateway = MagicMock()
        gateway.get_active_sessions.return_value = []
        gateway.config.max_per_user = 2
        gateway.get_available_slots.return_value = 2
        monkeypatch.setattr("app.api.remote_access.router.get_agent_gateway", lambda: gateway)
        monkeypatch.setattr(
            "app.remote_access.mobile_hub_payload.resolve_agent_display_names", AsyncMock(return_value={})
        )
        monkeypatch.setattr(
            "app.remote_access.mobile_hub_payload.build_recent_sessions", AsyncMock(return_value=[])
        )
        request = MagicMock()
        request.state.trust_zone = TrustZone.LOCAL_TRUSTED.value
        request.state.session_username = None
        request.state.e2ee_pair_token = None
        request.url.path = "/api/v1/remote-access/mobile/sessions"

        response = await mobile_sessions(request)
        body = json.loads(bytes(response.body))

        assert body["data"]["pendingTaskApprovals"] == 1

    def test_paired_phone_tokens_cannot_write_task_approvals(self) -> None:
        control = create_pairing_token(chat_id="chat-1", purpose=MOBILE_HUB_CONTROL_PURPOSE)
        hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
        for token in (control, hub):
            assert not is_mobile_remote_api_path("/api/v1/approvals/ap-1/resolve")
            assert not pair_token_authorizes_path(token, "/api/v1/approvals/ap-1/resolve", "POST")
            assert not pair_token_authorizes_path(token, "/api/v1/kanban/tasks/task-1", "POST")
            assert resolve_pair_identity("/api/v1/approvals/ap-1/resolve", token, "POST") is None
