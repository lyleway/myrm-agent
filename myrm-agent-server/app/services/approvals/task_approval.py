"""Task-bound approval binding and liveness checks for kanban permission requests.

[INPUT]
- app.database.models.approval::ApprovalRecord (POS: approval persistence model)
- app.database.models.kanban::KanbanTaskModel, KanbanTaskRunModel (POS: kanban task and run rows)
- app.services.approvals.external_agent_permission::ACTION_TYPE, TASK_APPROVAL_BINDING_KEY (POS: task permission type and payload binding key)

[OUTPUT]
- request_digest, bind_task_approval, task_binding_error, task_approval_block_reason
- Constants for the immutable request/run binding carried in a task permission approval's payload

[POS]
A task's external-agent permission approval is valid only while its original request binding is intact, the task is
still RUNNING and the bound run is still its active (unfinished) run, and the approval has not expired. The binding is
written once at creation and is not editable through the decision payload.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from myrm_agent_harness.api import as_utc
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.approval import ApprovalRecord
from app.database.models.kanban import KanbanTaskModel, KanbanTaskRunModel
from app.services.approvals.external_agent_permission import ACTION_TYPE, TASK_APPROVAL_BINDING_KEY

_DIGEST_EXCLUDED = frozenset({TASK_APPROVAL_BINDING_KEY, "decision_note", "rule_granted", "rule_offer"})


def request_digest(payload: dict[str, object]) -> str:
    """Stable digest of the request-bearing payload fields, excluding mutable decision metadata."""
    canonical = {key: value for key, value in payload.items() if key not in _DIGEST_EXCLUDED}
    encoded = json.dumps(canonical, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def bind_task_approval(payload: dict[str, object], *, task_id: str, run_id: str | None) -> dict[str, object]:
    """Return *payload* with the immutable task/run/original-request binding added."""
    binding: dict[str, object] = {
        "task_id": task_id,
        "run_id": run_id or "",
        "request_digest": request_digest(payload),
    }
    return {**payload, TASK_APPROVAL_BINDING_KEY: binding}


def task_binding_error(payload: object, task_id: str) -> str | None:
    """Why *payload* no longer matches the original task request binding; ``None`` when intact."""
    if not isinstance(payload, dict):
        return "missing_binding"
    binding = payload.get(TASK_APPROVAL_BINDING_KEY)
    if not isinstance(binding, dict):
        return "missing_binding"
    if binding.get("task_id") != task_id:
        return "task_mismatch"
    run_id = binding.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        return "missing_run_binding"
    digest = binding.get("request_digest")
    if not isinstance(digest, str) or digest != request_digest(payload):
        return "request_mismatch"
    return None


async def task_approval_block_reason(
    db: AsyncSession,
    record: ApprovalRecord,
    *,
    payload: object = None,
    now: datetime | None = None,
) -> str | None:
    """Why a task permission approval cannot be exercised right now, or ``None`` when active and still valid."""
    if record.action_type != ACTION_TYPE or not record.task_id:
        return "not_task_approval"
    current_time = now or datetime.now(timezone.utc)
    if record.expires_at is not None and as_utc(record.expires_at) <= current_time:
        return "expired"
    candidate = record.payload if payload is None else payload
    binding_error = task_binding_error(candidate, record.task_id)
    if binding_error is not None:
        return binding_error

    task = await db.get(KanbanTaskModel, record.task_id)
    if task is None or task.status != "running":
        return "task_inactive"
    active_runs = (
        (
            await db.execute(
                select(KanbanTaskRunModel)
                .where(
                    KanbanTaskRunModel.task_id == record.task_id,
                    KanbanTaskRunModel.ended_at.is_(None),
                )
                .order_by(KanbanTaskRunModel.started_at.desc())
                .limit(2)
            )
        )
        .scalars()
        .all()
    )
    if not active_runs:
        return "run_inactive"
    if len(active_runs) > 1:
        return "ambiguous_active_run"
    if not isinstance(candidate, dict):
        return "missing_binding"
    binding = candidate.get(TASK_APPROVAL_BINDING_KEY)
    if not isinstance(binding, dict):
        return "missing_binding"
    bound_run_id = binding.get("run_id")
    if not isinstance(bound_run_id, str) or not bound_run_id.strip():
        return "missing_run_binding"
    if active_runs[0].id != bound_run_id:
        return "run_changed"
    return None
