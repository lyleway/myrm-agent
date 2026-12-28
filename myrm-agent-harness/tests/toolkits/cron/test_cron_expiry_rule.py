"""A task is not created or edited with an expiry that cannot work: one that has passed, or one that is not later than
the first run its schedule books.

The engine expires a job at its first dispatch once ``now >= expires_at``, so either expiry would leave a task that is
created, answered with a ``next_run`` and paused without one run, with nothing said at creation. These scenarios drive the
manager and the ``cron_manage`` tool over the in-memory store and read the stored task back; a stored task whose expiry
has passed stays editable through every other field, and an edit that moves only the expiry is judged against now.
"""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.engine.parser import compute_next_run
from myrm_agent_harness.toolkits.cron.types import CronJob, CronJobPatch, JobType, Schedule, ScheduleKind
from tests.support.cron_manager_stack import ManagerStack, make_manager_stack

# A calendar literal is safe only in the past: it never becomes a future time.
PAST = datetime(2020, 1, 1, tzinfo=UTC)
DAILY = Schedule(kind=ScheduleKind.CRON, expr="0 9 * * *", tz="UTC")
# Its next slot is a fixed instant up to a year ahead, so a test can name the first run without racing the clock.
YEARLY = Schedule(kind=ScheduleKind.CRON, expr="0 0 1 1 *", tz="UTC")
HOURLY = Schedule(kind=ScheduleKind.INTERVAL, interval_ms=3_600_000)


@pytest.fixture
def stack() -> ManagerStack:
    return make_manager_stack()


def _ahead(**delta: float) -> datetime:
    return datetime.now(UTC) + timedelta(**delta)


def _once(**delta: float) -> Schedule:
    return Schedule(kind=ScheduleKind.ONCE, run_at=_ahead(**delta))


def _iso(**delta: float) -> str:
    return _ahead(**delta).strftime("%Y-%m-%dT%H:%M:%S")


async def _create(stack: ManagerStack, expires_at: datetime | None = None, schedule: Schedule = DAILY) -> CronJob:
    return await stack.manager.create_job("report", JobType.AGENT, schedule, prompt="p", expires_at=expires_at)


async def _call(stack: ManagerStack, **args: object) -> str:
    tool = create_cron_tools(stack.manager, current_model="m", chat_id="c")[0]
    return str(await tool.ainvoke(args))


@pytest.mark.parametrize(
    "expires_at",
    [PAST, PAST.replace(tzinfo=None), datetime.now(UTC) - timedelta(seconds=1)],
    ids=["passed", "passed without offset", "one second ago"],
)
async def test_a_task_is_not_created_with_a_passed_expiry(stack: ManagerStack, expires_at: datetime) -> None:
    with pytest.raises(ValueError, match="expires_at"):
        await _create(stack, expires_at)

    assert await stack.store.list_jobs() == []


async def test_the_refusal_names_the_field_and_a_future_time_to_use(stack: ManagerStack) -> None:
    before = datetime.now(UTC)

    with pytest.raises(ValueError, match="expires_at") as refused:
        await _create(stack, PAST)

    example = re.search(r"e\.g\. (\S+)$", str(refused.value))
    assert example is not None, str(refused.value)
    assert before < datetime.fromisoformat(example.group(1)) <= before + timedelta(days=2)


@pytest.mark.parametrize("expires_at", [None, _ahead(days=2)], ids=["none", "two days ahead"])
async def test_a_task_is_created_with_no_expiry_or_a_future_one(
    stack: ManagerStack, expires_at: datetime | None
) -> None:
    job = await _create(stack, expires_at)

    assert (await stack.stored(job.id)).expires_at == expires_at


def test_the_expiry_must_be_ahead_of_now_the_way_the_engine_reads_it(stack: ManagerStack) -> None:
    now = datetime.now(UTC)

    with pytest.raises(ValueError, match="expires_at"):
        stack.manager._validate_expiry(now, now)

    stack.manager._validate_expiry(now + timedelta(microseconds=1), now)


def test_a_passed_expiry_is_named_in_utc_whatever_offset_it_came_with(stack: ManagerStack) -> None:
    expiry = datetime(2026, 12, 20, 9, 0, tzinfo=timezone(timedelta(hours=8)))
    now = datetime(2026, 12, 20, 2, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match=re.escape("expires_at 2026-12-20T01:00:00+00:00 has already passed")):
        stack.manager._validate_expiry(expiry, now)


