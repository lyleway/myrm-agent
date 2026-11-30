"""A task is not created or edited with an expiry that has already passed.

The engine expires a job at its first dispatch once ``now >= expires_at``. Before the rule, a task given a passed expiry
was created, answered with a ``next_run``, and paused without one run, with nothing said at creation. These scenarios
drive the manager and the ``cron_manage`` tool over the in-memory store and read the stored task back; a stored task whose
expiry has passed stays editable through every other field.
"""

from __future__ import annotations

import re
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.types import CronJob, CronJobPatch, JobType, Schedule, ScheduleKind
from tests.support.cron_manager_stack import ManagerStack, make_manager_stack

# A calendar literal is safe only in the past: it never becomes a future time.
PAST = datetime(2020, 1, 1, tzinfo=UTC)
DAILY = Schedule(kind=ScheduleKind.CRON, expr="0 9 * * *", tz="UTC")


@pytest.fixture
def stack() -> ManagerStack:
    return make_manager_stack()


def _ahead(**delta: float) -> datetime:
    return datetime.now(UTC) + timedelta(**delta)


async def _create(stack: ManagerStack, expires_at: datetime | None = None) -> CronJob:
    return await stack.manager.create_job("report", JobType.AGENT, DAILY, prompt="p", expires_at=expires_at)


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


@pytest.mark.parametrize("expires_at", [None, _ahead(hours=1)], ids=["none", "an hour ahead"])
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
