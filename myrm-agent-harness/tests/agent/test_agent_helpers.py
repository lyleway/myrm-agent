import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, create_autospec, patch

import pytest
from langgraph.types import Command

from myrm_agent_harness.agent._internals import _agent_helpers
from myrm_agent_harness.agent._internals._agent_helpers import (
    CLOSING_FUSE_EXTRA_ROUNDS,
    effective_round_budget,
    extract_query_text,
    graph_recursion_limit,
    pop_checkpoint_incompatible_merged_context,
    reset_all_guards,
    schedule_post_run_idle_tasks,
)
from myrm_agent_harness.agent.background_worker import registry as registry_module
from myrm_agent_harness.agent.background_worker.registry import IdleTaskRegistry, get_idle_task_registry

# Shaped like the host's real run context: it carries ``workspaces_storage_root`` and the
# per-chat ``workspace_path`` and has never carried a ``workspace_root`` key.
_CONTEXT = {
    "session_id": "chat_real",
    "workspaces_storage_root": "/tmp/test",
    "workspace_path": "/tmp/test/workspaces/chat_real",
    "chat_id": "real",
    "agent_id": "agent-1",
}


def _enqueued_types(registry: IdleTaskRegistry) -> set[str]:
    return {call[0][1] for call in registry.enqueue.call_args_list}


def _schedule_with_mock_registry(context: dict[str, object]) -> tuple[IdleTaskRegistry, AsyncMock]:
    """Autospec'd registry: a drifted ``enqueue`` call signature fails instead of being swallowed by a bare mock."""
    registry = create_autospec(IdleTaskRegistry, instance=True)
    with (
        patch("myrm_agent_harness.agent._internals._agent_helpers._fire_and_forget"),
        patch("myrm_agent_harness.agent.background_worker.registry.get_idle_task_registry", return_value=registry),
        patch("myrm_agent_harness.agent.background_worker.idle_worker.schedule_idle_task") as schedule,
    ):
        schedule_post_run_idle_tasks(context)
    return registry, schedule


def test_run_with_chat_id_enqueues_consolidation_and_compaction():
    registry, schedule = _schedule_with_mock_registry(_CONTEXT)

    assert _enqueued_types(registry) == {"cognitive_consolidation", "context_compaction"}
    schedule.assert_called_once()


def test_run_without_chat_id_only_enqueues_consolidation():
    registry, _ = _schedule_with_mock_registry({"session_id": "s", "workspaces_storage_root": "/tmp/test"})

    assert _enqueued_types(registry) == {"cognitive_consolidation"}


def test_a_context_with_only_the_unset_workspace_root_key_schedules_nothing():
    """Only the host storage root locates the registry; ``workspace_root`` is not a context key."""
    registry, schedule = _schedule_with_mock_registry({"session_id": "s", "workspace_root": "/tmp/test"})

    registry.enqueue.assert_not_called()
    schedule.assert_not_called()


def test_run_without_session_or_workspace_schedules_nothing():
    registry, schedule = _schedule_with_mock_registry({"chat_id": "real"})

    registry.enqueue.assert_not_called()
    schedule.assert_not_called()


def test_schedule_post_run_idle_tasks_persists_runnable_tasks_in_real_registry(tmp_path: Path, monkeypatch):
    """End-to-end against the real SQLite registry: tasks are enqueued and can be acquired by session id."""
    monkeypatch.setattr(registry_module, "_registry_instance", None)

    async def scenario() -> list[str]:
        with patch("myrm_agent_harness.agent.background_worker.idle_worker.schedule_idle_task"):
            schedule_post_run_idle_tasks({**_CONTEXT, "workspaces_storage_root": str(tmp_path)})
            await asyncio.gather(*_agent_helpers._background_tasks)
        registry = get_idle_task_registry(str(tmp_path))
        acquired: list[str] = []
        while (record := await registry.acquire_next("chat_real")) is not None:
            acquired.append(record.task_type)
        return acquired

    acquired = asyncio.run(scenario())

    assert set(acquired) == {"cognitive_consolidation", "context_compaction"}