def test_an_expiry_whose_utc_form_leaves_the_calendar_is_refused_as_a_bad_input(stack: ManagerStack) -> None:
    expiry = datetime(9999, 12, 31, 23, 59, tzinfo=timezone(timedelta(hours=-8)))

    with pytest.raises(ValueError, match="cannot be expressed in UTC"):
        stack.manager._validate_expiry(expiry, datetime.now(UTC))


async def test_an_edit_to_a_passed_expiry_is_refused_before_any_field_changes(stack: ManagerStack) -> None:
    job = await _create(stack, _ahead(days=3))
    before = deepcopy(await stack.stored(job.id))

    with pytest.raises(ValueError, match="expires_at"):
        await stack.manager.update_job(job.id, CronJobPatch(name="renamed", expires_at=PAST))

    assert await stack.stored(job.id) == before


async def test_an_edit_sets_a_future_expiry_or_clears_it(stack: ManagerStack) -> None:
    job = await _create(stack, _ahead(days=3))
    later = _ahead(days=30)

    await stack.manager.update_job(job.id, CronJobPatch(expires_at=later))
    assert (await stack.stored(job.id)).expires_at == later

    await stack.manager.update_job(job.id, CronJobPatch(clear_expires_at=True))
    assert (await stack.stored(job.id)).expires_at is None


class TestAStoredTaskWhoseExpiryHasPassed:
    @pytest.fixture
    async def stale(self, stack: ManagerStack) -> CronJob:
        job = await _create(stack)
        await stack.rewrite(job.id, expires_at=PAST)
        return job

    async def test_is_editable_through_every_other_field(self, stack: ManagerStack, stale: CronJob) -> None:
        await stack.manager.update_job(stale.id, CronJobPatch(name="renamed"))

        assert (await stack.stored(stale.id)).name == "renamed"

    @pytest.mark.parametrize("same", [PAST, PAST.replace(tzinfo=None)], ids=["with offset", "without offset"])
    async def test_is_editable_by_a_form_that_sends_its_expiry_back_unchanged(
        self, stack: ManagerStack, stale: CronJob, same: datetime
    ) -> None:
        await stack.manager.update_job(stale.id, CronJobPatch(name="renamed", expires_at=same))

        assert (await stack.stored(stale.id)).name == "renamed"

    async def test_refuses_another_passed_expiry(self, stack: ManagerStack, stale: CronJob) -> None:
        with pytest.raises(ValueError, match="expires_at"):
            await stack.manager.update_job(stale.id, CronJobPatch(expires_at=PAST + timedelta(days=1)))

        assert (await stack.stored(stale.id)).expires_at == PAST

    async def test_takes_a_future_expiry_or_none(self, stack: ManagerStack, stale: CronJob) -> None:
        later = _ahead(days=30)
        await stack.manager.update_job(stale.id, CronJobPatch(expires_at=later))
        assert (await stack.stored(stale.id)).expires_at == later

        await stack.manager.update_job(stale.id, CronJobPatch(clear_expires_at=True))
        assert (await stack.stored(stale.id)).expires_at is None


_RECURRING_TASK = {"action": "add", "prompt": "check", "cron_expr": "0 9 * * *", "recurring_confirmed": True}


@pytest.mark.parametrize("expires_after", ["2020-01-01T00:00:00", "2020-01-01T00:00:00+08:00", "0d"])
async def test_the_tool_refuses_to_add_a_task_whose_expiry_has_passed(stack: ManagerStack, expires_after: str) -> None:
    out = await _call(stack, **_RECURRING_TASK, expires_after=expires_after)

    assert '"status": "success"' not in out and "expires_at" in out
    assert await stack.store.list_jobs() == []


