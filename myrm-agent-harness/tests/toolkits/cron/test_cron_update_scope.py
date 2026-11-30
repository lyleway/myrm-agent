"""``cron_manage`` ``update`` answers success only for a change it made.

The tool declares one signature for all eight actions, but a task is edited through only some of the parameters: the
others are read when it is created. A call that carries one of those, or nothing to change, must not be answered with
``"status": "success"`` while the task stays as it was. These scenarios drive the real tool over the real manager and
the in-memory store and compare the stored task before and after.
"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.types import CronJob, Schedule, ScheduleKind
from tests.support.cron_manager_stack import ManagerStack, make_manager_stack

SHANGHAI = "Asia/Shanghai"
NEW_YORK = "America/New_York"
# Far enough ahead that a one-time task is always in the future, on a day with no daylight-saving change.
MEETING = "2031-06-15T09:00:00"

# One value per parameter only ``add`` reads (``recurring_confirmed`` is covered on its own: it is harmless).
CREATE_ONLY_VALUES: dict[str, object] = {
    "webhook_url": "https://hooks.example.com/run",
    "failure_webhook_url": "https://hooks.example.com/failed",
    "active_start": "09:00",
    "active_end": "18:00",
    "active_tz": SHANGHAI,
    "blueprint": "morning",
    "blueprint_values": '{"time": "08:00"}',
    "stream_url": "wss://example.com/feed",
    "stream_protocol": "sse",
    "stream_filter_json_path": "$.data.price",
    "stream_filter_regex": "up",
    "stream_headers": '{"X-Key": "v"}',
    "poll_url": "https://example.com/data",
    "poll_json_path": "$.value",
    "poll_interval_seconds": 120,
    "reminder": True,
}

# One value per parameter ``update`` applies on its own (``tz`` needs a time to read, ``command`` a shell task and
# ``context_from`` another task, so each has its own scenario).
UPDATE_VALUES: dict[str, object] = {
    "prompt": "a new instruction",
    "model": "openai/gpt-4o-mini",
    "name": "renamed",
    "cron_expr": "0 10 * * *",
    "every_minutes": 30,
    "at": MEETING,
    "max_fires": 5,
    "expires_after": "7d",
    "monitor_enabled": True,
    "session_mode": "daily",
    "required_capabilities": "web_search_tool",
    "tools_allowed": "web_search",
    "skill_ids": "db-diagnostics",
}


@pytest.fixture
def stack() -> ManagerStack:
    return make_manager_stack()


async def _call(stack: ManagerStack, **args: object) -> str:
    tool = create_cron_tools(stack.manager, current_model="m", chat_id="c")[0]
    return str(await tool.ainvoke(args))


async def _daily_job(stack: ManagerStack) -> CronJob:
    return await stack.create("report", Schedule(kind=ScheduleKind.CRON, expr="0 9 * * *", tz=SHANGHAI))


async def _refused(stack: ManagerStack, job: CronJob, **args: object) -> str:
    """Call ``update``, assert the task was left exactly as it was and no success was reported; return the reply."""
    before = deepcopy(await stack.stored(job.id))
    out = await _call(stack, action="update", job_id=job.id, **args)
    assert '"status": "success"' not in out, out
    assert await stack.stored(job.id) == before
    return out


@pytest.mark.parametrize("param", CREATE_ONLY_VALUES)
async def test_a_parameter_only_add_reads_is_refused_by_name(stack: ManagerStack, param: str) -> None:
    job = await _daily_job(stack)

    out = await _refused(stack, job, **{param: CREATE_ONLY_VALUES[param]})

    assert param in out and "action='add'" in out


async def test_the_refusal_names_every_such_parameter_of_the_call(stack: ManagerStack) -> None:
    job = await _daily_job(stack)

    out = await _refused(stack, job, webhook_url="https://hooks.example.com/run", active_start="09:00", reminder=True)

    assert all(name in out for name in ("webhook_url", "active_start", "reminder"))


async def test_one_such_parameter_refuses_the_whole_call_and_applies_none_of_it(stack: ManagerStack) -> None:
    job = await _daily_job(stack)

    await _refused(stack, job, prompt="a new instruction", name="renamed", webhook_url="https://hooks.example.com/run")


@pytest.mark.parametrize("param", UPDATE_VALUES)
async def test_a_parameter_update_applies_is_still_applied(stack: ManagerStack, param: str) -> None:
    job = await _daily_job(stack)
    before = deepcopy(await stack.stored(job.id))

    out = await _call(stack, action="update", job_id=job.id, **{param: UPDATE_VALUES[param]})

    assert json.loads(out)["status"] == "success"
    assert await stack.stored(job.id) != before


async def test_monitor_type_off_is_still_applied(stack: ManagerStack) -> None:
    job = await _daily_job(stack)
    await _call(stack, action="update", job_id=job.id, monitor_enabled=True)
    assert (await stack.stored(job.id)).monitor_config is not None

    out = await _call(stack, action="update", job_id=job.id, monitor_type="off")

    assert json.loads(out)["status"] == "success"
    assert (await stack.stored(job.id)).monitor_config is None


async def test_context_from_is_still_applied(stack: ManagerStack) -> None:
    job = await _daily_job(stack)
    source = await stack.create("source", Schedule(kind=ScheduleKind.CRON, expr="0 8 * * *"))

    out = await _call(stack, action="update", job_id=job.id, context_from=source.id)

    assert json.loads(out)["status"] == "success"
    assert (await stack.stored(job.id)).context_from == (source.id,)


async def test_recurring_confirmed_next_to_a_change_is_harmless(stack: ManagerStack) -> None:
    job = await _daily_job(stack)

    out = await _call(stack, action="update", job_id=job.id, cron_expr="0 10 * * *", recurring_confirmed=True)

    assert json.loads(out)["status"] == "success"
    assert (await stack.stored(job.id)).schedule.expr == "0 10 * * *"


async def test_recurring_confirmed_alone_changes_nothing_and_says_so(stack: ManagerStack) -> None:
    job = await _daily_job(stack)

    out = await _refused(stack, job, recurring_confirmed=True)

    assert "Nothing to update" in out


@pytest.mark.parametrize(
    "args",
    [{}, {"max_fires": 0}, {"every_minutes": -5}, {"prompt": "  ", "name": ""}, {"monitor_enabled": False}],
    ids=["no field", "zero keeps the limit", "negative interval", "blank text", "monitor off by default"],
)
async def test_a_call_with_nothing_to_change_is_refused_and_lists_what_can_change(
    stack: ManagerStack, args: dict[str, object]
) -> None:
    job = await _daily_job(stack)

    out = await _refused(stack, job, **args)

    assert out.startswith("Nothing to update") and all(name in out for name in ("prompt", "cron_expr", "expires_after"))


async def test_a_time_zone_alone_changes_nothing_and_says_how_to_move_a_task(stack: ManagerStack) -> None:
    job = await _daily_job(stack)

    out = await _refused(stack, job, tz=NEW_YORK)

    assert "tz" in out and "cron_expr" in out


async def test_a_time_zone_next_to_a_field_that_does_not_read_it_is_refused(stack: ManagerStack) -> None:
    job = await _daily_job(stack)

    await _refused(stack, job, tz=NEW_YORK, name="renamed")


@pytest.mark.parametrize(
    "time_params",
    [{"cron_expr": "0 10 * * *"}, {"at": MEETING}, {"every_minutes": 30}, {"expires_after": MEETING}],
    ids=["cron_expr", "at", "every_minutes", "expires_after"],
)
async def test_a_time_zone_next_to_a_time_it_reads_is_applied(
    stack: ManagerStack, time_params: dict[str, object]
) -> None:
    job = await _daily_job(stack)

    out = await _call(stack, action="update", job_id=job.id, tz=NEW_YORK, recurring_confirmed=True, **time_params)

    assert json.loads(out)["timezone"] == NEW_YORK
    if "cron_expr" in time_params:
        assert (await stack.stored(job.id)).schedule.tz == NEW_YORK


async def test_a_missing_task_and_a_missing_id_are_still_reported_first(stack: ManagerStack) -> None:
    assert await _call(stack, action="update") == "job_id required. Use action='list' first."
    assert await _call(stack, action="update", job_id="nope") == "Task nope not found."
    assert await _call(stack, action="update", job_id="nope", webhook_url="https://hooks.example.com/run") == (
        "Task nope not found."
    )


def test_every_parameter_of_the_tool_is_classified_once(stack: ManagerStack) -> None:
    from myrm_agent_harness.toolkits.cron.cron_agent_update_scope import (
        CREATE_ONLY_PARAMS,
        SELECTOR_PARAMS,
        UPDATE_PARAMS,
    )

    classified = [*SELECTOR_PARAMS, *UPDATE_PARAMS, *CREATE_ONLY_PARAMS]
    tool = create_cron_tools(stack.manager)[0]

    assert sorted(classified) == sorted(tool.args)
    assert (len(SELECTOR_PARAMS), len(UPDATE_PARAMS), len(CREATE_ONLY_PARAMS)) == (3, 17, 17)
