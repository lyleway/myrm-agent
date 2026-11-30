"""``cron_manage_tool`` tells the chat stream what it answered when a task was added or updated, and for no other action.

[INPUT]
- myrm_agent_harness.toolkits.cron.cron_agent_tools::create_cron_tools, enter_cron_execution_context, exit_cron_execution_context (POS: the cron tool and its in-cron-job guard)
- tests.support.cron_manager_stack::make_manager_stack (POS: a real manager over the in-memory store)
- myrm_agent_harness.utils.runtime.progress_sink::set_tool_progress_sink (POS: the channel through which a running tool reaches the stream)

[OUTPUT]
Fails when the reply of an added or updated task is not announced as the ``tool_end`` of ``cron_manage_tool`` with the text
the model reads, when pausing, resuming, listing, removing or a call refused inside a cron job announces something, or when
a call outside a chat stream behaves differently from before.

[POS]
tests/toolkits/cron/test_cron_manage_tool_announcement.py; the stream carries a tool call's arguments and never its result,
so the message's scheduled-task card is read from this announcement. The card shows the record of the task that was just
added or updated: a pause or a resume answers with a success record of its own, which has no schedule to show and would
render as a half-empty card, so both stay quiet.
The tool runs over the real manager and the in-memory store.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import pytest

from myrm_agent_harness.toolkits.cron.cron_agent_tools import (
    create_cron_tools,
    enter_cron_execution_context,
    exit_cron_execution_context,
)
from myrm_agent_harness.toolkits.cron.types import Schedule, ScheduleKind
from myrm_agent_harness.utils.runtime.progress_sink import set_tool_progress_sink
from tests.support.cron_manager_stack import ManagerStack, make_manager_stack


class _Stream:
    """The channel of a running chat stream: it records what a tool pushes into it."""

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    async def emit(self, event: dict[str, object]) -> None:
        self.events.append(event)


@pytest.fixture
async def stream() -> AsyncIterator[_Stream]:
    channel = _Stream()
    set_tool_progress_sink(channel)
    yield channel
    set_tool_progress_sink(None)


@pytest.fixture
def stack() -> ManagerStack:
    return make_manager_stack()


async def _call(stack: ManagerStack, **arguments: object) -> str:
    cron_manage = create_cron_tools(stack.manager, current_model="m", chat_id="c")[0]
    return str(await cron_manage.ainvoke(arguments))


def _announced(stream: _Stream, reply: str) -> bool:
    return stream.events == [{"type": "tool_end", "tool_name": "cron_manage_tool", "result": reply}]


async def test_an_added_task_is_announced_with_the_reply_the_model_reads(stack: ManagerStack, stream: _Stream) -> None:
    reply = await _call(
        stack, action="add", prompt="say hi", every_minutes=30, name="greeting", recurring_confirmed=True
    )

    assert json.loads(reply)["action"] == "add"
    assert _announced(stream, reply)


async def test_an_updated_task_is_announced_with_the_reply_the_model_reads(
    stack: ManagerStack, stream: _Stream
) -> None:
    job = await stack.create("report", Schedule(kind=ScheduleKind.CRON, expr="0 9 * * *"))

    reply = await _call(stack, action="update", job_id=job.id, every_minutes=30, recurring_confirmed=True)

    assert json.loads(reply)["action"] == "update"
    assert _announced(stream, reply)


@pytest.mark.parametrize("action", ["pause", "resume"])
async def test_pausing_or_resuming_a_task_announces_nothing_although_it_answers_with_a_success_record(
    stack: ManagerStack, stream: _Stream, action: str
) -> None:
    job = await stack.create("report", Schedule(kind=ScheduleKind.CRON, expr="0 9 * * *"))
    if action == "resume":
        await stack.manager.pause_job(job.id)

    reply = await _call(stack, action=action, job_id=job.id)

    assert json.loads(reply)["action"] == action
    assert stream.events == []


@pytest.mark.parametrize("action", ["list", "remove"])
async def test_the_other_actions_announce_nothing(stack: ManagerStack, stream: _Stream, action: str) -> None:
    job = await stack.create("report", Schedule(kind=ScheduleKind.CRON, expr="0 9 * * *"))

    await _call(stack, action=action, job_id=job.id)

    assert stream.events == []


async def test_a_call_refused_inside_a_cron_job_announces_nothing(stack: ManagerStack, stream: _Stream) -> None:
    token = enter_cron_execution_context()
    try:
        reply = await _call(stack, action="add", prompt="say hi", every_minutes=30, recurring_confirmed=True)
    finally:
        exit_cron_execution_context(token)

    assert reply.startswith("Error: cannot create or modify scheduled tasks")
    assert stream.events == []


async def test_a_call_outside_a_chat_stream_replies_the_same_and_announces_nothing(stack: ManagerStack) -> None:
    set_tool_progress_sink(None)

    reply = await _call(
        stack, action="add", prompt="say hi", every_minutes=30, name="greeting", recurring_confirmed=True
    )

    assert json.loads(reply)["status"] == "success"
