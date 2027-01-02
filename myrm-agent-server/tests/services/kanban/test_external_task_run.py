"""A kanban task that names an external agent runs on it: the policy gate, the pool, the turn, the usage, the hold for the user.

[INPUT]
- app.services.kanban.task_runner.external.run::run_on_external_agent (POS: the run under test)
- app.core.kanban.adapters::SqlAlchemyKanbanStore (POS: the real store the usage and the progress note land in)
- tests.support.scripted_delegation::ScriptedPool (POS: a pool that plays a script and records how the turn was driven)
- tests.support.external_task_run_scaffold::Surroundings, NobodyAnswers, run_task (POS: the scenario builders)
- tests.support.external_task_run_scaffold::text_event, tool_events, usage_event (POS: the events a scripted turn plays)

[OUTPUT]
Pins what the run does with the policy, the pool, the turn and its events, and what each ending means for the task,
including that the agent is not run under the worker's forced approval-free mode.

[POS]
tests/services/kanban/test_external_task_run.py
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.acp.status_updates import ROOTS_NOT_ATTACHED_STATUS
from myrm_agent_harness.toolkits.acp.types import (
    AcpErrorCode,
    PermissionRequest,
    RuntimeEvent,
    RuntimeEventType,
    delegation_session_id,
)
from myrm_agent_harness.toolkits.kanban.types import (
    BlockKind,
    BoardSettings,
    KanbanBoard,
    KanbanTask,
    TaskExecutionOutcome,
    TaskExecutionResult,
    TaskStatus,
)

from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.platform_utils.workspace_root import get_workspace_root
from app.services.kanban.task_runner.external import gate as gate_module
from app.services.kanban.task_runner.external import run as run_module
from app.services.kanban.task_runner.external.outcome import (
    DENIED_BLOCK_REASON,
    REPOS_NOT_OPENED_BLOCK_REASON,
    SIGN_IN_NEEDED_BLOCK_REASON,
    UNANSWERED_REQUEST_BLOCK_REASON,
    UNAVAILABLE_BLOCK_REASON,
)
from tests.support.external_task_run_scaffold import (
    DENY_DELEGATION,
    QUERY,
    WORKSPACE,
    NobodyAnswers,
    Surroundings,
    run_task,
    text_event,
    tool_events,
    usage_event,
)
from tests.support.scripted_delegation import ScriptedPool, playing, scripted_error, scripted_event


@pytest_asyncio.fixture
async def store() -> AsyncIterator[SqlAlchemyKanbanStore]:
    yield SqlAlchemyKanbanStore()


@pytest_asyncio.fixture
async def task(store: SqlAlchemyKanbanStore) -> AsyncIterator[KanbanTask]:
    board = await store.save_board(
        KanbanBoard(board_id=f"board-{uuid.uuid4().hex}", name="External run", settings=BoardSettings())
    )
    saved = await store.save_task(
        KanbanTask(
            task_id=f"task-{uuid.uuid4().hex[:8]}",
            board_id=board.board_id,
            title="Fix the login bug",
            status=TaskStatus.RUNNING,
            external_agent="claude",
        )
    )
    yield saved
    await store.delete_board(board.board_id)


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> Surroundings:
    configs = SimpleNamespace(
        security_config_dict=None,
        external_agents_dict={"agents": [{"name": "claude", "command": "claude", "permissionMode": "safe"}]},
        personal_settings_dict={},
    )
    environment = Surroundings(configs)

    async def load_user_configs() -> SimpleNamespace:
        return configs

    def build_runtime_pool(agent_cfgs: list[dict[str, object]], **kwargs: object) -> ScriptedPool:
        environment.pools_built.append({"agent_cfgs": agent_cfgs, **kwargs})
        assert environment.pool is not None, "the test must serve a pool"
        return environment.pool

    monkeypatch.setattr(run_module, "load_user_configs", load_user_configs)
    monkeypatch.setattr(run_module, "build_runtime_pool", build_runtime_pool)
    return environment


def held_for_user(result: TaskExecutionResult, reason: str) -> None:
    assert result.outcome is TaskExecutionOutcome.BLOCKED
    assert result.block_kind is BlockKind.HUMAN
    assert result.blocked_reason == reason


async def stored_task(store: SqlAlchemyKanbanStore, task: KanbanTask) -> KanbanTask:
    stored = await store.get_task(task.task_id)
    assert stored is not None
    return stored


async def test_the_task_runs_on_its_agent_and_the_closing_words_are_its_result(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    pool = setup.serve(
        ScriptedPool(
            playing(
                text_event("Let me look. "),
                *tool_events("t1", "Read", "login.py"),
                text_event("Fixed the login bug."),
                usage_event(100, 20),
                scripted_event(RuntimeEventType.DONE),
            )
        )
    )

    result = await run_task(store, task)

    assert result.is_success
    assert result.message == "Fixed the login bug."
    (name, prompt, session_id) = pool.turns[0]
    assert (name, session_id) == ("claude", delegation_session_id("claude", task.task_id))
    assert QUERY in prompt
    assert "When you finish" in prompt
    assert pool.turn_workspaces == [WORKSPACE]
    assert pool.closed == 1


async def test_the_further_repositories_of_the_task_are_handed_to_the_agent(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    pool = setup.serve(ScriptedPool(playing(text_event("Fixed both."))))

    result = await run_task(store, task, extra_roots=("/work/web", "/work/docs"))

    assert result.is_success
    assert pool.turn_workspaces == [WORKSPACE]
    assert pool.turn_roots == [("/work/web", "/work/docs")]


async def test_a_task_of_one_repository_hands_the_agent_no_further_folders(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    pool = setup.serve(ScriptedPool(playing(text_event("Done."))))

    await run_task(store, task)

    assert pool.turn_roots == [None]


async def test_an_agent_that_cannot_open_the_further_repositories_holds_the_task_for_the_user(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    setup.serve(
        ScriptedPool(
            playing(
                scripted_event(RuntimeEventType.STATUS_UPDATE, status=ROOTS_NOT_ATTACHED_STATUS, roots=1),
                text_event("Fixed the API."),
                scripted_event(RuntimeEventType.DONE),
            )
        )
    )

    result = await run_task(store, task, extra_roots=("/work/web",))

    held_for_user(result, REPOS_NOT_OPENED_BLOCK_REASON)


async def test_the_tokens_of_the_turn_and_its_last_tool_line_land_on_the_stored_task(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    setup.serve(
        ScriptedPool(
            playing(*tool_events("t1", "Read", "login.py"), text_event("Done."), usage_event(100, 20), usage_event(5, 1))
        )
    )

    await run_task(store, task)

    stored = await stored_task(store, task)
    assert stored.metadata["last_token_usage"] == {"input_tokens": 105, "output_tokens": 21, "total_tokens": 126}
    assert stored.progress_note == "claude: Read — login.py"


async def test_a_task_without_a_workspace_works_in_the_default_one(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    pool = setup.serve(ScriptedPool(playing(text_event("Done."))))

    await run_task(store, task, workspace_root=None)

    assert pool.turn_workspaces == [str(get_workspace_root())]


async def test_the_pool_is_built_from_the_users_agent_config_and_keeps_the_sessions_of_the_task(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    setup.configs.external_agents_dict = {"agents": [{"name": "claude", "command": "claude", "args": ["-p"]}]}
    setup.serve(ScriptedPool(playing(text_event("Done."))))

    await run_task(store, task)

    (built,) = setup.pools_built
    assert built["agent_cfgs"] == [{"name": "claude", "command": "claude", "args": ["-p"], "permissionMode": "safe"}]
    assert built["memory_agent_id"] == "default"
    session_store = built["session_store"]
    assert type(session_store).__name__ == "TaskCliSessionStore"
    assert session_store._owner_id == task.task_id


@pytest.mark.parametrize("configured", ["allow_all", "safe", "something-new", None])
async def test_every_agent_of_the_pool_is_held_to_safe_whatever_mode_settings_give_it(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask, configured: str | None
) -> None:
    claude: dict[str, object] = {"name": "claude", "command": "claude"}
    if configured is not None:
        claude["permissionMode"] = configured
    setup.configs.external_agents_dict = {
        "agents": [claude, {"name": "codex", "command": "codex", "permissionMode": "allow_all"}]
    }
    setup.serve(ScriptedPool(playing(text_event("Done."))))

    await run_task(store, task)

    (built,) = setup.pools_built
    assert [(cfg["name"], cfg["permissionMode"]) for cfg in built["agent_cfgs"]] == [("claude", "safe"), ("codex", "safe")]


async def test_the_saved_policy_can_refuse_the_task_before_any_agent_is_started(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    setup.configs.security_config_dict = DENY_DELEGATION
    pool = setup.serve(ScriptedPool(playing(text_event("never said"))))

    result = await run_task(store, task)

    held_for_user(result, DENIED_BLOCK_REASON)
    assert setup.pools_built == []
    assert pool.turns == []


async def test_an_agent_the_pool_cannot_run_holds_the_task_and_the_pool_is_still_closed(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    pool = setup.serve(ScriptedPool(playing(text_event("never said")), backends=()))

    result = await run_task(store, task)

    held_for_user(result, UNAVAILABLE_BLOCK_REASON)
    assert pool.turns == []
    assert pool.closed == 1


async def test_an_agent_that_is_not_signed_in_holds_the_task_for_the_user(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    pool = setup.serve(ScriptedPool(playing(scripted_error(AcpErrorCode.AUTH_FAILED, "Please run /login"))))

    result = await run_task(store, task)

    held_for_user(result, SIGN_IN_NEEDED_BLOCK_REASON)
    assert pool.closed == 1


async def test_any_other_failure_is_a_failure_and_the_tokens_it_spent_are_kept(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    setup.serve(ScriptedPool(playing(usage_event(40, 10), scripted_error(AcpErrorCode.PROCESS_CRASHED, "the CLI crashed"))))

    result = await run_task(store, task)

    assert result.outcome is TaskExecutionOutcome.FAILURE
    assert result.message == "the CLI crashed"
    assert (await stored_task(store, task)).metadata["last_token_usage"] == {
        "input_tokens": 40,
        "output_tokens": 10,
        "total_tokens": 50,
    }


async def test_a_request_nobody_answers_stops_the_turn_and_holds_the_task(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_module, "ChatPermissionBroker", NobodyAnswers)
    NobodyAnswers.created.clear()
    request = PermissionRequest(
        agent="claude", session_id="s", tool_name="Bash", kind="execute", title="Run tests", input={"command": "pytest"}
    )

    async def agent_asks(pool: ScriptedPool) -> AsyncGenerator[RuntimeEvent]:
        yield text_event("About to run the tests. ")
        await pool.turn_permissions[-1].decide(request)  # type: ignore[union-attr]
        # The agent goes on after the refusal; the stop is seen with the next thing it says.
        for _ in range(3):
            yield text_event("Trying something else. ")

    pool = setup.serve(ScriptedPool(agent_asks))

    result = await run_task(store, task)

    held_for_user(result, UNANSWERED_REQUEST_BLOCK_REASON)
    assert pool.cancelled == [("claude", delegation_session_id("claude", task.task_id))]
    assert pool.closed == 1
    assert NobodyAnswers.created == [
        {
            "agent_id": "default",
            "chat_id": None,
            "task_id": task.task_id,
            "task_run_id": None,
            "workspace": WORKSPACE,
            "subject": "Fix the login bug",
        }
    ]


async def test_stopping_the_run_stops_the_turn_and_still_closes_the_pool(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask
) -> None:
    started = asyncio.Event()

    async def silent_agent(_pool: ScriptedPool) -> AsyncGenerator[RuntimeEvent]:
        yield usage_event(7, 3)
        started.set()
        await asyncio.Event().wait()
        yield text_event("unreachable")

    pool = setup.serve(ScriptedPool(silent_agent))
    running = asyncio.create_task(run_task(store, task))
    await asyncio.wait_for(started.wait(), timeout=10)

    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running

    assert pool.closed == 1
    assert (await stored_task(store, task)).metadata["last_token_usage"] == {
        "input_tokens": 7,
        "output_tokens": 3,
        "total_tokens": 10,
    }


async def test_the_task_is_judged_under_the_saved_policy_as_it_is_and_not_under_the_workers_forced_approval_free_mode(
    setup: Surroundings, store: SqlAlchemyKanbanStore, task: KanbanTask, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = {"permissions": {"invoke_external_agent": "ask"}, "yolo_mode_enabled": False}
    setup.configs.security_config_dict = saved
    setup.serve(ScriptedPool(playing(text_event("Done."))))
    judged: list[tuple[tuple[object, ...], dict[str, object]]] = []
    real = gate_module.build_channel_security_config

    def recording(*args: object, **kwargs: object) -> object:
        judged.append((args, kwargs))
        return real(*args, **kwargs)

    monkeypatch.setattr(gate_module, "build_channel_security_config", recording)

    result = await run_task(store, task)

    assert result.is_success
    assert judged
    for args, kwargs in judged:
        assert args[1] == saved
        assert "agent_security_raw" not in kwargs


def test_nothing_in_the_external_run_switches_the_approval_free_mode_on() -> None:
    package = Path(run_module.__file__).parent
    sources = {path.name: path.read_text(encoding="utf-8").lower() for path in package.glob("*.py")}

    assert sources
    assert [name for name, text in sources.items() if "yolo" in text] == []
