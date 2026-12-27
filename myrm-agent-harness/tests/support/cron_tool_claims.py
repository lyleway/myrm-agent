"""What a model gets from the ``cron_manage`` tool, one check per promise its description makes.

[INPUT]
- core.context_vars::user_timezone_var (POS: the zone the request carries)
- toolkits.cron.blueprint_job_spec::BlueprintJobSpec (POS: the blueprint a model may name)
- toolkits.cron.cron_agent_tools::create_cron_tools (POS: the tool under test)
- toolkits.cron.delivery::WebhookDelivery (POS: the delivery a task's webhook address gets, with no application adapter)
- toolkits.cron.job_listing::LIST_LIMIT (POS: how many tasks one ``list`` shows)
- tests.support.cron_manager_stack::ManagerStack, make_manager_stack (POS: a real manager over the in-memory store)

[OUTPUT]
- World: the tool a model calls and the store it writes to, with `call`, `add`, `accepted_job` and `refused`
- OkRunner: a runner whose every run succeeds
- one check coroutine per promise (`one_schedule`, `cron_gap_floor`, `run_is_a_trial`, ...): runs the behavior the
  sentence promises and asserts it, over the tool, the manager, the scheduler and the generic webhook delivery
- SHANGHAI / NEW_YORK / MEETING / MEETING_UTC / MODEL / ACTIONS: the values the checks and the claim table share

[POS]
Behavior half of the description contract: ``test_cron_tool_description_contract.py`` holds the sentences and pins them
in both languages, this module holds what each sentence must be true of.
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from myrm_agent_harness.core.context_vars import user_timezone_var
from myrm_agent_harness.toolkits.cron.blueprint_job_spec import BlueprintFiller, BlueprintJobSpec
from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.delivery import WebhookDelivery
from myrm_agent_harness.toolkits.cron.job_listing import LIST_LIMIT
from myrm_agent_harness.toolkits.cron.types import (
    CronJob,
    JobResult,
    JobStatus,
    JobType,
    Schedule,
    ScheduleKind,
    SessionTarget,
)
from tests.support.cron_manager_stack import ManagerStack

MODEL = "test/model"
SHANGHAI = "Asia/Shanghai"
NEW_YORK = "America/New_York"
# Far enough ahead that a one-time task is always in the future, on a day with no daylight-saving change.
MEETING = "2031-06-15T09:00:00"
MEETING_UTC = datetime(2031, 6, 15, 1, 0, tzinfo=UTC)  # the same wall clock read in Shanghai
ACTIONS = {"add", "list", "update", "remove", "run", "pause", "resume", "blueprints"}
_SUCCESS = '"status": "success"'
_RECURRING = {"recurring_confirmed": True}
_DAILY = {"cron_expr": "0 9 * * *", **_RECURRING}
_POLL_URL = "https://example.com/data"


class OkRunner:
    async def run(self, job: CronJob, *, context: str = "") -> JobResult:
        return JobResult(success=True, output="ok")


@dataclass
class World:
    """The tool a model calls and the store it writes to."""

    stack: ManagerStack
    filler: BlueprintFiller | None = None

    async def call(self, **args: object) -> str:
        tool = create_cron_tools(self.stack.manager, current_model=MODEL, chat_id="c", blueprint_filler=self.filler)[0]
        return str(await tool.ainvoke(args))

    async def add(self, **args: object) -> str:
        return await self.call(**{"action": "add", "prompt": "p", **args})

    async def accepted_job(self, **args: object) -> CronJob:
        """Add a task, assert the tool accepted it and return it as stored."""
        out = await self.add(**args)
        assert _SUCCESS in out, out
        return await self.stack.stored(json.loads(out)["job_id"])

    async def refused(self, **args: object) -> str:
        """Add a task, assert the tool refused it and stored nothing; return the refusal."""
        before = len(await self.stack.store.list_jobs())
        out = await self.add(**args)
        assert _SUCCESS not in out and len(await self.stack.store.list_jobs()) == before, out
        return out


async def one_schedule(w: World) -> None:
    assert "ONE schedule param" in await w.refused(cron_expr="0 9 * * *", every_minutes=30, **_RECURRING)


async def recurring_needs_confirmation(w: World) -> None:
    for schedule in ({"cron_expr": "0 9 * * *"}, {"every_minutes": 30}):
        await w.refused(**schedule)
        await w.accepted_job(**schedule, **_RECURRING)
    # The gate reads the schedule the task ends up with, whoever chose it: a reminder's, or a blueprint's own.
    await w.refused(reminder=True, cron_expr="0 9 * * *")
    w.filler = _morning_blueprint
    await w.refused(blueprint="morning")
    assert (await w.accepted_job(blueprint="morning", **_RECURRING)).schedule.kind == ScheduleKind.CRON


async def command_excludes_prompt(w: World) -> None:
    await w.refused(command="echo hi", **_DAILY)


async def reminder_takes_a_prompt_only(w: World) -> None:
    await w.refused(reminder=True, command="echo hi", at=MEETING)
    assert (await w.accepted_job(reminder=True, at=MEETING)).job_type == JobType.REMINDER


async def reminder_takes_any_one_schedule(w: World) -> None:
    reminders = [
        await w.accepted_job(reminder=True, at=MEETING),
        await w.accepted_job(reminder=True, **_DAILY),
        await w.accepted_job(reminder=True, every_minutes=60, **_RECURRING),
    ]
    assert {job.job_type for job in reminders} == {JobType.REMINDER}
    assert [job.schedule.kind for job in reminders] == [ScheduleKind.ONCE, ScheduleKind.CRON, ScheduleKind.INTERVAL]


_MORNING = Schedule(kind=ScheduleKind.CRON, expr="0 8 * * *")


def _morning_blueprint(_blueprint_id: str, _values: dict[str, str], _tz: str | None) -> BlueprintJobSpec:
    """A blueprint that brings its own recurring schedule."""
    return BlueprintJobSpec(schedule=_MORNING, prompt="brief", name="brief")


async def blueprint_brings_its_schedule(w: World) -> None:
    w.filler = _morning_blueprint
    assert "sets its own schedule" in await w.refused(blueprint="morning", every_minutes=30, **_RECURRING)
    assert (await w.accepted_job(blueprint="morning", **_RECURRING)).schedule.expr == "0 8 * * *"


async def event_trigger_needs_no_schedule(w: World) -> None:
    for trigger in ({"stream_url": "wss://example.com/feed"}, {"poll_url": _POLL_URL}):
        job = await w.accepted_job(**trigger)
        assert (job.schedule.kind, job.schedule.interval_ms) == (ScheduleKind.INTERVAL, 5 * 60_000)


async def every_minutes_floor(w: World) -> None:
    await w.refused(every_minutes=4, **_RECURRING)
    assert (await w.accepted_job(every_minutes=5, **_RECURRING)).schedule.interval_ms == 5 * 60_000


async def cron_gap_floor(w: World) -> None:
    for too_fast in ("* * * * *", "*/4 * * * *", "0,3 * * * *"):
        await w.refused(cron_expr=too_fast, **_RECURRING)
    await w.accepted_job(cron_expr="*/5 * * * *", **_RECURRING)


async def at_is_in_the_future(w: World) -> None:
    await w.refused(at="2020-01-01T10:00:00")
    await w.accepted_job(at=MEETING)
    # The example a malformed time is answered with is itself a time that is still ahead.
    reply = await w.refused(at="tomorrow at ten")
    examples = re.findall(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2})?", reply)
    assert len(examples) == 2, reply
    assert all(_aware(datetime.fromisoformat(example)) > datetime.now(UTC) for example in examples), reply


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def tz_reads_every_wall_clock_time(w: World) -> None:
    once = await w.accepted_job(at=MEETING, tz=SHANGHAI)
    assert once.schedule.run_at == MEETING_UTC
    with_offset = await w.accepted_job(at="2031-06-15T09:00:00+02:00", tz=SHANGHAI)
    assert with_offset.schedule.run_at == datetime(2031, 6, 15, 7, 0, tzinfo=UTC)
    recurring = await w.accepted_job(
        tz=SHANGHAI, active_start="08:00", active_end="20:00", expires_after=MEETING, **_DAILY
    )
    assert recurring.schedule.tz == SHANGHAI and recurring.expires_at == MEETING_UTC
    assert recurring.next_run_at is not None and recurring.next_run_at.astimezone(UTC).hour == 1


async def tz_falls_back(w: World) -> None:
    assert (await w.accepted_job(at=MEETING)).schedule.run_at == datetime(2031, 6, 15, 9, 0, tzinfo=UTC)
    token = user_timezone_var.set(SHANGHAI)
    try:
        assert (await w.accepted_job(at=MEETING)).schedule.run_at == MEETING_UTC
        new_yorker = await w.accepted_job(tz=NEW_YORK, **_DAILY)
        await w.call(action="update", job_id=new_yorker.id, cron_expr="0 10 * * *")
    finally:
        user_timezone_var.reset(token)
    assert (await w.stack.stored(new_yorker.id)).schedule.tz == NEW_YORK


async def active_window(w: World) -> None:
    assert (await w.accepted_job(active_start="09:00", **_DAILY)).active_hours is None
    both = await w.accepted_job(active_start="09:00", active_end="18:00", tz=SHANGHAI, **_DAILY)
    assert both.active_hours is not None and both.active_hours.tz == SHANGHAI
    # 09:00 in Shanghai is 20:00 or 21:00 the evening before in New York, so the window there must cover the evening.
    own = await w.accepted_job(active_start="19:00", active_end="23:00", tz=SHANGHAI, active_tz=NEW_YORK, **_DAILY)
    assert own.active_hours is not None and own.active_hours.tz == NEW_YORK


async def max_fires(w: World) -> None:
    assert (await w.accepted_job(max_fires=0, **_DAILY)).max_fires is None
    limited = await w.accepted_job(max_fires=3, **_DAILY)
    await w.call(action="update", job_id=limited.id, max_fires=0)
    assert (await w.stack.stored(limited.id)).max_fires == 3


async def expires_after(w: World) -> None:
    minutes = await w.accepted_job(expires_after="30m", every_minutes=5, **_RECURRING)
    assert minutes.expires_at is not None
    assert abs((minutes.expires_at - datetime.now(UTC)).total_seconds() - 30 * 60) < 60
    for text, seconds in (("3d", 3 * 86_400), ("2w", 14 * 86_400), ("30d", 30 * 86_400)):
        job = await w.accepted_job(expires_after=text, **_DAILY)
        assert job.expires_at is not None
        assert abs((job.expires_at - datetime.now(UTC)).total_seconds() - seconds) < 60
    assert "a month as '30d'" in await w.refused(expires_after="3000000d", **_DAILY)
    assert (await w.accepted_job(expires_after="2031-06-15T09:00:00+08:00", **_DAILY)).expires_at == MEETING_UTC
    # A task that expires before it can run is refused, on creation and on edit, whichever way the time is written.
    for passed in ("2020-01-01T00:00:00", "2020-01-01T00:00:00+08:00", "0d"):
        assert "expires_at" in await w.refused(expires_after=passed, **_DAILY)
    job = await w.accepted_job(**_DAILY)
    reply = await w.call(action="update", job_id=job.id, expires_after="2020-01-01T00:00:00")
    assert _SUCCESS not in reply and (await w.stack.stored(job.id)).expires_at is None
    # So is a time that is still ahead but comes before the task's first run, and a new schedule that first runs after it.
    soon = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S")
    assert "first run" in await w.refused(at=MEETING, expires_after=soon)
    expiring = await w.accepted_job(expires_after="3d", **_DAILY)
    reply = await w.call(action="update", job_id=expiring.id, at=MEETING)
    assert _SUCCESS not in reply and "first run" in reply
    assert (await w.stack.stored(expiring.id)).schedule == expiring.schedule


async def run_is_a_trial(w: World) -> None:
    recurring = await w.accepted_job(max_fires=3, **_DAILY)
    one_time = await w.accepted_job(at=MEETING)
    for job in (recurring, one_time):
        assert await w.call(action="run", job_id=job.id) == f"Task {job.id} triggered."
        await w.stack.settle()
        after = await w.stack.stored(job.id)
        assert (after.status, after.next_run_at, after.fire_count) == (JobStatus.ACTIVE, job.next_run_at, 0)
        assert after.last_run_at is not None


async def session_modes(w: World) -> None:
    modes = {"isolated": SessionTarget.ISOLATED, "main": SessionTarget.MAIN, "daily": SessionTarget.DAILY}
    for mode, target in modes.items():
        assert (await w.accepted_job(session_mode=mode, **_DAILY)).session_target == target
    await w.refused(session_mode="weekly", **_DAILY)


async def names(w: World) -> None:
    assert (await w.accepted_job(prompt="Check the inbox", **_DAILY)).name.strip()
    await w.accepted_job(name="Backup DB", **_DAILY)
    for needle in ("backup", "BACKUP", "up D"):
        assert "Backup DB" in await w.call(action="list", name_filter=needle)
    assert "Backup DB" not in await w.call(action="list", name_filter="restore")


async def list_is_bounded(w: World) -> None:
    """``list`` shows the newest ``LIST_LIMIT`` tasks, says older ones are left out, and a name still finds them."""
    first = datetime(2031, 1, 1, tzinfo=UTC)
    for i in range(LIST_LIMIT + 1):
        schedule = Schedule(kind=ScheduleKind.INTERVAL, interval_ms=3_600_000)
        await w.stack.store.save_job(
            CronJob(
                id=f"id-{i}",
                name=f"task-{i}",
                job_type=JobType.AGENT,
                schedule=schedule,
                prompt="p",
                created_at=first + timedelta(minutes=i),
            )
        )

    cut = await w.call(action="list")
    assert re.findall(r"\] (task-\d+) ", cut) == [f"task-{i}" for i in range(LIST_LIMIT, 0, -1)]
    assert f"newest {LIST_LIMIT} of {LIST_LIMIT + 1} tasks" in cut and "name_filter" in cut
    assert "] task-0 " in await w.call(action="list", name_filter="task-0")

    await w.stack.store.delete_job("id-0")
    fits = await w.call(action="list")
    assert fits.startswith(f"{LIST_LIMIT} task(s):") and "newest" not in fits


async def model(w: World) -> None:
    assert (await w.accepted_job(**_DAILY)).model == MODEL
    assert (await w.accepted_job(model="openai/gpt-4o-mini", **_DAILY)).model == "openai/gpt-4o-mini"


async def tools_allowed(w: World) -> None:
    job = await w.accepted_job(tools_allowed="web_search,memory", **_DAILY)
    assert tuple(job.tools_allowed or ()) == ("web_search", "memory")


async def poll_interval(w: World) -> None:
    await w.refused(poll_url=_POLL_URL, poll_interval_seconds=30)
    job = await w.accepted_job(poll_url=_POLL_URL)
    assert job.triggers is not None and job.triggers.polls[0].interval_seconds == 300


async def monitor(w: World) -> None:
    hashed = await w.accepted_job(monitor_enabled=True, monitor_type="hash", **_DAILY)
    assert hashed.monitor_config is not None and hashed.monitor_config.monitor_type == "hash"
    await w.refused(monitor_enabled=True, monitor_type="bogus", **_DAILY)
    watched = await w.accepted_job(monitor_enabled=True, **_DAILY)
    await w.call(action="update", job_id=watched.id, monitor_type="off")
    assert (await w.stack.stored(watched.id)).monitor_config is None


async def context_from(w: World) -> None:
    source = await w.accepted_job(**_DAILY)
    assert (await w.accepted_job(context_from=source.id, **_DAILY)).context_from == (source.id,)
    await w.refused(context_from="does-not-exist", **_DAILY)


async def update_answers_success_only_for_a_change(w: World) -> None:
    job = await w.accepted_job(**_DAILY)
    before = deepcopy(await w.stack.stored(job.id))
    # What ``update`` does not read, or nothing at all, changes nothing and must not be reported as done.
    for ignored in ({"webhook_url": "https://hooks.example.com/run"}, {"active_start": "09:00"}, {"tz": NEW_YORK}, {}):
        reply = await w.call(action="update", job_id=job.id, **ignored)
        assert _SUCCESS not in reply, reply
        assert await w.stack.stored(job.id) == before
    assert _SUCCESS in await w.call(action="update", job_id=job.id, prompt="a new instruction")
    assert (await w.stack.stored(job.id)).prompt == "a new instruction"


async def webhook_receives_the_result_without_a_text_field(w: World) -> None:
    """An address the application has no adapter for gets one generic JSON body, which has no top-level ``text``.

    The Feishu/Lark and WeCom adapters that do send ``text`` are the application's, and their routing is checked in the
    server tests.
    """
    url = "https://hooks.example.com/run"
    job = await w.accepted_job(webhook_url=url, **_DAILY)
    assert (job.delivery.channel, job.delivery.target) == ("webhook", url)
    secure_request = "myrm_agent_harness.core.security.http.secure_fetch.secure_request"
    with patch(secure_request, new_callable=AsyncMock, return_value=SimpleNamespace(status_code=200, text="")) as post:
        await WebhookDelivery().deliver(job, JobResult(success=True, output="the report"))
    assert post.await_args is not None
    payload = json.loads(post.await_args.kwargs["content"])
    assert payload["output"] == "the report" and "text" not in payload
