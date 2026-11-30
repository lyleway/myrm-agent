"""Zero-Ops Stateful SQLite Migration Engine.

Provides a lightweight SQLite migration utility (no Alembic).
SQLAlchemy AsyncEngine is optional at import time; install `sqlalchemy` when using StatefulMigrationEngine.

[INPUT]
- sqlalchemy (optional)::text, AsyncEngine — lazy import at runtime

[OUTPUT]
- StatefulMigrationEngine: Zero-ops SQLite migration engine with state tracking; a schema that already exists while
  nothing is recorded is baselined (also when an earlier start died before its baseline committed); ``has_pending``
  reports whether a run would still change the database (callers gate pre-migration snapshots on it)
- ledger_checksum_matches: the one reading of a ledger row's checksum, shared by the engine and every other reader of
  the ledger: a baselined row is not compared, a statement skipped as already in place keeps its own checksum behind
  the ``idempotent:`` mark
- MigrationStatement: Versioned SQL migration statement
- MigrationReport: Migration execution detailed report

[POS]
Zero-ops stateful SQLite migration engine. Provides version tracking, precise timing,
checksum verification, and baseline initialization for Agent-in-Sandbox architectures.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy import TextClause
    from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

_SQLALCHEMY_INSTALL_HINT = (
    "sqlalchemy is required for StatefulMigrationEngine. Install with: pip install sqlalchemy  # or uv sync --group dev"
)


def _sql_text(sql: str) -> TextClause:
    try:
        from sqlalchemy import text
    except ImportError as exc:
        raise ImportError(_SQLALCHEMY_INSTALL_HINT) from exc
    return text(sql)


_IDEMPOTENT_ERROR_FRAGMENTS: tuple[str, ...] = (
    "duplicate column name",
    "already exists",
    "index already exists",
    "table .* already exists",
    "no such column",
)


def _is_drift_shaped_skip(error_message: str, sql: str) -> bool:
    """True for the one "idempotent" error that usually means schema drift, not a re-run.

    ``duplicate column`` / ``already exists`` are the expected outcome of replaying a
    statement that landed out-of-band. ``no such column`` is different: a statement could
    not see a column it depends on. Skipping it keeps the server booting, but the schema is
    now missing whatever that statement would have produced.

    ``ALTER TABLE ... DROP COLUMN`` is the exception: dropping a column a baselined
    database never had is a legitimate no-op, not drift.
    """
    lower = error_message.lower()
    if "no such column" not in lower:
        return False
    return "drop column" not in sql.lower()


def _is_idempotent_skip(error_message: str) -> bool:
    """Detect idempotent SQLite errors safe to skip when state was lost.

    Triggers when a CREATE / ALTER statement was already applied out-of-band
    (parallel migration runs, baseline drift, manual hotfixes) but the
    `_schema_migrations` table missed the bookkeeping. Without this guard a
    perfectly migrated schema would refuse to boot.
    """
    lower = error_message.lower()
    return any(fragment in lower for fragment in _IDEMPOTENT_ERROR_FRAGMENTS)


# Marks in front of a ledger checksum. A baselined row records a statement that never ran here, so there is nothing to
# compare. A skipped row keeps the statement's own checksum behind its mark, so later starts compare it like any other.
_BASELINED_MARK = "baselined:"
_IDEMPOTENT_MARK = "idempotent:"


def ledger_checksum_matches(recorded: str, expected: str) -> bool:
    """Whether a ledger row's checksum still belongs to the statement whose checksum is ``expected``.

    A baselined row always passes: it records a statement that never ran here.
    """
    return recorded.startswith(_BASELINED_MARK) or recorded.removeprefix(_IDEMPOTENT_MARK) == expected


@dataclass(frozen=True, slots=True)
class MigrationStatement:
    """A single versioned SQL migration statement."""

    version: int
    sql: str


@dataclass
class MigrationReport:
    """Detailed report of a migration run."""

    applied_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    total_duration_ms: float = 0.0
    slowest_migrations: list[tuple[int, str, float]] = field(default_factory=list)
    error_message: str | None = None
    failed_sql: str | None = None
    failed_version: int | None = None
    baselined: bool = False


class StatefulMigrationEngine:
    """Stateful migration engine for SQLite databases.

    Args:
        engine: The SQLAlchemy AsyncEngine.
        table_name: The name of the state table (default: _schema_migrations).
        baseline_check_sql: SQL to check if the database is already populated
            (e.g., "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").
            If provided and no migration has been recorded yet (the state table is missing or empty)
            but this check passes, all migrations will be marked as "baselined" (applied) without execution.
        slow_threshold_ms: Migrations taking longer than this will be recorded in slowest_migrations.
    """

    def __init__(
        self,
        engine: AsyncEngine,
        table_name: str = "_schema_migrations",
        baseline_check_sql: str | None = None,
        slow_threshold_ms: float = 100.0,
        sync_user_version: bool = True,
    ):
        self.engine = engine
        self.table_name = table_name
        self.baseline_check_sql = baseline_check_sql
        self.slow_threshold_ms = slow_threshold_ms
        self.sync_user_version = sync_user_version

    def _compute_checksum(self, sql: str) -> str:
        """Compute SHA-256 checksum of the SQL statement."""
        return hashlib.sha256(sql.encode("utf-8")).hexdigest()

    async def _state_table_exists(self) -> bool:
        check_sql = "SELECT name FROM sqlite_master WHERE type='table' AND name=:name"
        async with self.engine.connect() as conn:
            result = await conn.execute(_sql_text(check_sql), {"name": self.table_name})
            return result.scalar() is not None

    async def _init_state_table(self) -> None:
        """Create the state table if it doesn't exist."""
        create_sql = f"""
        CREATE TABLE IF NOT EXISTS {self.table_name} (
            version INTEGER PRIMARY KEY,
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            duration_ms REAL NOT NULL,
            checksum VARCHAR(64) NOT NULL
        )
        """
        async with self.engine.begin() as conn:
            await conn.execute(_sql_text(create_sql))

    async def _read_applied(self) -> dict[int, str]:
        """Applied migration versions mapped to the checksum recorded when they ran."""
        async with self.engine.connect() as conn:
            result = await conn.execute(_sql_text(f"SELECT version, checksum FROM {self.table_name}"))
            return {row[0]: row[1] for row in result}

    async def has_pending(self, migrations: list[MigrationStatement]) -> bool:
        """Whether ``run_migrations`` would still do any work for these statements.

        Read-only. A missing or empty state table counts as pending: the first run applies every
        statement or baselines an existing schema, and neither is a no-op.
        """
        if not await self._state_table_exists():
            return True
        applied = await self._read_applied()
        return any(m.version not in applied for m in migrations)

    async def _needs_baseline(self) -> bool:
        """Check if the database is already populated and needs baselining."""
        if not self.baseline_check_sql:
            return False
        try:
            async with self.engine.connect() as conn:
                result = await conn.execute(_sql_text(self.baseline_check_sql))
                return result.scalar() is not None
        except Exception as exc:
            logger.debug("Baseline check failed: %s", exc)
            return False

    async def run_migrations(self, migrations: list[MigrationStatement]) -> MigrationReport:
        """Execute pending migrations sequentially."""
        report = MigrationReport()
        total_start = time.time()

        await self._init_state_table()
        applied_versions = await self._read_applied()

        # Baseline whenever nothing has ever been recorded, not only in the run that created the state table: a
        # process killed after the table committed and before the baseline rows did leaves an empty table next to a
        # schema the statements never built, and replaying them from V0 then fails on every later start. The rows
        # are inserted idempotently because a second process can reach the same decision before the first commits.
        if not applied_versions and await self._needs_baseline():
            logger.info("Existing database detected. Baselining migrations...")
            async with self.engine.begin() as conn:
                for m in migrations:
                    checksum = self._compute_checksum(m.sql)
                    insert_sql = f"""
                    INSERT OR IGNORE INTO {self.table_name} (version, duration_ms, checksum)
                    VALUES (:version, 0, :checksum)
                    """
                    await conn.execute(
                        _sql_text(insert_sql),
                        {"version": m.version, "checksum": _BASELINED_MARK + checksum},
                    )
                if self.sync_user_version and migrations:
                    max_v = max(m.version for m in migrations)
                    await conn.execute(_sql_text(f"PRAGMA user_version = {max_v}"))
            report.skipped_count = len(migrations)
            report.baselined = True
            report.total_duration_ms = (time.time() - total_start) * 1000
            return report

        # Execute pending migrations
        for m in migrations:
            if m.version in applied_versions:
                # Verify checksum to prevent tampering
                existing_checksum = applied_versions[m.version]
                expected_checksum = self._compute_checksum(m.sql)
                if not ledger_checksum_matches(existing_checksum, expected_checksum):
                    msg = (
                        f"Migration V{m.version} has been modified after being applied. "
                        f"This is a critical error. Never modify past migrations. "
                        f"Expected checksum: {expected_checksum}, found: {existing_checksum}"
                    )
                    logger.warning(msg)
                report.skipped_count += 1
                continue

            start_time = time.time()
            try:
                async with self.engine.begin() as conn:
                    await conn.execute(_sql_text(m.sql))
                    duration_ms = (time.time() - start_time) * 1000
                    checksum = self._compute_checksum(m.sql)
                    insert_sql = f"""
                    INSERT INTO {self.table_name} (version, duration_ms, checksum)
                    VALUES (:version, :duration_ms, :checksum)
                    """
                    await conn.execute(
                        _sql_text(insert_sql),
                        {"version": m.version, "duration_ms": duration_ms, "checksum": checksum},
                    )

                report.applied_count += 1
                if duration_ms > self.slow_threshold_ms:
                    report.slowest_migrations.append((m.version, m.sql, duration_ms))

            except Exception as e:
                duration_ms = (time.time() - start_time) * 1000
                if _is_idempotent_skip(str(e)):
                    first_line = str(e).splitlines()[0][:120]
                    if _is_drift_shaped_skip(str(e), m.sql):
                        logger.warning(
                            "Migration V%d skipped on a missing column — schema drift? (%s) sql=%s",
                            m.version,
                            first_line,
                            m.sql.strip()[:120],
                        )
                    else:
                        logger.info(
                            "Migration V%d idempotent skip (%s): %s",
                            m.version,
                            type(e).__name__,
                            first_line,
                        )
                    async with self.engine.begin() as conn:
                        checksum = self._compute_checksum(m.sql)
                        insert_sql = f"""
                        INSERT INTO {self.table_name} (version, duration_ms, checksum)
                        VALUES (:version, :duration_ms, :checksum)
                        """
                        await conn.execute(
                            _sql_text(insert_sql),
                            {
                                "version": m.version,
                                "duration_ms": duration_ms,
                                "checksum": _IDEMPOTENT_MARK + checksum,
                            },
                        )
                    report.skipped_count += 1
                    continue

                report.failed_count = 1
                report.error_message = str(e)
                report.failed_sql = m.sql
                report.failed_version = m.version
                break

        # Sync PRAGMA user_version to latest applied migration version
        if self.sync_user_version and migrations and report.failed_count == 0:
            max_v = max(m.version for m in migrations)
            try:
                async with self.engine.begin() as conn:
                    await conn.execute(_sql_text(f"PRAGMA user_version = {max_v}"))
            except Exception as exc:
                logger.warning("Failed to update PRAGMA user_version to %d: %s", max_v, exc)

        report.total_duration_ms = (time.time() - total_start) * 1000
        report.slowest_migrations.sort(key=lambda x: x[2], reverse=True)
        return report
