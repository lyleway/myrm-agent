"""Tests for decompose orchestration (TRIAGE -> child graph).

Covers: run_apply_decompose child task creation, model_override inheritance,
dependency wiring, and root task promotion.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from myrm_agent_harness.toolkits.kanban.protocols import DecomposeChildSpec
from myrm_agent_harness.toolkits.kanban.types import KanbanTask, TaskStatus

from app.services.kanban.decompose import run_apply_decompose
from app.services.kanban.decompose.orchestrator import run_apply_no_fanout


def _triage_task(model_override: str | None = None) -> KanbanTask:
    return KanbanTask(
        task_id="root-1",
        board_id="board-1",
        title="Root",
        status=TaskStatus.TRIAGE,
        model_override=model_override,
    )


def _make_store(task: KanbanTask) -> AsyncMock:
    store = AsyncMock()
    store.get_task.return_value = task
    store.save_task.return_value = task
    store.append_event.return_value = None
    return store


def _make_child(task_id: str) -> KanbanTask:
    return KanbanTask(task_id=task_id, board_id="board-1", title=f"Child {task_id}")


async def _run(
    *,
    store: AsyncMock,
    task_model: str | None,
) -> list[dict[str, object]]:
    add_calls: list[dict[str, object]] = []

    async def add_task_fn(**kwargs: object) -> KanbanTask:
        add_calls.append(kwargs)
        return _make_child(f"c{len(add_calls)}")

    outcome = await run_apply_decompose(
        "root-1",
        children=[
            DecomposeChildSpec(title="T1", body="B1"),
            DecomposeChildSpec(title="T2", body="B2", parent_indices=(0,)),
        ],
        rationale="split",
        prompt_tokens=100,
        completion_tokens=50,
        store=store,
        add_task_fn=add_task_fn,
        wake_dispatcher=AsyncMock(),
        publish_event=AsyncMock(),
    )
    assert outcome.ok
    return add_calls


@pytest.mark.asyncio
async def test_children_inherit_parent_model_override() -> None:
    store = _make_store(_triage_task(model_override="anthropic/claude-sonnet-4"))
    calls = await _run(store=store, task_model="anthropic/claude-sonnet-4")

    assert len(calls) == 2
    for call in calls:
        assert call["model_override"] == "anthropic/claude-sonnet-4"


@pytest.mark.asyncio
async def test_children_get_none_model_when_parent_has_none() -> None:
    store = _make_store(_triage_task())
    calls = await _run(store=store, task_model=None)

    assert len(calls) == 2
    for call in calls:
        assert call["model_override"] is None


@pytest.mark.asyncio
async def test_child_dependency_edges_wired() -> None:
    store = _make_store(_triage_task())
    calls = await _run(store=store, task_model=None)

    assert calls[0]["parent_task_id"] == "root-1"
    assert calls[0]["depends_on"] is None
    assert calls[1]["parent_task_id"] == "root-1"
    assert calls[1]["depends_on"] == ["c1"]


@pytest.mark.asyncio
async def test_root_promoted_to_backlog_and_events() -> None:
    task = _triage_task()
    store = _make_store(task)
    wake = AsyncMock()
    publish = AsyncMock()

    async def add_task_fn(**kwargs: object) -> KanbanTask:
        return _make_child("c1")

    outcome = await run_apply_decompose(
        "root-1",
        children=[DecomposeChildSpec(title="T1", body="B1")],
        rationale="split",
        prompt_tokens=100,
        completion_tokens=50,
        store=store,
        add_task_fn=add_task_fn,
        wake_dispatcher=wake,
        publish_event=publish,
    )

    assert outcome.persisted
    assert outcome.child_ids == ("c1",)
    assert task.status == TaskStatus.BACKLOG
    assert store.save_task.await_count == 1
    store.append_event.assert_awaited_once()
    wake.assert_called_once_with("board-1")
    publish.assert_called_once()


@pytest.mark.asyncio
async def test_non_triage_task_rejected() -> None:
    store = _make_store(KanbanTask(task_id="r", board_id="b", title="R", status=TaskStatus.READY))
    outcome = await run_apply_decompose(
        "r",
        children=[DecomposeChildSpec(title="T1", body="B1")],
        rationale="x",
        prompt_tokens=None,
        completion_tokens=None,
        store=store,
        add_task_fn=AsyncMock(),
        wake_dispatcher=AsyncMock(),
        publish_event=AsyncMock(),
    )
    assert not outcome.ok
    assert outcome.reason == "race_lost"


@pytest.mark.asyncio
async def test_child_checklist_parsed_into_explicit_completion_criteria() -> None:
    """LLM-derived - [ ] checklist on a child body becomes the explicit completion_criteria field."""
    store = _make_store(_triage_task())
    add_calls: list[dict[str, object]] = []

    async def add_task_fn(**kwargs: object) -> KanbanTask:
        add_calls.append(kwargs)
        return _make_child(f"c{len(add_calls)}")

    body = "**Goal**\nDo the thing.\n\n**Acceptance criteria**\n- [ ] Item A\n- [ ] Item B\n"
    outcome = await run_apply_decompose(
        "root-1",
        children=[
            DecomposeChildSpec(title="T1", body=body),
            DecomposeChildSpec(title="T2", body="No checklist"),
        ],
        rationale="split",
        prompt_tokens=None,
        completion_tokens=None,
        store=store,
        add_task_fn=add_task_fn,
        wake_dispatcher=AsyncMock(),
        publish_event=AsyncMock(),
    )
    assert outcome.ok
    assert add_calls[0]["completion_criteria"] == [
        {"type": "semantic", "criteria": "Item A"},
        {"type": "semantic", "criteria": "Item B"},
    ]
    assert add_calls[0]["metadata_patch"] is None
    # No checklist -> no criteria and no metadata patch at all (None).
    assert add_calls[1]["completion_criteria"] is None
    assert add_calls[1]["metadata_patch"] is None


@pytest.mark.asyncio
async def test_child_with_source_chat_keeps_metadata_plus_criteria() -> None:
    """When inherited metadata exists, parsed criteria merge alongside it."""
    store = _make_store(_triage_task())
    add_calls: list[dict[str, object]] = []

    async def add_task_fn(**kwargs: object) -> KanbanTask:
        add_calls.append(kwargs)
        return _make_child("c1")

    # Simulate a parent carrying source_chat metadata (the only field
    # inherit_source_chat_metadata copies).
    parent = _triage_task()
    parent.metadata = {"source_chat_id": "chat-123"}
    store.get_task.return_value = parent

    outcome = await run_apply_decompose(
        "root-1",
        children=[DecomposeChildSpec(title="T1", body="- [ ] Item A\n")],
        rationale="split",
        prompt_tokens=None,
        completion_tokens=None,
        store=store,
        add_task_fn=add_task_fn,
        wake_dispatcher=AsyncMock(),
        publish_event=AsyncMock(),
    )
    assert outcome.ok
    patch = add_calls[0]["metadata_patch"]
    assert patch == {"source_chat_id": "chat-123"}
    assert add_calls[0]["completion_criteria"] == [{"type": "semantic", "criteria": "Item A"}]


async def _decomposed_children(task: KanbanTask) -> list[dict[str, object]]:
    """What each child of ``task`` is created with when the decomposer proposes one child, assigned to ``agent-a``."""
    add_calls: list[dict[str, object]] = []

    async def add_task_fn(**kwargs: object) -> KanbanTask:
        add_calls.append(kwargs)
        return _make_child(f"c{len(add_calls)}")

    outcome = await run_apply_decompose(
        task.task_id,
        children=[DecomposeChildSpec(title="T1", body="B1", assignee="agent-a")],
        rationale="split",
        prompt_tokens=None,
        completion_tokens=None,
        store=_make_store(task),
        add_task_fn=add_task_fn,
        wake_dispatcher=AsyncMock(),
        publish_event=AsyncMock(),
    )
    assert outcome.ok
    return add_calls


@pytest.mark.asyncio
async def test_children_of_a_task_on_an_external_agent_run_on_it_and_take_no_assignee() -> None:
    task = _triage_task()
    task.external_agent = "claude"

    (child,) = await _decomposed_children(task)

    assert (child["external_agent"], child["agent_id"]) == ("claude", None)


@pytest.mark.asyncio
async def test_children_of_a_task_that_acts_unasked_ask_first() -> None:
    task = _triage_task()
    task.external_agent = "claude"
    task.external_permission_mode = "allow_all"

    (child,) = await _decomposed_children(task)

    # The person let the agent act unasked on this card, not on the steps a model wrote from it.
    assert child["external_agent"] == "claude"
    assert child.get("external_permission_mode", "safe") == "safe"


@pytest.mark.asyncio
async def test_children_of_any_other_task_take_the_assignee_the_decomposer_chose() -> None:
    (child,) = await _decomposed_children(_triage_task())

    assert (child["external_agent"], child["agent_id"]) == (None, "agent-a")


@pytest.mark.asyncio
@pytest.mark.parametrize(("external_agent", "assigned"), [("claude", None), (None, "agent-a")])
async def test_a_task_specified_without_fanout_is_assigned_only_where_an_assignee_means_something(
    external_agent: str | None, assigned: str | None
) -> None:
    task = _triage_task()
    task.external_agent = external_agent
    store = _make_store(task)

    outcome = await run_apply_no_fanout(
        task.task_id,
        new_title=None,
        new_body=None,
        new_assignee="agent-a",
        rationale="one task",
        prompt_tokens=None,
        completion_tokens=None,
        store=store,
        wake_dispatcher=AsyncMock(),
        publish_event=AsyncMock(),
    )

    assert outcome.ok
    assert task.agent_id == assigned
