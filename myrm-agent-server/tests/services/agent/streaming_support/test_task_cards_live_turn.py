"""A kanban task or a scheduled task the model creates in a live turn gets its card in the message.

[INPUT]
- myrm_agent_harness.agent.skill_agent::SkillAgent (POS: the agent a chat turn runs, assembled the way production assembles it)
- myrm_agent_harness.toolkits.kanban / myrm_agent_harness.toolkits.cron (POS: the real ``kanban_add_task`` and ``cron_manage_tool``
  over their in-memory stores)
- app.schemas.streaming::SSEEnvelope (POS: how the stream loop serializes each event before the collector reads it)
- myrm-agent-frontend/src/store/chat/messageStream/handlers/toolEndMessage.ts (POS: the live reducer of the chat store, which reads the same cards by tool name)
- app.services.agent.streaming_support.stream_collector::StreamContentCollector (POS: registers the cards of a message
  from the events of its stream)

[OUTPUT]
Fails when a task the model adds to a board or schedules leaves no card in what the collector saves for the message, when a
call that was refused or that only paused a task still leaves one, when the card points at another task than the one
the call created, or when the client reducer reads a card under a name no tool has.

[POS]
tests/services/agent/streaming_support/test_task_cards_live_turn.py; only the model is scripted: the agent loop, the tool
middleware, the tools and their stores, the stream serialization and the collector are real. The tests that feed the
collector a ``tool_end`` event by hand cannot see whether a live turn ever produces it; this one reads the cards from
the events the turn itself streams. The client reduces the same cards by tool name, so the names it matches must be
the names the tools really have.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import ToolCall, tool_call
from langchain_core.tools import BaseTool
from myrm_agent_harness.agent.background_worker.registry import reset_idle_task_registry_for_tests
from myrm_agent_harness.agent.middlewares._session_context import clear_active_tools_for_tests
from myrm_agent_harness.agent.security.types import PermissionAction, PermissionRule, SecurityConfig
from myrm_agent_harness.agent.skill_agent import SkillAgent, wait_all_background_tasks
from myrm_agent_harness.agent.types import AgentRuntimeConfig
from myrm_agent_harness.backends.skills.local import LocalSkillBackend
from myrm_agent_harness.toolkits.cron import CronConfig, CronManager, CronScheduler
from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.stores import InMemoryCronStore
from myrm_agent_harness.toolkits.cron.types import CronJob, JobResult
from myrm_agent_harness.toolkits.kanban.kanban_agent_tools import create_kanban_tools
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard

from app.schemas.streaming import SSEEnvelope
from app.services.agent.streaming_support.stream_collector import StreamContentCollector

_CHAT_ID = "chat_task_cards_live_turn"
_BOARD_ID = "board-1"
_CLIENT_REDUCER = (
    Path(__file__).resolve().parents[5] / "myrm-agent-frontend/src/store/chat/messageStream/handlers/toolEndMessage.ts"
)


class _ScriptedToolCallLLM(FakeMessagesListChatModel):
    def bind_tools(self, tools: object, **kwargs: object) -> _ScriptedToolCallLLM:
        return self


class _NoDelivery:
    """A delivery that accepts every result and sends nothing."""

    async def deliver(self, job: CronJob, result: JobResult) -> None:
        return None


def _cron_manager(store: InMemoryCronStore) -> CronManager:
    return CronManager(store, CronScheduler(store=store, runners={}, delivery=_NoDelivery(), config=CronConfig()))


@pytest.fixture(autouse=True)
def _each_turn_starts_clean() -> Iterator[None]:
    # The idle-task registry binds to the first storage root and event loop it sees; the tool registry outlives a run.
    reset_idle_task_registry_for_tests()
    yield
    clear_active_tools_for_tests()
    reset_idle_task_registry_for_tests()


async def _live_turn(tmp_path: Path, tools: list[BaseTool], calls: list[ToolCall]) -> dict[str, object]:
    """What the collector saves for a turn in which the model makes ``calls`` one after another and then answers."""
    (tmp_path / "skills").mkdir()
    agent = SkillAgent(
        llm=_ScriptedToolCallLLM(
            responses=[AIMessage(content="", tool_calls=[call]) for call in calls] + [AIMessage(content="finished")]
        ),
        skill_backend=LocalSkillBackend(tmp_path / "skills"),
        tools=tools,
        enable_memory_auto_extraction=False,
        enable_shell_tools=False,
        config=AgentRuntimeConfig(
            security_config=SecurityConfig(ruleset=(PermissionRule("*", "*", PermissionAction.ALLOW),), yolo_mode_enabled=True)
        ),
    )
    context: dict[str, object] = {
        "workspaces_storage_root": str(tmp_path / "workspaces"),
        "session_id": _CHAT_ID,
        "chat_id": _CHAT_ID,
    }
    collector = StreamContentCollector()
    try:
        async for event in agent.run("do it", context=context):
            collector.feed_sse(SSEEnvelope.from_any(event).to_sse_chunk())
        await wait_all_background_tasks()
    finally:
        await agent.close()
    return collector.extra_data or {}


async def test_a_kanban_task_the_model_adds_gets_its_card_and_a_refused_one_gets_none(tmp_path: Path) -> None:
    store = InMemoryKanbanStore()
    await store.save_board(KanbanBoard(board_id=_BOARD_ID, name="Board"))
    add_task = next(tool for tool in create_kanban_tools(store, default_board_id=_BOARD_ID) if tool.name == "kanban_add_task")

    extra_data = await _live_turn(
        tmp_path,
        [add_task],
        [
            tool_call(name=add_task.name, args={"title": "Weekly report"}, id="call-1"),
            tool_call(name=add_task.name, args={"title": "Lost", "board_id": "no-such-board"}, id="call-2"),
        ],
    )

    (task,) = await store.list_tasks(_BOARD_ID)
    assert extra_data.get("kanban_tasks_created") == [{"task_id": task.task_id, "title": "Weekly report", "board_id": _BOARD_ID}]


async def test_a_scheduled_task_the_model_creates_gets_its_card_and_a_refused_add_or_a_pause_leaves_none(tmp_path: Path) -> None:
    store = InMemoryCronStore()
    cron_manage = create_cron_tools(_cron_manager(store), current_model="test-model")[0]
    # A task that already exists: pausing it answers with a success record of its own, which is no card.
    await cron_manage.ainvoke(
        {"action": "add", "prompt": "water the plants", "every_minutes": 60, "name": "existing", "recurring_confirmed": True}
    )
    (existing,) = await store.list_jobs()

    extra_data = await _live_turn(
        tmp_path,
        [cron_manage],
        [
            tool_call(name=cron_manage.name, args={"action": "add"}, id="call-1"),
            tool_call(
                name=cron_manage.name,
                args={"action": "add", "prompt": "say hi", "every_minutes": 30, "name": "greeting", "recurring_confirmed": True},
                id="call-2",
            ),
            tool_call(name=cron_manage.name, args={"action": "pause", "job_id": existing.id}, id="call-3"),
        ],
    )

    (created,) = (job for job in await store.list_jobs() if job.name == "greeting")
    card = cast("dict[str, object]", extra_data.get("cron_job_result"))
    assert card is not None, "the task the model scheduled left no card in the message"
    assert {key: card[key] for key in ("status", "action", "job_id", "name")} == {
        "status": "success",
        "action": "add",
        "job_id": created.id,
        "name": "greeting",
    }


def test_the_client_reads_its_cards_under_names_the_tools_really_have() -> None:
    literals = set(re.findall(r"data\.tool_name === ['\"](\w+)['\"]", _CLIENT_REDUCER.read_text(encoding="utf-8")))
    real_names = {tool.name for tool in create_kanban_tools(InMemoryKanbanStore())}
    real_names |= {tool.name for tool in create_cron_tools(_cron_manager(InMemoryCronStore()))}

    assert literals, "the client reducer no longer matches a tool name; update this test with where it reads cards now"
    assert literals <= real_names, f"the client reads cards under {sorted(literals - real_names)}, which no tool is called"
