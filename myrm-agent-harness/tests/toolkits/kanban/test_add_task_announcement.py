"""``kanban_add_task`` tells the chat stream every reply it gives, and no other kanban tool announces anything.

[INPUT]
- myrm_agent_harness.toolkits.kanban._orchestrator_tools::build_orchestrator_tools (POS: the orchestrator's kanban tools)
- myrm_agent_harness.toolkits.kanban.stores::InMemoryKanbanStore (POS: the store the tools work on)
- myrm_agent_harness.utils.runtime.progress_sink::set_tool_progress_sink (POS: the channel through which a running tool reaches the stream)

[OUTPUT]
Fails when a reply of ``kanban_add_task`` (an added task, an existing one, a refusal) is not announced as the ``tool_end``
of the tool with the text the model reads, when another kanban tool announces something, or when a call outside a chat
stream behaves differently from before.

[POS]
tests/toolkits/kanban/test_add_task_announcement.py; the stream carries a tool call's arguments and never its result, so
the message's task card (an added task) and the error mark on its step (a refused one) are read from this announcement.
The tool runs over the real in-memory store.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.kanban._orchestrator_tools import build_orchestrator_tools
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard
from myrm_agent_harness.utils.runtime.progress_sink import set_tool_progress_sink

_BOARD_ID = "b_announce"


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
async def store() -> InMemoryKanbanStore:
    kanban = InMemoryKanbanStore()
    await kanban.save_board(KanbanBoard(board_id=_BOARD_ID, name="Announce Board"))
    return kanban


def _tool(store: InMemoryKanbanStore, name: str, *, default_board_id: str | None = _BOARD_ID) -> BaseTool:
    tools = build_orchestrator_tools(store, None, default_board_id=default_board_id)
    return next(tool for tool in tools if tool.name == name)


def _announced(stream: _Stream, reply: str) -> bool:
    return stream.events == [{"type": "tool_end", "tool_name": "kanban_add_task", "result": reply}]


async def test_an_added_task_is_announced_with_the_reply_the_model_reads(
    store: InMemoryKanbanStore, stream: _Stream
) -> None:
    reply = await _tool(store, "kanban_add_task").ainvoke({"title": "Weekly report"})

    assert json.loads(reply)["status"] == "added"
    assert _announced(stream, reply)


async def test_a_task_that_already_exists_is_announced_as_such(store: InMemoryKanbanStore, stream: _Stream) -> None:
    add = _tool(store, "kanban_add_task")
    await add.ainvoke({"title": "Weekly report", "idempotency_key": "weekly"})
    stream.events.clear()

    reply = await add.ainvoke({"title": "Weekly report", "idempotency_key": "weekly"})

    assert json.loads(reply)["status"] == "already_exists"
    assert _announced(stream, reply)


@pytest.mark.parametrize(
    ("arguments", "default_board_id", "refusal"),
    [
        pytest.param(
            {"title": "Lost", "board_id": "no-such-board"},
            _BOARD_ID,
            "Board no-such-board not found",
            id="unknown-board",
        ),
        pytest.param({"title": ""}, _BOARD_ID, "title is required", id="no-title"),
        pytest.param({"title": "Lost"}, None, "board_id is required", id="no-board"),
    ],
)
async def test_a_refused_task_is_announced_with_its_refusal(
    store: InMemoryKanbanStore, stream: _Stream, arguments: dict[str, str], default_board_id: str | None, refusal: str
) -> None:
    reply = await _tool(store, "kanban_add_task", default_board_id=default_board_id).ainvoke(arguments)

    assert json.loads(reply) == {"error": refusal}
    assert _announced(stream, reply)


async def test_listing_the_tasks_announces_nothing(store: InMemoryKanbanStore, stream: _Stream) -> None:
    await _tool(store, "kanban_add_task").ainvoke({"title": "Weekly report"})
    stream.events.clear()

    await _tool(store, "kanban_list_tasks").ainvoke({})

    assert stream.events == []


async def test_a_call_outside_a_chat_stream_replies_the_same_and_announces_nothing(store: InMemoryKanbanStore) -> None:
    set_tool_progress_sink(None)

    reply = await _tool(store, "kanban_add_task").ainvoke({"title": "Weekly report"})

    assert json.loads(reply)["status"] == "added"
