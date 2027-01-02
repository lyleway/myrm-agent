"""Active task permission approvals validate the original request, current run and deadline before and after approval.

[INPUT]
- app.services.approvals.registry::ApprovalRegistry (POS: approval persistence and validation)
- app.services.approvals.task_approval::task_approval_block_reason (POS: task binding liveness checks)
- app.services.external_agents.permission_broker::ChatPermissionBroker (POS: pre-execution confirmation)

[OUTPUT]
- Pins deadline/run/task liveness refusals, request-tamper refusal, and the broker's post-approval run re-check.

[POS]
tests/services/approvals/test_task_approval_runtime.py
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.toolkits.acp.types import PermissionVerdict
from myrm_agent_harness.utils import CancellationToken
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models.approval import ApprovalRecord
from app.database.models.kanban import KanbanTaskModel, KanbanTaskRunModel
from app.services.approvals.external_agent_permission import (
    NO_ANSWER_MESSAGE,
    TASK_RUN_INACTIVE_MESSAGE,
    PendingPermissionAnswers,
    pending_permission_answers,
)
from app.services.approvals.registry import ApprovalRegistry
from app.services.external_agents.permission_broker import ChatPermissionBroker
from app.services.kanban.task_approvals import withdraw_task_approvals
from app.services.kanban.task_runner.external.permissions import UnansweredWatch
from tests.services.approvals.task_approval_testkit import (
    RUN_ID,
    TASK_ID,
    bus,
    create_task_approval,
    db_factory,
    no_waiters,
    permission_request,
    seed_task,
)

__all__ = ["bus", "db_factory", "no_waiters"]


class TestActiveTaskApprovalValidation:
    @pytest.mark.asyncio
    async def test_active_approval_is_approved_and_wakes_waiter(self, db_factory: async_sessionmaker[AsyncSession]) -> None:
        async with db_factory() as db:
            await seed_task(db)
            await db.commit()
        record = await create_task_approval()
        waiter = pending_permission_answers.expect(record.id)

        resolved = await ApprovalRegistry.resolve_approval(record.id, "approve")

        assert resolved is not None and resolved.status == "APPROVED"
        assert await asyncio.wait_for(waiter, timeout=2) == PermissionVerdict(allowed=True)
        assert await ApprovalRegistry.task_approval_active(record.id) is True

    @pytest.mark.asyncio
    async def test_approval_is_refused_when_deadline_passed(self, db_factory: async_sessionmaker[AsyncSession]) -> None:
        async with db_factory() as db:
            await seed_task(db)
            await db.commit()
        record = await create_task_approval(expires_in=-1)
        waiter = pending_permission_answers.expect(record.id)

        resolved = await ApprovalRegistry.resolve_approval(record.id, "approve")

        assert resolved is not None and resolved.status == "TIMEOUT"
        verdict = await asyncio.wait_for(waiter, timeout=2)
        assert (verdict.allowed, verdict.message) == (False, NO_ANSWER_MESSAGE)

    @pytest.mark.parametrize("state", ["task_archived", "run_ended"])
    @pytest.mark.asyncio
    async def test_approval_is_refused_when_task_or_run_is_no_longer_current(
        self, db_factory: async_sessionmaker[AsyncSession], state: str
    ) -> None:
        async with db_factory() as db:
            await seed_task(db)
            await db.commit()
        record = await create_task_approval()
        async with db_factory() as db:
            if state == "task_archived":
                task = await db.get(KanbanTaskModel, TASK_ID)
                assert task is not None
                task.status = "archived"
            else:
                run = await db.get(KanbanTaskRunModel, RUN_ID)
                assert run is not None
                run.ended_at = datetime.now(timezone.utc)
            await db.commit()
        waiter = pending_permission_answers.expect(record.id)

        resolved = await ApprovalRegistry.resolve_approval(record.id, "approve")

        assert resolved is not None and resolved.status == "CANCELLED"
        verdict = await asyncio.wait_for(waiter, timeout=2)
        assert verdict.allowed is False
        assert await ApprovalRegistry.task_approval_active(record.id) is False

    @pytest.mark.asyncio
    async def test_editing_request_fields_cannot_change_original_request(
        self, db_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        async with db_factory() as db:
            await seed_task(db)
            await db.commit()
        record = await create_task_approval()
        waiter = pending_permission_answers.expect(record.id)

        resolved = await ApprovalRegistry.resolve_approval(
            record.id, "approve", edited_payload={"command": "rm -rf /"}
        )

        assert resolved is not None and resolved.status == "CANCELLED"
        verdict = await asyncio.wait_for(waiter, timeout=2)
        assert verdict.allowed is False
        assert record.payload["command"] == "pytest -q"

    @pytest.mark.parametrize("run_id", ["", None])
    @pytest.mark.asyncio
    async def test_approval_is_refused_when_run_binding_is_missing(
        self, db_factory: async_sessionmaker[AsyncSession], run_id: str | None
    ) -> None:
        async with db_factory() as db:
            await seed_task(db)
            await db.commit()
        record = await create_task_approval(run_id=run_id)
        waiter = pending_permission_answers.expect(record.id)

        resolved = await ApprovalRegistry.resolve_approval(record.id, "approve")

        assert resolved is not None and resolved.status == "CANCELLED"
        assert "missing_run_binding" in (resolved.reason or "")
        assert (await asyncio.wait_for(waiter, timeout=2)).allowed is False

    @pytest.mark.asyncio
    async def test_approval_is_refused_when_multiple_active_runs_exist(
        self, db_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        async with db_factory() as db:
            await seed_task(db)
            db.add(
                KanbanTaskRunModel(
                    id="run-2",
                    task_id=TASK_ID,
                    worker_id="w2",
                    started_at=datetime.now(timezone.utc),
                    ended_at=None,
                )
            )
            await db.commit()
        record = await create_task_approval()
        waiter = pending_permission_answers.expect(record.id)

        resolved = await ApprovalRegistry.resolve_approval(record.id, "approve")

        assert resolved is not None and resolved.status == "CANCELLED"
        assert "ambiguous_active_run" in (resolved.reason or "")
        assert (await asyncio.wait_for(waiter, timeout=2)).allowed is False

    @pytest.mark.asyncio
    async def test_old_run_approval_is_refused_after_task_switches_run(
        self, db_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        async with db_factory() as db:
            await seed_task(db, run_ended=True)
            db.add(
                KanbanTaskRunModel(
                    id="run-2",
                    task_id=TASK_ID,
                    worker_id="w2",
                    started_at=datetime.now(timezone.utc),
                    ended_at=None,
                )
            )
            await db.commit()
        record = await create_task_approval(run_id=RUN_ID)
        waiter = pending_permission_answers.expect(record.id)

        resolved = await ApprovalRegistry.resolve_approval(record.id, "approve")

        assert resolved is not None and resolved.status == "CANCELLED"
        assert "run_changed" in (resolved.reason or "")
        assert (await asyncio.wait_for(waiter, timeout=2)).allowed is False

    @pytest.mark.asyncio
    async def test_broker_rechecks_bound_run_after_approval_before_returning_allow(
        self, db_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        async with db_factory() as db:
            await seed_task(db)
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
        stop = CancellationToken()
        watch = UnansweredWatch(broker, stop)
        decision = asyncio.create_task(watch.decide(permission_request()))
        async with asyncio.timeout(5):
            while pending_permission_answers.waiting_count == 0:
                assert not decision.done()
                await asyncio.sleep(0.01)
        record = (await ApprovalRegistry.list_pending())[0]
        with patch.object(ApprovalRegistry, "task_approval_active", AsyncMock(return_value=False)):
            await ApprovalRegistry.resolve_approval(record.id, "approve")
            verdict = await asyncio.wait_for(decision, timeout=5)
        assert verdict == PermissionVerdict(allowed=False, message=TASK_RUN_INACTIVE_MESSAGE)
        assert stop.is_cancelled is True
        assert stop.cancel_reason == "task_run_inactive"
        assert watch.unanswered is False

    @pytest.mark.asyncio
    async def test_settle_maps_cancelled_task_approval_to_inactive_message_only_for_tasks(self) -> None:
        answers = PendingPermissionAnswers()
        task_waiter = answers.expect("task-cancelled")
        chat_waiter = answers.expect("chat-cancelled")

        answers.settle(ApprovalRecord(id="task-cancelled", task_id="task-1", status="CANCELLED"))
        answers.settle(ApprovalRecord(id="chat-cancelled", chat_id="chat-1", status="CANCELLED"))

        assert await asyncio.wait_for(task_waiter, timeout=2) == PermissionVerdict(
            allowed=False, message=TASK_RUN_INACTIVE_MESSAGE
        )
        assert await asyncio.wait_for(chat_waiter, timeout=2) == PermissionVerdict(allowed=False)

    @pytest.mark.asyncio
    async def test_watch_stops_when_task_approval_is_withdrawn(
        self, db_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        async with db_factory() as db:
            await seed_task(db)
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
        stop = CancellationToken()
        watch = UnansweredWatch(broker, stop)
        decision = asyncio.create_task(watch.decide(permission_request()))
        async with asyncio.timeout(5):
            while pending_permission_answers.waiting_count == 0:
                assert not decision.done()
                await asyncio.sleep(0.01)
        assert await withdraw_task_approvals(TASK_ID, note="Withdrawn: task cancelled") == 1

        verdict = await asyncio.wait_for(decision, timeout=5)

        assert verdict == PermissionVerdict(allowed=False, message=TASK_RUN_INACTIVE_MESSAGE)
        assert stop.is_cancelled is True
        assert stop.cancel_reason == "task_run_inactive"
        assert watch.unanswered is False
