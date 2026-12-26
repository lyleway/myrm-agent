"""SQLAlchemy implementation of the CronStore protocol.

CRUD operations for jobs, run records, and monitor state.
ORM mapping is delegated to ``sqlalchemy_mapping``.

[INPUT]
- app.core.cron.adapters.sqlalchemy_mapping (POS: row <-> domain conversions and the monitor_config normalisation)
- app.core.cron.adapters.sqlalchemy_inflight::SqlAlchemyInflightMixin (POS: in-flight run markers)
- app.database.connection::get_session (POS: async database session)
- app.database.factory::acquire_write_lock (POS: write lock for read-modify-write sections)
- app.database.models::CronJobModel, CronRunModel, MonitorStateModel (POS: ORM tables)

[OUTPUT]
- SqlAlchemyCronStore: the CronStore protocol over the cron tables
- MonitorConfigCleanupStats: result of the startup monitor_config cleanup

[POS]
The SQL implementation of the cron store. The in-flight markers are inherited from SqlAlchemyInflightMixin.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from myrm_agent_harness.infra.incremental.types import MonitorState
from myrm_agent_harness.toolkits.cron import matching_run_statuses
from myrm_agent_harness.toolkits.cron.types import (
    SYSTEM_JOB_NAME_PREFIX,
    CronJob,
    CronRunRecord,
    JobStatus,
)
from sqlalchemy import delete, select, update
from sqlalchemy.sql import func as sqlfunc

from app.core.cron.adapters.sqlalchemy_inflight import SqlAlchemyInflightMixin
from app.core.cron.adapters.sqlalchemy_mapping import (
    apply_job_to_model,
    job_to_domain,
    job_to_model,
    normalize_monitor_config_payload,
    row_to_monitor_state,
    run_to_domain,
)
from app.database.connection import get_session
from app.database.factory import acquire_write_lock
from app.database.models import CronJobModel, CronRunModel, MonitorStateModel

logger = logging.getLogger(__name__)

# `_` is a one-character LIKE wildcard, so a bare `NOT LIKE '__%'` would hide every name of two or more characters;
# only an escaped prefix match tells `__heartbeat__` from `ab`.
_NOT_SYSTEM_NAME = ~CronJobModel.name.startswith(SYSTEM_JOB_NAME_PREFIX, autoescape=True)


@dataclass(frozen=True, slots=True)
class MonitorConfigCleanupStats:
    """Structured result for startup monitor_config cleanup."""

    normalized_count: int
    scanned_count: int
    processed_batches: int
    reached_batch_limit: bool
    continuation_required: bool


def _exec_rowcount(result: object) -> int:
    rc = getattr(result, "rowcount", None)
    return rc if isinstance(rc, int) else 0


def _normalize_job_monitor_config_in_place(row: CronJobModel) -> bool:
    job_id = getattr(row, "id", "<unknown>")
    raw_payload = getattr(row, "monitor_config", None)
    if raw_payload is None:
        return False
    if not isinstance(raw_payload, dict):
        logger.warning("Job %s has non-dict monitor_config payload, clearing it", job_id)
        row.monitor_config = None
        return True

    normalized, changed = normalize_monitor_config_payload(raw_payload)
    if not changed:
        return False
    logger.info("Job %s monitor_config normalized and rewritten to canonical shape", job_id)
    row.monitor_config = normalized
    return True


class SqlAlchemyCronStore(SqlAlchemyInflightMixin):
    """CronStore backed by SQLAlchemy + app.database models; the in-flight markers live in the mixin."""

    # ------------------------------------------------------------------
    # Job CRUD
    # ------------------------------------------------------------------

    async def list_jobs(
        self,
        *,
        name_filter: str | None = None,
        chat_id: str | None = None,
        project_id: str | None = None,
        due_before: datetime | None = None,
        include_system: bool = True,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[CronJob]:
        stmt = select(CronJobModel)

        if chat_id is not None:
            stmt = stmt.where(CronJobModel.chat_id == chat_id)

        if project_id is not None:
            stmt = stmt.where(CronJobModel.project_id == project_id)

        if name_filter:
            stmt = stmt.where(CronJobModel.name.icontains(name_filter, autoescape=True))

        if not include_system:
            stmt = stmt.where(_NOT_SYSTEM_NAME)

        if due_before is not None:
            stmt = stmt.where(
                CronJobModel.status == JobStatus.ACTIVE,
                CronJobModel.next_run_at.isnot(None),
                CronJobModel.next_run_at <= due_before,
            )
        else:
            stmt = stmt.order_by(CronJobModel.created_at.desc())

        if offset:
            stmt = stmt.offset(offset)
        if limit is not None:
            stmt = stmt.limit(limit)

        async with get_session() as session:
            rows = (await session.execute(stmt)).scalars().all()
            return [job_to_domain(r) for r in rows]

    async def count_jobs(
        self,
        *,
        name_filter: str | None = None,
        chat_id: str | None = None,
        project_id: str | None = None,
        include_system: bool = True,
    ) -> int:
        stmt = select(sqlfunc.count()).select_from(CronJobModel)
        if chat_id is not None:
            stmt = stmt.where(CronJobModel.chat_id == chat_id)
        if project_id is not None:
            stmt = stmt.where(CronJobModel.project_id == project_id)
        if name_filter:
            stmt = stmt.where(CronJobModel.name.icontains(name_filter, autoescape=True))
        if not include_system:
            stmt = stmt.where(_NOT_SYSTEM_NAME)
        async with get_session() as session:
            return (await session.execute(stmt)).scalar_one()

    async def get_job(self, job_id: str) -> CronJob | None:
        async with get_session() as session:
            row = (await session.execute(select(CronJobModel).where(CronJobModel.id == job_id))).scalar_one_or_none()
            if row and _normalize_job_monitor_config_in_place(row):
                await session.commit()
            return job_to_domain(row) if row else None

    async def normalize_monitor_configs_batch(
        self,
        *,
        batch_size: int = 500,
        max_batches: int | None = None,
    ) -> MonitorConfigCleanupStats:
        """Normalize persisted monitor_config payloads in bounded batches.

        Args:
            batch_size: Rows loaded per batch.
            max_batches: Optional startup throttle. When set, stops after this many batches.
        """
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        if max_batches is not None and max_batches <= 0:
            raise ValueError("max_batches must be positive when provided")

        normalized_total = 0
        scanned_total = 0
        cursor_job_id: str | None = None
        processed_batches = 0
        reached_batch_limit = False

        while True:
            if max_batches is not None and processed_batches >= max_batches:
                reached_batch_limit = True
                break
            async with get_session() as session:
                stmt = select(CronJobModel).where(CronJobModel.monitor_config.isnot(None))
                if cursor_job_id is not None:
                    stmt = stmt.where(CronJobModel.id > cursor_job_id)
                stmt = stmt.order_by(CronJobModel.id.asc()).limit(batch_size)

                rows = (await session.execute(stmt)).scalars().all()
                if not rows:
                    break
                scanned_total += len(rows)

                normalized_in_batch = 0
                for row in rows:
                    if _normalize_job_monitor_config_in_place(row):
                        normalized_in_batch += 1

                if normalized_in_batch > 0:
                    await session.commit()
                    normalized_total += normalized_in_batch

                cursor_job_id = rows[-1].id
                processed_batches += 1

        continuation_required = False
        if reached_batch_limit and cursor_job_id is not None:
            async with get_session() as session:
                has_more_stmt = (
                    select(CronJobModel.id)
                    .where(
                        CronJobModel.monitor_config.isnot(None),
                        CronJobModel.id > cursor_job_id,
                    )
                    .order_by(CronJobModel.id.asc())
                    .limit(1)
                )
                continuation_required = (await session.execute(has_more_stmt)).scalar_one_or_none() is not None

        if normalized_total > 0:
            logger.info(
                "Normalized %d legacy cron monitor_config payloads (scanned=%d, batches=%d)",
                normalized_total,
                scanned_total,
                processed_batches,
            )
        if reached_batch_limit:
            logger.info(
                "Monitor_config cleanup paused after %d batches to protect startup latency (continuation_required=%s)",
                processed_batches,
                continuation_required,
            )

        return MonitorConfigCleanupStats(
            normalized_count=normalized_total,
            scanned_count=scanned_total,
            processed_batches=processed_batches,
            reached_batch_limit=reached_batch_limit,
            continuation_required=continuation_required,
        )

    async def earliest_next_run(self) -> datetime | None:
        async with get_session() as session:
            result = await session.execute(
                select(sqlfunc.min(CronJobModel.next_run_at)).where(
                    CronJobModel.status == JobStatus.ACTIVE,
                    CronJobModel.next_run_at.isnot(None),
                )
            )
            return result.scalar()

    async def save_job(self, job: CronJob) -> CronJob:
        async with get_session() as session:
            # The row is read, merged and written back. A writer committing in between aborts that with
            # SQLITE_BUSY_SNAPSHOT, and the write, a run's closing write or an edit, is lost.
            await acquire_write_lock(session)
            existing = (await session.execute(select(CronJobModel).where(CronJobModel.id == job.id))).scalar_one_or_none()

            if existing:
                apply_job_to_model(existing, job)
                await session.commit()
                await session.refresh(existing)
                return job_to_domain(existing)

            model_obj = job_to_model(job)
            session.add(model_obj)
            await session.commit()
            await session.refresh(model_obj)
            return job_to_domain(model_obj)

    async def delete_job(self, job_id: str) -> bool:
        async with get_session() as session:
            result = await session.execute(delete(CronJobModel).where(CronJobModel.id == job_id))
            await session.commit()
            return _exec_rowcount(result) > 0

    async def advance_next_run(self, job_id: str, *, next_run_at: datetime) -> bool:
        # One conditional UPDATE decides which worker dispatches a slot. The due test is the range comparison
        # list_jobs(due_before) makes, never equality on the stored text: a value a microsecond off, or written in
        # an older text format, must still match exactly when list_jobs found the job due.
        # The stamp takes the same `now` as the due test, so the recovery anchor never moves past the instant the slot
        # was judged due; a later stamp would let slots that fell due in between be skipped on restart.
        now = datetime.now(timezone.utc)
        async with get_session() as session:
            result = await session.execute(
                update(CronJobModel)
                .where(
                    CronJobModel.id == job_id,
                    CronJobModel.status == JobStatus.ACTIVE,
                    CronJobModel.next_run_at.isnot(None),
                    CronJobModel.next_run_at <= now,
                )
                .values(next_run_at=next_run_at, updated_at=now)
            )
            await session.commit()
            return _exec_rowcount(result) > 0

    # ------------------------------------------------------------------
    # Run records
    # ------------------------------------------------------------------

    async def save_run(self, run: CronRunRecord) -> None:
        async with get_session() as session:
            session.add(
                CronRunModel(
                    id=run.id,
                    job_id=run.job_id,
                    started_at=run.started_at,
                    finished_at=run.finished_at,
                    duration_ms=run.duration_ms,
                    status=run.status,
                    output=run.output,
                    error=run.error,
                    model=run.model,
                    usage_input_tokens=run.usage_input_tokens,
                    usage_output_tokens=run.usage_output_tokens,
                    usage_total_tokens=run.usage_total_tokens,
                    trigger_source=run.trigger_source,
                    delivery_status=run.delivery_status,
                    delivery_error=run.delivery_error,
                    metadata_json=run.metadata,
                )
            )
            await session.commit()

    async def list_runs(
        self,
        job_id: str | None = None,
        *,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
    ) -> list[CronRunRecord]:
        async with get_session() as session:
            stmt = select(CronRunModel)
            if job_id is not None:
                stmt = stmt.where(CronRunModel.job_id == job_id)
            if status:
                stmt = stmt.where(CronRunModel.status.in_(matching_run_statuses(status)))
            stmt = stmt.order_by(CronRunModel.started_at.desc()).offset(offset).limit(limit)
            result = await session.execute(stmt)
            return [run_to_domain(r) for r in result.scalars().all()]

    async def count_runs(
        self,
        job_id: str | None = None,
        *,
        status: str | None = None,
    ) -> int:
        async with get_session() as session:
            stmt = select(sqlfunc.count()).select_from(CronRunModel)
            if job_id is not None:
                stmt = stmt.where(CronRunModel.job_id == job_id)
            if status:
                stmt = stmt.where(CronRunModel.status.in_(matching_run_statuses(status)))
            return (await session.execute(stmt)).scalar() or 0

    async def purge_old_runs(self, before: datetime) -> int:
        async with get_session() as session:
            result = await session.execute(delete(CronRunModel).where(CronRunModel.finished_at < before))
            await session.commit()
            return _exec_rowcount(result)

    async def delete_job_cascade(self, job_id: str) -> bool:
        async with get_session() as session:
            await session.execute(delete(MonitorStateModel).where(MonitorStateModel.job_id == job_id))
            await session.execute(delete(CronRunModel).where(CronRunModel.job_id == job_id))
            result = await session.execute(delete(CronJobModel).where(CronJobModel.id == job_id))
            await session.commit()
            return _exec_rowcount(result) > 0

    # ------------------------------------------------------------------
    # Monitor state
    # ------------------------------------------------------------------

    async def get_monitor_state(self, job_id: str) -> MonitorState | None:
        async with get_session() as session:
            row = (
                await session.execute(select(MonitorStateModel).where(MonitorStateModel.job_id == job_id))
            ).scalar_one_or_none()

            if not row:
                return None

            return row_to_monitor_state(row)

    async def save_monitor_state(self, state: MonitorState) -> None:
        async with get_session() as session:
            # Same read-then-write as save_job: a writer committing in between aborts it with SQLITE_BUSY_SNAPSHOT, the
            # executor counts that as a failed monitor run, and the new baseline is not stored.
            await acquire_write_lock(session)
            existing = (
                await session.execute(select(MonitorStateModel).where(MonitorStateModel.job_id == state.job_id))
            ).scalar_one_or_none()

            if existing:
                existing.monitor_type = state.monitor_type
                existing.data = state.data
                existing.ttl_days = state.ttl_days
                existing.updated_at = state.updated_at
                existing.failure_count = state.failure_count
                existing.last_failure_at = state.last_failure_at
                existing.last_reset_at = state.last_reset_at
                existing.last_reset_reason = state.last_reset_reason
            else:
                model_obj = MonitorStateModel(
                    job_id=state.job_id,
                    monitor_type=state.monitor_type,
                    data=state.data,
                    ttl_days=state.ttl_days,
                    updated_at=state.updated_at,
                    failure_count=state.failure_count,
                    last_failure_at=state.last_failure_at,
                    last_reset_at=state.last_reset_at,
                    last_reset_reason=state.last_reset_reason,
                )
                session.add(model_obj)

            await session.commit()

    async def batch_get_monitor_states(self, job_ids: list[str]) -> dict[str, MonitorState]:
        if not job_ids:
            return {}

        async with get_session() as session:
            rows = (await session.execute(select(MonitorStateModel).where(MonitorStateModel.job_id.in_(job_ids)))).scalars().all()

            return {row.job_id: row_to_monitor_state(row) for row in rows}

    async def delete_monitor_state(self, job_id: str) -> bool:
        async with get_session() as session:
            result = await session.execute(delete(MonitorStateModel).where(MonitorStateModel.job_id == job_id))
            await session.commit()
            return _exec_rowcount(result) > 0