def test_init_usage_ledger_attaches_ledger(tmp_path):
    from myrm_agent_harness.agent._internals._agent_helpers import init_usage_ledger
    from myrm_agent_harness.utils.token_economics.tracker import get_usage_ledger

    init_usage_ledger({"workspace_path": str(tmp_path)})

    assert get_usage_ledger() is not None


def test_init_usage_ledger_noop_without_workspace_path():
    from myrm_agent_harness.agent._internals._agent_helpers import init_usage_ledger

    init_usage_ledger(None)
    init_usage_ledger({})
    init_usage_ledger({"workspace_path": ""})


def test_schedule_failure_is_logged_and_never_raised():
    registry = create_autospec(IdleTaskRegistry, instance=True)
    with (
        patch("myrm_agent_harness.agent._internals._agent_helpers._fire_and_forget"),
        patch("myrm_agent_harness.agent.background_worker.registry.get_idle_task_registry", return_value=registry),
        patch(
            "myrm_agent_harness.agent.background_worker.idle_worker.schedule_idle_task",
            side_effect=RuntimeError("no running loop"),
        ),
        patch.object(_agent_helpers, "logger") as logger,
    ):
        schedule_post_run_idle_tasks(_CONTEXT)

    logger.error.assert_called_once()


def test_init_usage_ledger_swallows_construction_failure(tmp_path):
    with (
        patch(
            "myrm_agent_harness.utils.token_economics.usage_ledger.UsageLedger",
            side_effect=OSError("read-only volume"),
        ),
        patch.object(_agent_helpers, "set_usage_ledger") as set_ledger,
    ):
        _agent_helpers.init_usage_ledger({"workspace_path": str(tmp_path)})

    set_ledger.assert_not_called()


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("hello", "hello"),
        ([{"type": "image_url", "image_url": "x"}, {"type": "text", "text": "describe it"}], "describe it"),
        ([{"type": "image_url", "image_url": "x"}], ""),
        (Command(resume="approved"), "Resume: approved"),
        (42, "42"),
    ],
)
def test_extract_query_text(query: object, expected: str):
    assert extract_query_text(query) == expected


def test_pop_checkpoint_incompatible_merged_context_moves_only_callbacks():
    merged: dict[str, object] = {"goal_provider": object(), "on_loop_restart": object(), "chat_id": "c1"}
    callbacks = {key: merged[key] for key in ("goal_provider", "on_loop_restart")}

    stripped = pop_checkpoint_incompatible_merged_context(merged)

    assert stripped == callbacks
    assert merged == {"chat_id": "c1"}


def test_reset_all_guards_forwards_resume_and_budget_arguments():
    with (
        patch(
            "myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware.reset_loop_guard"
        ) as loop_guard,
        patch("myrm_agent_harness.agent.security.guards.context_budget.reset_context_budget_guard") as budget_guard,
    ):
        reset_all_guards(is_resume=True, round_budget=25, unattended_mode=True)

    loop_guard.assert_called_once_with(is_resume=True, round_budget=25, unattended_mode=True)
    budget_guard.assert_called_once_with(is_resume=True)


def test_graph_recursion_limit_adds_closing_and_rejection_headroom():
    from types import SimpleNamespace

    graph = SimpleNamespace(
        nodes={"__start__": object(), "model": object(), "tools": object(), "g.after_model": object()}
    )
    budget = effective_round_budget(SimpleNamespace(recursion_limit=20))
    assert budget == 10
    assert CLOSING_FUSE_EXTRA_ROUNDS == 5
    # per_round = 2 (model+tools) + 1 (after_model) = 3; safety_rounds = 10 + 5 = 15
    assert graph_recursion_limit(budget, graph) == 15 * 3


def test_reset_all_guards_resets_iteration_closing_state():
    from myrm_agent_harness.agent.middlewares.iteration_closing_middleware import get_iteration_closing_state

    reset_all_guards(is_resume=False, round_budget=12, unattended_mode=False)
    state = get_iteration_closing_state()
    assert state is not None
    assert state.round_budget == 12
    assert state.rounds_used == 0
    assert state.closing_completed is False
