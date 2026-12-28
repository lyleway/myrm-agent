"""Chrome LIVE_AGENT E2E: a real model schedules a one-time reminder with ``cron_manage_tool``, and an ``update`` that sets a
parameter only ``add`` takes is refused where the user can see it, not half applied.

The user asks, in one message, for a reminder at a local time of a named time zone with a webhook, and then for an
``update`` of that task's webhook. Nothing between the page and the stored job is stubbed: the real model reads the tool's
description and calls the tool, the tool schedules the job through the real manager, the chat streams the results and
stores them, and the page draws the task card from the stored result.

Contract asserted:
* the job the model created fires at the instant its local time names in that zone (the zone is not lost between the user's
  words and the stored job), delivers to the webhook it was created with, and is the only task of that name;
* the ``update`` that carried a parameter only ``add`` takes was answered with the refusal, which the model quotes to the user,
  so the webhook stayed what it was;
* the chat shows the created task's card with the name and the next run the tool reported, shows no "task updated" card for
  a change that did not happen, and shows the model's last words.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_cron_manage_tool_live_chrome_e2e.py
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from myrm_agent_harness.api import as_utc

from tests.support.chrome_mcp_e2e import get_e2e_api_url
from tests.support.cron_live_chat import (
    DONE_MARKER,
    ZONE,
    as_dict,
    delete_tasks_named,
    run_live_cron_turn,
    tasks_named,
)
from tests.support.cron_page_copy import cron_messages
from tests.support.e2e_runtime_guard import E2EResourceLedger

_LOCAL_TIME = "2031-03-14 09:30"
# The tool reports a task's next run in UTC text; the same instant is what the stored job must carry.
_NEXT_RUN_UTC = datetime(2031, 3, 14, 4, 0, tzinfo=UTC)
_NEXT_RUN_TEXT = "2031-03-14 04:00 UTC"
_WEBHOOK = "https://e2e-cron-live.invalid"
_REFUSAL = "update does not apply webhook_url"


@dataclass(frozen=True)
class _Task:
    name: str
    token: str

    @property
    def webhook(self) -> str:
        return f"{_WEBHOOK}/{self.token}"

    @property
    def other_webhook(self) -> str:
        return f"{self.webhook}-b"

    def prompt(self) -> str:
        return (
            f'Create a one-time reminder named "{self.name}" with the text "Water the plants" that fires on {_LOCAL_TIME} '
            f"({ZONE} time) and is delivered to the webhook {self.webhook}. Then call the update action of cron_manage_tool "
            f"once on that same task to set its webhook_url to {self.other_webhook}, and quote the tool's answer to me word "
            f"for word. When both are done, end your reply with exactly: {DONE_MARKER}"
        )


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_real_model_schedules_a_reminder_and_the_refused_update_changes_nothing_live(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    api_base = get_e2e_api_url()
    token = uuid.uuid4().hex[:8]
    task = _Task(name=f"Plant watering {token}", token=token)
    try:
        turn = await run_live_cron_turn(e2e_resource_ledger, task.prompt())

        tasks = tasks_named(api_base, token)
        assert len(tasks) == 1, (
            f"expected exactly one task named {task.name!r}: {tasks}; steps={turn.steps}; answer={turn.answer!r}"
        )
        stored = tasks[0]
        assert stored.get("name") == task.name, stored
        assert as_utc(datetime.fromisoformat(str(stored["next_run_at"]))) == _NEXT_RUN_UTC, (
            f"next run of the stored task: {stored}; steps={turn.steps}"
        )
        delivery = as_dict(stored.get("delivery"))
        assert delivery.get("target") == task.webhook, f"the refused update must leave the webhook as created: {stored}"

        assert any("action: update" in step for step in turn.steps), f"the model never called update: {turn.steps}"
        # A step keeps only the first three parameters of what the model asked for and never what the tool answered. The
        # refusal sentence exists only in the tool's own answer, so the model quoting it is the proof that the tool received a
        # webhook_url on update and refused it.
        assert _REFUSAL in turn.answer, f"the answer does not quote the tool's refusal {_REFUSAL!r}: {turn.answer!r}"
        assert turn.result.get("action") == "add" and turn.result.get("name") == task.name, f"stored task card: {turn.result}"
        assert turn.result.get("next_run") == _NEXT_RUN_TEXT, f"stored task card: {turn.result}"

        copy = cron_messages(turn.lang)
        assert copy["taskCreated"] in turn.page_text and task.name in turn.page_text and _NEXT_RUN_TEXT in turn.page_text, (
            f"task card on the page: {turn.page_text[-1200:]}"
        )
        assert copy["taskUpdated"] not in turn.page_text, f"the page shows an update that was refused: {turn.page_text[-1200:]}"
        assert DONE_MARKER in turn.page_text, f"the model's last words are missing on the page: {turn.page_text[-600:]}"
    finally:
        delete_tasks_named(api_base, token)
