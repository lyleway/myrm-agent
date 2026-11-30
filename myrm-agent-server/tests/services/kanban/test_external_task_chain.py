"""A kanban task runs on a real external CLI process, and its conversation carries over to the next run of the task.

[INPUT]
- app.services.kanban.task_runner.external.run::run_on_external_agent (POS: the run under test)
- tests.support.delegating_claude::fake_claude (POS: a stand-in ``claude`` that records the directory, prompt and resume id of every start)
- app.core.kanban.adapters::SqlAlchemyKanbanStore (POS: the real store; the task row keeps the CLI's session id)

[OUTPUT]
Pins that nothing between the run and the subprocess is mocked: the pool, the turn stream and the session store on the task
row are the production ones, so what the CLI was given is read from what the stand-in recorded: the permission mode it was
started in is the one fixed on the task (``safe`` unless its person let it act unasked), never the one Settings give it.

[POS]
tests/services/kanban/test_external_task_chain.py
"""

from __future__ import annotations

import sys
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from myrm_agent_harness.toolkits.acp.types import delegation_session_id
from myrm_agent_harness.toolkits.kanban.types import BoardSettings, KanbanBoard, KanbanTask, TaskStatus

from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.services.external_agents.cli_session_store import TaskCliSessionStore
from app.services.kanban.task_runner.external import run as run_module
from tests.support.delegating_claude import FakeClaude

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the fake CLI is a POSIX shebang script")

_QUERY = "Fix the login bug"


@pytest_asyncio.fixture
async def store() -> AsyncIterator[SqlAlchemyKanbanStore]:
    yield SqlAlchemyKanbanStore()


@pytest_asyncio.fixture
async def task(store: SqlAlchemyKanbanStore) -> AsyncIterator[KanbanTask]:
    board = await store.save_board(
        KanbanBoard(board_id=f"board-{uuid.uuid4().hex}", name="External chain", settings=BoardSettings())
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
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    return path


@pytest.fixture(autouse=True)
def _the_users_agent(fake_claude: FakeClaude, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The user's configuration, which a test may change before it runs the task."""
    configs = SimpleNamespace(
        security_config_dict=None,
        external_agents_dict={
            "agents": [
                {
                    "name": "claude",
                    "type": "cli",
                    "command": str(fake_claude.command),
                    "args": ["-p", "--output-format", "stream-json"],
                    # What Settings give the agent for the chats the user sits in; a task does not run under it.
                    "permissionMode": "allow_all",
                    "timeout": 20,
                }
            ]
        },
        personal_settings_dict={},
    )

    async def load_user_configs() -> SimpleNamespace:
        return configs

    monkeypatch.setattr(run_module, "load_user_configs", load_user_configs)
    return configs


async def test_the_cli_is_started_in_the_workspace_with_the_task_and_how_to_finish_it(
    fake_claude: FakeClaude, store: SqlAlchemyKanbanStore, task: KanbanTask, workspace: Path
) -> None:
    result = await run_module.run_on_external_agent(store, task, _QUERY, workspace_root=str(workspace))

    assert result.is_success
    assert result.message == "ok"
    call = fake_claude.only_call()
    assert Path(call["cwd"]).resolve() == workspace.resolve()
    assert _QUERY in call["prompt"]
    assert "When you finish" in call["prompt"]
    assert call["resume"] is None


async def test_the_cli_is_started_asking_before_it_acts_whatever_mode_settings_give_the_agent(
    fake_claude: FakeClaude, store: SqlAlchemyKanbanStore, task: KanbanTask, workspace: Path
) -> None:
    await run_module.run_on_external_agent(store, task, _QUERY, workspace_root=str(workspace))

    argv = fake_claude.only_call()["argv"]
    assert argv[argv.index("--permission-mode") + 1] == "default"
    assert "bypassPermissions" not in argv


async def test_the_cli_is_started_without_asking_when_its_person_let_it_act_on_this_task(
    fake_claude: FakeClaude, store: SqlAlchemyKanbanStore, task: KanbanTask, workspace: Path
) -> None:
    task.external_permission_mode = "allow_all"

    await run_module.run_on_external_agent(store, task, _QUERY, workspace_root=str(workspace))

    argv = fake_claude.only_call()["argv"]
    assert argv[argv.index("--permission-mode") + 1] == "bypassPermissions"


async def test_the_mode_of_the_task_is_the_one_that_counts_not_the_one_settings_give_the_agent(
    fake_claude: FakeClaude,
    store: SqlAlchemyKanbanStore,
    task: KanbanTask,
    workspace: Path,
    _the_users_agent: SimpleNamespace,
) -> None:
    _the_users_agent.external_agents_dict["agents"][0]["permissionMode"] = "safe"
    task.external_permission_mode = "allow_all"

    await run_module.run_on_external_agent(store, task, _QUERY, workspace_root=str(workspace))

    argv = fake_claude.only_call()["argv"]
    assert argv[argv.index("--permission-mode") + 1] == "bypassPermissions"


async def test_the_next_run_of_the_task_resumes_the_conversation_the_task_row_remembers(
    fake_claude: FakeClaude, store: SqlAlchemyKanbanStore, task: KanbanTask, workspace: Path
) -> None:
    await run_module.run_on_external_agent(store, task, _QUERY, workspace_root=str(workspace))
    await run_module.run_on_external_agent(store, task, _QUERY, workspace_root=str(workspace))

    first, second = fake_claude.calls()
    remembered = await TaskCliSessionStore(task.task_id).load(delegation_session_id("claude", task.task_id))
    assert remembered is not None
    assert first["resume"] is None
    assert second["resume"] == remembered.cli_session_id


async def test_another_task_does_not_resume_this_tasks_conversation(
    fake_claude: FakeClaude, store: SqlAlchemyKanbanStore, task: KanbanTask, workspace: Path
) -> None:
    other = await store.save_task(
        KanbanTask(
            task_id=f"task-{uuid.uuid4().hex[:8]}",
            board_id=task.board_id,
            title="Another",
            status=TaskStatus.RUNNING,
            external_agent="claude",
        )
    )
    await run_module.run_on_external_agent(store, task, _QUERY, workspace_root=str(workspace))

    await run_module.run_on_external_agent(store, other, _QUERY, workspace_root=str(workspace))

    assert [call["resume"] for call in fake_claude.calls()] == [None, None]
