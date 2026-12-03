"""What the run after a stop for approval is shown: the thread the first run left, and a context that says why it stopped.

[INPUT]
- app.services.kanban.task_runner.agent_run::execute_agent (POS: the worker agent assembly and stream drain of one task)
- myrm_agent_harness.toolkits.kanban.context_builder::build_task_context (POS: the text a worker is handed for its task)
- myrm_agent_harness.toolkits.kanban.dispatcher::KanbanDispatcher (POS: records the blocked outcome of a run)

[OUTPUT]
Pins what a user who allows the command and moves a blocked task back to ready gets from its second run. The run is the
production factory, builder and stream pipeline with a scripted model, and the two runs of one task share the checkpointer
as they do in production: the second run's model is shown the first run's query, the steps that ran, the call it stopped
on (with a result that says the call was cut off) and then its own query. The text a worker is handed carries the reason
the first run stopped, and no account of what it did: a blocked run records an error and no summary, so the steps reach
the second run through the thread only.

[POS]
tests/services/kanban/test_task_runner_continue_after_block.py
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from myrm_agent_harness.toolkits.kanban.context_builder import build_task_context
from myrm_agent_harness.toolkits.kanban.dispatcher import KanbanDispatcher
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import (
    BlockKind,
    KanbanBoard,
    KanbanTask,
    TaskExecutionResult,
    TaskStatus,
)

from app.core.channel_bridge.persistent_background import INHERIT_APPROVAL_POLICY_KEY
from app.platform_utils import _reset_checkpointer_for_testing, set_checkpointer
from app.services.kanban.task_runner.outcomes import APPROVAL_NEEDED_BLOCK_REASON
from tests.support.kanban_worker_run import ScriptedModel, run_worker

_FIRST_QUERY = "Check that the status page of the server answers."
_SECOND_QUERY = "The command is allowed now: carry on."
_DONE_STEP = {"reason": "Say that the first step is done.", "command": "echo first-step-done"}
_ASKING_CALL = {
    "reason": "Check that the status page of the server answers.",
    "command": "curl -sS http://127.0.0.1:9/handed-over",
}
_SAVED_TO_ASK: dict[str, object] = {"yoloModeEnabled": False}
_SAVED_ALLOWING: dict[str, object] = {"yoloModeEnabled": True}


@pytest.fixture
def _production_pipeline() -> Iterator[None]:
    set_checkpointer(InMemorySaver())
    yield
    _reset_checkpointer_for_testing()


def _call(name: str, args: dict[str, str], call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def _task() -> KanbanTask:
    return KanbanTask(task_id="t1", board_id="board-1", title="Look into it.", metadata={INHERIT_APPROVAL_POLICY_KEY: True})


def _text(message: BaseMessage) -> str:
    return message.content if isinstance(message.content, str) else str(message.content)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_production_pipeline")
async def test_the_run_after_a_stop_for_approval_is_shown_what_the_first_run_did_and_where_it_stopped(tmp_path: Path) -> None:
    first_model = ScriptedModel(
        responses=[_call("bash_code_execute_tool", _DONE_STEP, "call-1"), _call("bash_code_execute_tool", _ASKING_CALL, "call-2")]
    )
    first = await run_worker(_task(), first_model, tmp_path, saved_security=_SAVED_TO_ASK, query=_FIRST_QUERY)
    assert first.acc.unanswered_request_reason == APPROVAL_NEEDED_BLOCK_REASON, "the first run did not stop for the approval"

    second_model = ScriptedModel(responses=[AIMessage(content="finished")])
    second = await run_worker(_task(), second_model, tmp_path, saved_security=_SAVED_ALLOWING, query=_SECOND_QUERY)
    assert second.acc.unanswered_request_reason is None, "the second run stopped again although the user allowed the command"
    assert second.acc.answer.text.strip() == "finished"

    shown = second_model.calls[0]
    queries = [_text(message) for message in shown if isinstance(message, HumanMessage)]
    assert _FIRST_QUERY in queries[0] and _SECOND_QUERY in queries[-1], f"the queries are not shown in order: {queries}"
    assert _text(shown[-1]) == queries[-1], "the second query is not the last thing the model reads"
    calls = [call for message in shown if isinstance(message, AIMessage) for call in message.tool_calls]
    assert [call["id"] for call in calls] == ["call-1", "call-2"], f"the first run's calls are not all shown: {calls}"
    results = {message.tool_call_id: _text(message) for message in shown if isinstance(message, ToolMessage)}
    assert "first-step-done" in results["call-1"], f"the step that ran is shown without its result: {results}"
    assert "cut off before it finished" in results["call-2"], f"the call it stopped on is not marked as cut off: {results}"


@pytest.mark.asyncio
async def test_the_text_a_worker_is_handed_after_a_stop_says_why_it_stopped_and_not_what_was_done() -> None:
    class _StopsForApproval:
        async def run(self, task: KanbanTask) -> TaskExecutionResult:
            return TaskExecutionResult.blocked(APPROVAL_NEEDED_BLOCK_REASON, block_kind=BlockKind.HUMAN)

    store = InMemoryKanbanStore()
    board = KanbanBoard(board_id="board-1", name="Board")
    await store.save_board(board)
    task = _task()
    task.status = TaskStatus.READY
    await store.save_task(task)
    dispatcher = KanbanDispatcher(store, _StopsForApproval(), board)
    await dispatcher.start()
    await asyncio.sleep(0.1)
    await dispatcher.stop()

    stored = await store.get_task("t1")
    assert stored is not None and stored.status == TaskStatus.BLOCKED, "the task did not stop"
    context = await build_task_context(store, "t1")

    attempt = context.split("## Prior attempts\n", 1)[1]
    assert attempt.startswith("### Attempt 1 — blocked"), f"the stop is not listed as an attempt: {context}"
    assert f"Error: {APPROVAL_NEEDED_BLOCK_REASON}" in attempt, f"the reason it stopped is not in the text: {context}"
    assert [line for line in attempt.splitlines() if line.strip()][1:] == [f"Error: {APPROVAL_NEEDED_BLOCK_REASON}"], (
        f"the text says more than why the run stopped: {context}"
    )