@pytest.mark.parametrize(
    "expires_after",
    ["3d", "2w", (datetime.now(UTC) + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%S")],
    ids=["days", "weeks", "an ISO time ahead"],
)
async def test_the_tool_adds_a_task_with_a_future_expiry(stack: ManagerStack, expires_after: str) -> None:
    out = await _call(stack, **_RECURRING_TASK, expires_after=expires_after)

    assert '"status": "success"' in out
    (job,) = await stack.store.list_jobs()
    assert job.expires_at is not None and job.expires_at > datetime.now(UTC)


async def test_the_tool_refuses_to_move_a_task_to_a_passed_expiry_and_leaves_it_as_it_was(stack: ManagerStack) -> None:
    job = await _create(stack, _ahead(days=3))
    before = deepcopy(await stack.stored(job.id))

    out = await _call(stack, action="update", job_id=job.id, expires_after="2020-01-01T00:00:00", name="renamed")

    assert '"status": "success"' not in out and "expires_at" in out
    assert await stack.stored(job.id) == before


async def test_the_tool_moves_a_task_to_a_future_expiry(stack: ManagerStack) -> None:
    job = await _create(stack, _ahead(days=3))

    out = await _call(stack, action="update", job_id=job.id, expires_after="30d")

    assert '"status": "success"' in out
    stored_expiry = (await stack.stored(job.id)).expires_at
    assert stored_expiry is not None and stored_expiry > _ahead(days=29)


@pytest.mark.parametrize("schedule", [_once(days=3), HOURLY], ids=["a one-shot three days out", "an hourly task"])
async def test_a_task_is_not_created_with_an_expiry_before_its_first_run(
    stack: ManagerStack, schedule: Schedule
) -> None:
    with pytest.raises(ValueError, match="first run"):
        await _create(stack, _ahead(minutes=30), schedule)

    assert await stack.store.list_jobs() == []


async def test_the_expiry_must_be_later_than_the_first_run_not_equal_to_it(stack: ManagerStack) -> None:
    first_run = compute_next_run(YEARLY, datetime.now(UTC))
    assert first_run is not None

    with pytest.raises(ValueError, match="first run"):
        await _create(stack, first_run, YEARLY)
    assert await stack.store.list_jobs() == []

    later = first_run + timedelta(seconds=1)
    job = await _create(stack, later, YEARLY)
    assert (await stack.stored(job.id)).expires_at == later


async def test_the_refusal_names_the_first_run_and_a_time_to_use(stack: ManagerStack) -> None:
    first_run = compute_next_run(YEARLY, datetime.now(UTC))
    assert first_run is not None

    with pytest.raises(ValueError, match="expires_at") as refused:
        await _create(stack, first_run, YEARLY)

    message = str(refused.value)
    assert f"first run at {first_run.isoformat(timespec='seconds')}" in message
    example = re.search(r"e\.g\. (\S+)$", message)
    assert example is not None, message
    assert datetime.fromisoformat(example.group(1)) > first_run


async def test_a_task_with_no_first_run_or_no_expiry_is_not_judged(stack: ManagerStack) -> None:
    job = await _create(stack, _ahead(days=2))

    stack.manager._validate_expiry_outlasts_first_run(replace(job, next_run_at=None, expires_at=PAST))
    stack.manager._validate_expiry_outlasts_first_run(replace(job, expires_at=None))


async def test_a_new_schedule_that_first_runs_after_the_expiry_is_refused_before_the_task_changes(
    stack: ManagerStack,
) -> None:
    job = await _create(stack, _ahead(days=2))
    before = deepcopy(await stack.stored(job.id))

    with pytest.raises(ValueError, match="first run"):
        await stack.manager.update_job(job.id, CronJobPatch(name="renamed", schedule=_once(days=5)))

    assert await stack.stored(job.id) == before


async def test_a_new_schedule_that_first_runs_before_the_expiry_is_taken(stack: ManagerStack) -> None:
    job = await _create(stack, _ahead(days=2))

    await stack.manager.update_job(job.id, CronJobPatch(schedule=HOURLY))

    stored = await stack.stored(job.id)
    assert stored.schedule == HOURLY
    assert stored.next_run_at is not None and stored.expires_at is not None and stored.next_run_at < stored.expires_at


async def test_an_edit_that_moves_only_the_expiry_is_judged_against_now_not_the_next_run(stack: ManagerStack) -> None:
    job = await _create(stack, schedule=HOURLY)
    soon = _ahead(minutes=30)

    await stack.manager.update_job(job.id, CronJobPatch(expires_at=soon))

    assert (await stack.stored(job.id)).expires_at == soon


async def test_the_tool_refuses_to_add_a_task_whose_expiry_comes_before_its_first_run(stack: ManagerStack) -> None:
    out = await _call(stack, action="add", prompt="check", at=_iso(days=3), expires_after=_iso(hours=1))

    assert '"status": "success"' not in out and "expires_at" in out and "first run" in out
    assert await stack.store.list_jobs() == []


async def test_the_tool_refuses_a_new_schedule_that_first_runs_after_the_expiry_and_leaves_the_task_as_it_was(
    stack: ManagerStack,
) -> None:
    job = await _create(stack, _ahead(days=2))
    before = deepcopy(await stack.stored(job.id))

    out = await _call(stack, action="update", job_id=job.id, at=_iso(days=5))

    assert '"status": "success"' not in out and "first run" in out
    assert await stack.stored(job.id) == before
