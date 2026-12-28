"""Cron expression parsing and next-run calculation.

Wraps ``croniter`` for cron expressions, provides simple arithmetic for
interval and one-shot schedules.  Pure functions — no I/O.

[INPUT]
- toolkits.cron.types::Schedule (POS: Cron job domain types.)

[OUTPUT]
- compute_prev_run: Return the most recent fire time **before** *reference* (defaults to now UTC).
- compute_next_run: Return the next fire time **after** *reference* (defaults to now UTC).
- validate_cron_expr: Return ``True`` when *expr* is a syntactically valid cron expression.
- validate_timezone: Return ``True`` when *tz_name* is a valid IANA timezone.
- min_cron_gap_minutes: Shortest gap between consecutive fires of a 5-field cron expression, sampled from a fixed start.
- describe_schedule: Human-readable summary of a schedule (for UI tooltips).

[POS]
Cron expression parsing and next-run calculation.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from croniter import croniter

from myrm_agent_harness.toolkits.cron.types import Schedule, ScheduleKind
from myrm_agent_harness.utils.time_utils import as_utc

_GAP_SAMPLE_START = datetime(2030, 1, 1, tzinfo=UTC)
_GAP_SAMPLE_FIRES = 41


def compute_prev_run(schedule: Schedule, reference: datetime | None = None) -> datetime | None:
    """Return the most recent fire time **before** *reference* (defaults to now UTC).

    Returns ``None`` for ONCE schedules or when no prior occurrence can be
    determined (e.g. an interval schedule with no anchor).
    """
    now = as_utc(reference or datetime.now(UTC))

    if schedule.kind == ScheduleKind.CRON:
        return _prev_cron(schedule, now)

    if schedule.kind == ScheduleKind.INTERVAL:
        # Interval schedules have no fixed anchor in the domain model,
        # so we cannot compute a deterministic previous slot.
        return None

    return None


def compute_next_run(schedule: Schedule, reference: datetime | None = None) -> datetime | None:
    """Return the next fire time **after** *reference* (defaults to now UTC).

    Returns ``None`` when the schedule has no future occurrence (e.g. a
    one-shot whose time has passed).
    """
    now = as_utc(reference or datetime.now(UTC))

    if schedule.kind == ScheduleKind.CRON:
        return _next_cron(schedule, now)

    if schedule.kind == ScheduleKind.INTERVAL:
        assert schedule.interval_ms
        return now + timedelta(milliseconds=schedule.interval_ms)

    if schedule.kind == ScheduleKind.ONCE:
        assert schedule.run_at
        run_at = as_utc(schedule.run_at)
        return run_at if run_at > now else None

    return None


def validate_cron_expr(expr: str) -> bool:
    """Return ``True`` when *expr* is a syntactically valid cron expression."""
    try:
        croniter(expr)
        return True
    except (ValueError, KeyError):
        return False


def validate_timezone(tz_name: str) -> bool:
    """Return ``True`` when *tz_name* is a valid IANA timezone."""
    try:
        ZoneInfo(tz_name)
        return True
    except (KeyError, Exception):
        return False


def min_cron_gap_minutes(expr: str) -> float | None:
    """Shortest gap, in minutes, between consecutive fires among the first 41 fire times of a 5-field *expr*.

    The fire times are listed in UTC from 2030-01-01, a fixed start so the answer does not depend on today's date.
    Forty gaps expose a dense stretch of a rule that is quick only on some days or hours, such as ``*/2 9 * * 1-5``;
    the sample is not exhaustive, and a shorter gap beyond it meets the 60-second floor that books every slot.
    Returns ``None`` for an expression with other than five fields (a seconds field is left to that floor) or whose
    fire times cannot be listed.
    """
    if len(expr.split()) != 5:
        return None
    try:
        fires = croniter(expr, _GAP_SAMPLE_START)
        times: list[datetime] = [fires.get_next(datetime) for _ in range(_GAP_SAMPLE_FIRES)]
    except (ValueError, KeyError):
        return None
    return min((later - earlier).total_seconds() for earlier, later in pairwise(times)) / 60


def describe_schedule(schedule: Schedule) -> str:
    """Human-readable summary of a schedule (for UI tooltips)."""
    if schedule.kind == ScheduleKind.CRON:
        tz_part = f" ({schedule.tz})" if schedule.tz else ""
        return f"cron: {schedule.expr}{tz_part}"

    if schedule.kind == ScheduleKind.INTERVAL:
        assert schedule.interval_ms
        return _format_interval(schedule.interval_ms)

    if schedule.kind == ScheduleKind.ONCE:
        assert schedule.run_at
        return f"once at {schedule.run_at.isoformat()}"

    return "unknown"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _prev_cron(schedule: Schedule, now: datetime) -> datetime:
    assert schedule.expr
    tz = ZoneInfo(schedule.tz) if schedule.tz else UTC
    base = now.astimezone(tz)
    cron = croniter(schedule.expr, base)
    prev_dt: datetime = cron.get_prev(datetime)
    return prev_dt.astimezone(UTC)


def _next_cron(schedule: Schedule, now: datetime) -> datetime:
    assert schedule.expr
    tz = ZoneInfo(schedule.tz) if schedule.tz else UTC
    base = now.astimezone(tz)
    cron = croniter(schedule.expr, base)
    next_dt: datetime = cron.get_next(datetime)
    return next_dt.astimezone(UTC)


def _format_interval(ms: int) -> str:
    seconds = ms // 1000
    if seconds < 60:
        return f"every {seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"every {minutes}m"
    hours = minutes // 60
    if hours < 24:
        remaining_m = minutes % 60
        return f"every {hours}h{remaining_m}m" if remaining_m else f"every {hours}h"
    days = hours // 24
    return f"every {days}d"
