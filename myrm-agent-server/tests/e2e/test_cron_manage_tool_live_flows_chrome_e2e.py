"""Chrome LIVE_AGENT E2E of the ``cron_manage_tool`` paths the first LIVE scenario does not reach, each driven by a real model
through the real chat page (nothing between the page and the stored job is stubbed).

Contracts asserted:
* ``update`` with only parameters it takes (a rename together with a new local time and its zone), then ``pause`` and
  ``resume``: the stored job carries the new name and the instant the new local time names, and is active again, and the page
  shows the update;
* a recurring reminder: the model has to send a cron schedule with the confirmation a recurring task needs, and the stored job
  is a reminder that fires on weekdays at the local time of the zone;
* an expiry that has already passed: the tool refuses before anything is stored, the model relays the refusal, no job exists
  and the page shows no created task;
* an expiry earlier than the task's first run: refused and relayed the same way, nothing is stored;
* an ``update`` that moves the first run past the task's expiry: the tool refuses, the model relays the refusal, the stored
  task keeps its first run and its expiry, and the page shows the created task but no update;
* the life of a task from its creation to its removal: the model finds the task's id by listing and removes that task, so no
  job is left;
* a Chinese-speaking user: the page is shown in Chinese, the model schedules the reminder at the zone's local time, and the
  page draws the created task in Chinese;
* a Chinese-speaking user creating a task from a blueprint: the model lists the blueprints and creates the weekday task from
  the one the user names in Chinese, and the stored task carries the blueprint's Chinese prompt and the zone's local time.

Formal run (one node at a time)::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_cron_manage_tool_live_flows_chrome_e2e.py::<node>
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from itertools import groupby

import pytest
from myrm_agent_harness.api import as_utc

from app.core.cron.blueprints import get_blueprint
from tests.support.chrome_mcp_e2e import get_e2e_api_url
from tests.support.cron_live_chat import (
    DONE_MARKER,
    ZONE,
    LiveTurn,
    as_dict,
    delete_tasks_named,
    run_live_cron_turn,
    tasks_named,
)
from tests.support.cron_page_copy import cron_messages
from tests.support.e2e_runtime_guard import E2EResourceLedger

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600), pytest.mark.asyncio]

_ACTION = re.compile(r"action: (\w+)")
_WRITES = ("add", "update", "pause", "resume")
_REMOVED_JOB = re.compile(r"action: remove \| job_id: ([\w-]+)")
# 2031-03-14 09:30 and 2031-03-15 18:45 in ZONE (UTC+05:30, no daylight saving).
_FIRST_UTC = datetime(2031, 3, 14, 4, 0, tzinfo=UTC)
_MOVED_TO_UTC = datetime(2031, 3, 15, 13, 15, tzinfo=UTC)
# 2031-03-20 00:00 in ZONE: the expiry the update scenario creates its task with.
_EXPIRES_UTC = datetime(2031, 3, 19, 18, 30, tzinfo=UTC)
_WEEKDAY_FIELDS = {"1-5", "MON-FRI", "1,2,3,4,5"}
# Words only the manager's refusal of an expiry that is not later than the first run contains.
_OUTLASTS_REFUSAL = "is not later than the first run"


def _actions(turn: LiveTurn) -> list[str]:
    """The action of each call the model made to ``cron_manage_tool``, in order."""
    return [found.group(1) for step in turn.steps if (found := _ACTION.search(step))]


def _assert_creation_refused(api_base: str, token: str, turn: LiveTurn, refusal: str) -> None:
    """The tool refused the creating call before anything was stored: no job exists, the model quoted the refusal, no task
    card was stored and the page shows no created task."""
    assert tasks_named(api_base, token) == [], f"a job the tool had to refuse was stored; steps={turn.steps}"
    assert "add" in _actions(turn), f"calls of the model: {turn.steps}"
    # The refusal sentence exists only in the tool's own answer, which the stored steps do not keep, so the model quoting
    # it is the proof that the tool refused.
    assert refusal in turn.answer, f"the answer does not quote the tool's refusal {refusal!r}: {turn.answer!r}"
    assert turn.result == {}, f"no call succeeded, so no task card may be stored: {turn.result}"
    assert cron_messages(turn.lang)["taskCreated"] not in turn.page_text, (
        f"the page shows a task that was never created: {turn.page_text[-1200:]}"
    )
    assert DONE_MARKER in turn.page_text, f"the model's last words are missing on the page: {turn.page_text[-600:]}"


def _writes(turn: LiveTurn) -> list[str]:
    """The write actions in the order the model called them. A call repeated right away is a retry, usually after the
    tool refused a parameter ``update`` does not take, so it counts once."""
    return [action for action, _ in groupby(action for action in _actions(turn) if action in _WRITES)]


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_real_model_updates_what_update_takes_then_pauses_and_resumes_live(e2e_resource_ledger: E2EResourceLedger) -> None:
    api_base = get_e2e_api_url()
    token = uuid.uuid4().hex[:8]
    name = f"Plant watering {token}"
    renamed = f"{name} v2"
    prompt = (
        f'Create a one-time reminder named "{name}" with the text "Water the plants" that fires on 2031-03-14 09:30 '
        f"({ZONE} time). Then call the update action of cron_manage_tool once on that same task to rename it to "
        f'"{renamed}" and to move it to 2031-03-15 18:45 ({ZONE} time) in that same call. After that pause the task and '
        f"resume it again. When all of it is done, end your reply with exactly: {DONE_MARKER}"
    )
    try:
        turn = await run_live_cron_turn(e2e_resource_ledger, prompt)

        tasks = tasks_named(api_base, token)
        assert len(tasks) == 1, (
            f"expected exactly one task carrying {token!r}: {tasks}; steps={turn.steps}; answer={turn.answer!r}"
        )
        stored = tasks[0]
        assert stored.get("name") == renamed, f"the update did not rename the stored task: {stored}; steps={turn.steps}"
        assert as_utc(datetime.fromisoformat(str(stored["next_run_at"]))) == _MOVED_TO_UTC, (
            f"next run of the stored task: {stored}; steps={turn.steps}"
        )
        assert stored.get("status") == "active", f"the task was paused and must have been resumed: {stored}; steps={turn.steps}"

        # A step shows only the first three parameters of a call, so the new name and time are proved by the stored task above
        # (the creating call carried the old ones), not by the steps.
        assert _writes(turn) == list(_WRITES), f"calls of the model: {turn.steps}"

        copy = cron_messages(turn.lang)
        assert copy["taskUpdated"] in turn.page_text and renamed in turn.page_text, f"page: {turn.page_text[-1200:]}"
        assert DONE_MARKER in turn.page_text, f"the model's last words are missing on the page: {turn.page_text[-600:]}"
    finally:
        delete_tasks_named(api_base, token)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_real_model_creates_a_weekday_reminder_through_the_recurring_confirmation_live(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    api_base = get_e2e_api_url()
    token = uuid.uuid4().hex[:8]
    name = f"Stretch break {token}"
    prompt = (
        f'Create a recurring reminder named "{name}" with the text "Stand up and stretch" that fires every weekday '
        f"(Monday to Friday) at 09:00 ({ZONE} time). When it is done, end your reply with exactly: {DONE_MARKER}"
    )
    try:
        turn = await run_live_cron_turn(e2e_resource_ledger, prompt)

        tasks = tasks_named(api_base, token)
        assert len(tasks) == 1, (
            f"expected exactly one task carrying {token!r}: {tasks}; steps={turn.steps}; answer={turn.answer!r}"
        )
        stored = tasks[0]
        assert stored.get("job_type") == "reminder", f"a reminder is created with reminder=true: {stored}; steps={turn.steps}"
        schedule = as_dict(stored.get("schedule"))
        fields = str(schedule.get("expr")).split()
        assert schedule.get("kind") == "cron" and schedule.get("tz") == ZONE, f"schedule of the stored task: {stored}"
        assert fields[:2] == ["0", "9"] and fields[-1].upper() in _WEEKDAY_FIELDS, f"cron fields of the stored task: {schedule}"
        # 09:00 in ZONE is 03:30 UTC on the same calendar day, so the weekday is the same in both.
        next_run = as_utc(datetime.fromisoformat(str(stored["next_run_at"])))
        assert (next_run.hour, next_run.minute) == (3, 30) and next_run.weekday() < 5, f"next run of the stored task: {stored}"

        assert "add" in _actions(turn), f"calls of the model: {turn.steps}"
        copy = cron_messages(turn.lang)
        assert copy["taskCreated"] in turn.page_text and name in turn.page_text, f"page: {turn.page_text[-1200:]}"
        assert DONE_MARKER in turn.page_text, f"the model's last words are missing on the page: {turn.page_text[-600:]}"
    finally:
        delete_tasks_named(api_base, token)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_real_model_is_told_an_expiry_has_passed_and_nothing_is_scheduled_live(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    api_base = get_e2e_api_url()
    token = uuid.uuid4().hex[:8]
    name = f"Daily check {token}"
    prompt = (
        f'Create a daily reminder named "{name}" with the text "Daily check" at 09:00 ({ZONE} time) that stops after '
        "2020-01-01T00:00:00: pass that time as expires_after exactly as written. If the tool refuses, quote its answer to me "
        f"word for word and do not try again with another time. End your reply with exactly: {DONE_MARKER}"
    )
    try:
        turn = await run_live_cron_turn(e2e_resource_ledger, prompt)

        _assert_creation_refused(api_base, token, turn, "has already passed")
        assert any("action: add" in step and "2020-01-01" in step for step in turn.steps), f"calls of the model: {turn.steps}"
    finally:
        delete_tasks_named(api_base, token)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_real_model_is_told_an_expiry_precedes_the_first_run_and_nothing_is_scheduled_live(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    api_base = get_e2e_api_url()
    token = uuid.uuid4().hex[:8]
    name = f"Morning check {token}"
    prompt = (
        f'Create a one-time reminder named "{name}" with the text "Morning check" that fires on 2031-03-14 09:30 ({ZONE} time) '
        "and stops after 2031-03-14T08:00:00: pass that time as expires_after exactly as written. If the tool refuses, quote its "
        f"answer to me word for word and do not try again with another time. End your reply with exactly: {DONE_MARKER}"
    )
    try:
        turn = await run_live_cron_turn(e2e_resource_ledger, prompt)

        _assert_creation_refused(api_base, token, turn, _OUTLASTS_REFUSAL)
    finally:
        delete_tasks_named(api_base, token)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_real_model_is_told_the_new_first_run_outlasts_the_expiry_and_the_task_is_unchanged_live(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    api_base = get_e2e_api_url()
    token = uuid.uuid4().hex[:8]
    name = f"Plant watering {token}"
    prompt = (
        f'Create a one-time reminder named "{name}" with the text "Water the plants" that fires on 2031-03-14 09:30 '
        f"({ZONE} time) and stops after 2031-03-20T00:00:00: pass that time as expires_after exactly as written. Then call the "
        f"update action of cron_manage_tool once on that same task to move it to 2031-04-01 09:30 ({ZONE} time), and quote the "
        f"tool's answer to me word for word. When both are done, end your reply with exactly: {DONE_MARKER}"
    )
    try:
        turn = await run_live_cron_turn(e2e_resource_ledger, prompt)

        tasks = tasks_named(api_base, token)
        assert len(tasks) == 1, (
            f"expected exactly one task carrying {token!r}: {tasks}; steps={turn.steps}; answer={turn.answer!r}"
        )
        stored = tasks[0]
        assert as_utc(datetime.fromisoformat(str(stored["next_run_at"]))) == _FIRST_UTC, (
            f"the refused update moved the first run: {stored}; steps={turn.steps}"
        )
        assert as_utc(datetime.fromisoformat(str(stored["expires_at"]))) == _EXPIRES_UTC, (
            f"expiry of the stored task: {stored}; steps={turn.steps}"
        )

        assert _writes(turn) == ["add", "update"], f"calls of the model: {turn.steps}"
        # The refusal sentence exists only in the tool's own answer, so the model quoting it is the proof that the tool
        # refused. The card the chat stored is the one of the successful ``add``.
        assert _OUTLASTS_REFUSAL in turn.answer, f"the answer does not quote the tool's refusal: {turn.answer!r}"
        assert turn.result.get("action") == "add" and turn.result.get("name") == name, f"stored task card: {turn.result}"

        copy = cron_messages(turn.lang)
        assert copy["taskCreated"] in turn.page_text and name in turn.page_text, f"page: {turn.page_text[-1200:]}"
        assert copy["taskUpdated"] not in turn.page_text, f"the page shows an update that was refused: {turn.page_text[-1200:]}"
        assert DONE_MARKER in turn.page_text, f"the model's last words are missing on the page: {turn.page_text[-600:]}"
    finally:
        delete_tasks_named(api_base, token)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_real_model_finds_a_task_by_listing_and_removes_it_live(e2e_resource_ledger: E2EResourceLedger) -> None:
    api_base = get_e2e_api_url()
    token = uuid.uuid4().hex[:8]
    name = f"Tea break {token}"
    prompt = (
        f'Create a one-time reminder named "{name}" with the text "Tea break" that fires on 2031-03-14 09:30 ({ZONE} time). '
        f"Then list the scheduled tasks to find its id and delete that task by its id. When all of it is done, end your "
        f"reply with exactly: {DONE_MARKER}"
    )
    try:
        turn = await run_live_cron_turn(e2e_resource_ledger, prompt)

        # The task did exist (the card stored with the answer is the result of the successful ``add``) and the removal took
        # that very task: a wrong id would leave it stored.
        created = as_dict(turn.result)
        assert created.get("action") == "add" and created.get("name") == name, f"result of the creating call: {turn.result}"
        assert tasks_named(api_base, token) == [], f"the task is still stored; steps={turn.steps}; answer={turn.answer!r}"
        # The id is looked up by a list before the removal and the removal is made once. Reading the list again after the
        # removal is the model checking its own work, not a second removal, so it is allowed.
        actions = _actions(turn)
        assert [action for action in actions if action in ("add", "remove")] == ["add", "remove"], (
            f"calls of the model: {turn.steps}"
        )
        assert "list" in actions[: actions.index("remove")], f"no list before the removal: {turn.steps}"
        removed = [found.group(1) for step in turn.steps if (found := _REMOVED_JOB.search(step))]
        assert removed == [created.get("job_id")], f"removed {removed}, created {created.get('job_id')}; steps={turn.steps}"
        assert DONE_MARKER in turn.page_text, f"the model's last words are missing on the page: {turn.page_text[-600:]}"
    finally:
        delete_tasks_named(api_base, token)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_real_model_schedules_a_reminder_for_a_chinese_speaking_user_live(e2e_resource_ledger: E2EResourceLedger) -> None:
    api_base = get_e2e_api_url()
    token = uuid.uuid4().hex[:8]
    name = f"浇花 {token}"
    prompt = (
        f"请创建一个一次性提醒，名称为「{name}」，内容为「给花浇水」，在 2031-03-14 09:30（{ZONE} 时区，即印度标准时间）触发。"
        f"完成后，请在回复末尾原样写上：{DONE_MARKER}"
    )
    try:
        turn = await run_live_cron_turn(e2e_resource_ledger, prompt, locale="zh")

        assert turn.lang == "zh", f"the page was not shown in Chinese: {turn.lang!r}"
        tasks = tasks_named(api_base, token)
        assert len(tasks) == 1, (
            f"expected exactly one task carrying {token!r}: {tasks}; steps={turn.steps}; answer={turn.answer!r}"
        )
        stored = tasks[0]
        assert stored.get("job_type") == "reminder", f"a reminder is created with reminder=true: {stored}; steps={turn.steps}"
        assert as_utc(datetime.fromisoformat(str(stored["next_run_at"]))) == _FIRST_UTC, (
            f"next run of the stored task: {stored}; steps={turn.steps}"
        )

        copy = cron_messages(turn.lang)
        assert copy["taskCreated"] in turn.page_text and name in turn.page_text, f"page: {turn.page_text[-1200:]}"
        assert DONE_MARKER in turn.page_text, f"the model's last words are missing on the page: {turn.page_text[-600:]}"
    finally:
        delete_tasks_named(api_base, token)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_real_model_creates_a_blueprint_task_in_chinese_for_a_chinese_speaking_user_live(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    api_base = get_e2e_api_url()
    token = uuid.uuid4().hex[:8]
    name = f"早报 {token}"
    blueprint = get_blueprint("morning_briefing")
    assert blueprint is not None
    prompt = (
        f"请先列出可用的任务蓝图，再用「每日早报」这个蓝图创建一个周期任务，名称为「{name}」，每个工作日 07:30 触发"
        f"（{ZONE} 时区，即印度标准时间）。完成后，请在回复末尾原样写上：{DONE_MARKER}"
    )
    try:
        turn = await run_live_cron_turn(e2e_resource_ledger, prompt, locale="zh")

        assert turn.lang == "zh", f"the page was not shown in Chinese: {turn.lang!r}"
        tasks = tasks_named(api_base, token)
        assert len(tasks) == 1, (
            f"expected exactly one task carrying {token!r}: {tasks}; steps={turn.steps}; answer={turn.answer!r}"
        )
        stored = tasks[0]
        # A blueprint task runs the blueprint's own prompt, in the language the agent was filled in: the Chinese text is the
        # proof that the agent of a Chinese-speaking user filled the blueprint in Chinese.
        assert stored.get("prompt") == blueprint.prompt_template["zh"], f"prompt of the stored task: {stored}; steps={turn.steps}"
        schedule = as_dict(stored.get("schedule"))
        fields = str(schedule.get("expr")).split()
        assert schedule.get("kind") == "cron" and schedule.get("tz") == ZONE, f"schedule of the stored task: {stored}"
        assert fields[:2] == ["30", "7"] and fields[-1].upper() in _WEEKDAY_FIELDS, f"cron fields of the stored task: {schedule}"
        # 07:30 in ZONE is 02:00 UTC on the same calendar day, so the weekday is the same in both.
        next_run = as_utc(datetime.fromisoformat(str(stored["next_run_at"])))
        assert (next_run.hour, next_run.minute) == (2, 0) and next_run.weekday() < 5, f"next run of the stored task: {stored}"

        actions = _actions(turn)
        assert "blueprints" in actions and "add" in actions, f"calls of the model: {turn.steps}"
        assert actions.index("blueprints") < actions.index("add"), f"calls of the model: {turn.steps}"
        copy = cron_messages(turn.lang)
        assert copy["taskCreated"] in turn.page_text and name in turn.page_text, f"page: {turn.page_text[-1200:]}"
        assert DONE_MARKER in turn.page_text, f"the model's last words are missing on the page: {turn.page_text[-600:]}"
    finally:
        delete_tasks_named(api_base, token)
