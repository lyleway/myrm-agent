"""The examples ``kanban_block`` gives a model for ``until`` never name a calendar date.

A date written into an example is a future time the day it is written and a past one soon after, and a model copies it.
The description spells the format, and the reply to an unreadable ``until`` carries a time a day ahead taken from the
clock.

[INPUT]
- toolkits.kanban.kanban_agent_tools::_parse_until, _until_example, create_kanban_tools (POS: the tool and the reading of its ``until``)
- toolkits.kanban.stores::InMemoryKanbanStore (POS: the store a worker tool writes to)

[OUTPUT]
- tests: no calendar date in the description, and an unreadable ``until`` answered with a future time the tool itself reads

[POS]
Keeps the worker tool's time examples from going stale; the cron tool's counterpart is ``tests/support/cron_tool_claims.py``.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.kanban.kanban_agent_tools import _parse_until, _until_example, create_kanban_tools
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask, TaskStatus

_CALENDAR_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@pytest.fixture
async def block_tool() -> BaseTool:
    store = InMemoryKanbanStore()
    await store.save_board(KanbanBoard(board_id="b1", name="Board"))
    await store.save_task(KanbanTask(task_id="t1", board_id="b1", title="Task", status=TaskStatus.RUNNING))
    tools = create_kanban_tools(store, mode="worker", current_task_id="t1", agent_id="a1")
    return next(tool for tool in tools if tool.name == "kanban_block")


def test_the_description_names_no_calendar_date(block_tool: BaseTool) -> None:
    assert _CALENDAR_DATE.findall(block_tool.description) == []
    assert "YYYY-MM-DDTHH:MM:SSZ" in block_tool.description


def test_the_example_is_a_time_a_day_ahead_that_the_tool_reads() -> None:
    before = datetime.now(UTC)

    parsed = _parse_until(_until_example())

    assert parsed is not None
    assert before + timedelta(hours=23, minutes=59) < parsed < before + timedelta(days=1, minutes=1)


def test_an_until_with_no_utc_form_is_unreadable() -> None:
    assert _parse_until("9999-12-31T23:59:59-08:00") is None


async def test_an_unreadable_until_is_answered_with_an_example_the_tool_reads(block_tool: BaseTool) -> None:
    reply = json.loads(await block_tool.ainvoke({"reason": "waiting", "until": "next tuesday"}))

    (example,) = re.findall(r"e\.g\. '(\d{4}-\d{2}-\d{2}T[^']+)'", reply["error"])
    parsed = _parse_until(example)
    assert parsed is not None and parsed > datetime.now(UTC)
