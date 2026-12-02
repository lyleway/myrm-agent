"""The workspace todo list follows the plan of the active branch after a history change, and only then.

[INPUT]
- app.services.chat.chat_todo_sync::sync_workspace_todos_for_active_branch (POS: Active branch workspace synchronizer)
- tests.support.branch_plan::saved_extra_data, assistant_message (POS: messages that carry a plan the way a saved turn carries it)
- myrm_agent_harness.agent.meta_tools.progress (POS: the todo models and the per-chat list in the workspace)

[OUTPUT]
- Cases proving a rewind, undo, regenerate or sibling switch realigns the list with the branch, that a plan the branch no
  longer holds does not survive in the file, and that a chat whose plan lives only in its file keeps it.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.agent.meta_tools.progress.schemas import (
    TodoItem,
    TodoStatus,
    TodoStore,
)
from myrm_agent_harness.agent.meta_tools.progress.storage import (
    read_todos_sync_from_workspace,
    todos_path,
    write_todos_sync_to_workspace,
)
from myrm_agent_harness.toolkits.code_execution import create_workspace_service

from app.services.chat.chat_todo_sync import sync_workspace_todos_for_active_branch
from tests.support.branch_plan import assistant_message, saved_extra_data


@pytest.mark.asyncio
async def test_sync_workspace_todos_for_active_branch_on_rewind_clears_stale_file(tmp_path: Path) -> None:
    """Rewinding to before any todos existed safely deletes leftover workspace progress file."""
    chat_id = "rewind-clean-session"
    workspace_svc = create_workspace_service(root_dir=tmp_path)
    workspace = await workspace_svc.get_or_create(session_id=f"chat_{chat_id}")
    workspace_root = workspace_svc.get_workspace_absolute_path(workspace)

    # Pre-populate workspace with leftover future tasks
    write_todos_sync_to_workspace(
        workspace_root,
        TodoStore(todos=[TodoItem(id="future_task", content="Deleted turn", status=TodoStatus.COMPLETED)]),
        chat_id,
    )
    assert todos_path(workspace_root, chat_id).is_file()

    with patch("app.config.settings.get_settings") as mock_settings:
        mock_settings.return_value.database.harness_dir = str(tmp_path)
        with patch("app.services.chat.chat_service.ChatService.get_all_messages", new_callable=AsyncMock) as mock_msgs:
            # Remaining messages contain no todos
            mock_msgs.return_value = []
            await sync_workspace_todos_for_active_branch(chat_id, had_branch_plan=True)

    # Verify stale workspace file was purged
    assert not todos_path(workspace_root, chat_id).is_file()


@pytest.mark.asyncio
async def test_sync_workspace_todos_for_active_branch_on_rewind_restores_earlier_state(tmp_path: Path) -> None:
    """Rewinding restores the earlier step's state in physical workspace."""
    chat_id = "rewind-revert-session"
    workspace_svc = create_workspace_service(root_dir=tmp_path)
    workspace = await workspace_svc.get_or_create(session_id=f"chat_{chat_id}")
    workspace_root = workspace_svc.get_workspace_absolute_path(workspace)

    # Workspace had advanced to step 2 completed
    write_todos_sync_to_workspace(
        workspace_root,
        TodoStore(
            todos=[
                TodoItem(id="s1", content="Step 1", status=TodoStatus.COMPLETED),
                TodoItem(id="s2", content="Step 2", status=TodoStatus.COMPLETED),
            ],
            revision=5,
        ),
        chat_id,
    )

    # But rewind left only message with step 1 in_progress
    earlier_store = TodoStore(
        todos=[TodoItem(id="s1", content="Step 1", status=TodoStatus.IN_PROGRESS)],
        revision=2,
    )
    remaining_msg = assistant_message(
        chat_id=chat_id,
        content="",
        extra_data=saved_extra_data(earlier_store),
    )

    with patch("app.config.settings.get_settings") as mock_settings:
        mock_settings.return_value.database.harness_dir = str(tmp_path)
        with patch("app.services.chat.chat_service.ChatService.get_all_messages", new_callable=AsyncMock) as mock_msgs:
            mock_msgs.return_value = [remaining_msg]
            await sync_workspace_todos_for_active_branch(chat_id, had_branch_plan=True)

    # Workspace should now reflect the rewound earlier state
    synced = read_todos_sync_from_workspace(workspace_root, chat_id)
    assert synced is not None
    assert len(synced.todos) == 1
    assert synced.todos[0].id == "s1"
    assert synced.todos[0].status == TodoStatus.IN_PROGRESS


@pytest.mark.parametrize(
    "content",
    [
        pytest.param("Hello, help me write code", id="plain-text"),
        pytest.param(
            json.dumps({"revision": 99, "todos": [{"id": "pasted", "content": "Pasted step", "status": "pending"}]}),
            id="text-shaped-like-a-plan",
        ),
    ],
)
@pytest.mark.asyncio
async def test_a_list_only_the_file_has_survives_a_history_change(tmp_path: Path, content: str) -> None:
    """A chat whose plan lives only in its file (IM, scheduled task, older chat) has no snapshot on either side of the change."""
    workspace_root = str(tmp_path / "ws_safe")
    chat_id = "chat_safe_rewind"

    # Pre-populate workspace with an existing file
    initial_store = TodoStore(
        todos=[TodoItem(id="x1", content="Existing step", status=TodoStatus.PENDING)],
        revision=1,
    )
    write_todos_sync_to_workspace(workspace_root, initial_store, chat_id)
    assert todos_path(workspace_root, chat_id).is_file()

    # Remaining messages exist but carry no todo snapshot (a prompt, or text that merely looks like a plan)
    msg_without_todos = assistant_message(
        chat_id=chat_id,
        content=content,
        extra_data=None,
    )

    with patch("app.config.settings.get_settings") as mock_settings:
        mock_settings.return_value.database.harness_dir = str(tmp_path)
        with patch("app.services.chat.chat_service.ChatService.get_all_messages", new_callable=AsyncMock) as mock_msgs:
            mock_msgs.return_value = [msg_without_todos]
            with patch("app.services.chat.chat_todo_sync._resolve_workspace_root_safely", new_callable=AsyncMock) as mock_root:
                mock_root.return_value = workspace_root
                await sync_workspace_todos_for_active_branch(chat_id, had_branch_plan=False)

    # Workspace file must NOT have been unlinked!
    assert todos_path(workspace_root, chat_id).is_file()
    preserved = read_todos_sync_from_workspace(workspace_root, chat_id)
    assert preserved is not None
    assert preserved.todos[0].id == "x1"


@pytest.mark.parametrize(
    "content",
    [
        pytest.param("Hello, help me write code", id="plain-text"),
        pytest.param(
            json.dumps({"revision": 99, "todos": [{"id": "pasted", "content": "Pasted step", "status": "pending"}]}),
            id="text-shaped-like-a-plan",
        ),
    ],
)
@pytest.mark.asyncio
async def test_a_plan_the_branch_no_longer_holds_is_removed_from_the_file(tmp_path: Path, content: str) -> None:
    """Messages remain but none carries the plan the branch held before the change: the file would resurrect it."""
    workspace_root = str(tmp_path / "ws_ghost")
    chat_id = "chat_ghost_plan"
    write_todos_sync_to_workspace(
        workspace_root,
        TodoStore(todos=[TodoItem(id="g1", content="Plan of the retried turn", status=TodoStatus.IN_PROGRESS)], revision=1),
        chat_id,
    )

    with patch("app.services.chat.chat_service.ChatService.get_all_messages", new_callable=AsyncMock) as mock_msgs:
        mock_msgs.return_value = [assistant_message(chat_id, content=content)]
        with patch("app.services.chat.chat_todo_sync._resolve_workspace_root_safely", new_callable=AsyncMock) as mock_root:
            mock_root.return_value = workspace_root
            await sync_workspace_todos_for_active_branch(chat_id, had_branch_plan=True)

    assert not todos_path(workspace_root, chat_id).is_file()


@pytest.mark.asyncio
async def test_sync_workspace_todos_for_active_branch_on_sibling_switch(tmp_path: Path) -> None:
    """Switching active branch aligns workspace file with new sibling branch state."""
    workspace_root = str(tmp_path / "ws_sibling")
    chat_id = "chat_sibling_test"

    # Branch 1 had Stripe plan
    branch_1_store = TodoStore(
        todos=[TodoItem(id="b1", content="Stripe checkout", status=TodoStatus.COMPLETED)],
        revision=1,
    )
    write_todos_sync_to_workspace(workspace_root, branch_1_store, chat_id)

    # User switches to Branch 2 with PayPal plan
    branch_2_store = TodoStore(
        todos=[TodoItem(id="b2", content="PayPal checkout", status=TodoStatus.IN_PROGRESS)],
        revision=2,
    )
    branch_2_msg = assistant_message(
        chat_id=chat_id,
        content="Switched to PayPal branch",
        extra_data=saved_extra_data(branch_2_store),
    )

    with patch("app.services.chat.chat_service.ChatService.get_all_messages", new_callable=AsyncMock) as mock_msgs:
        mock_msgs.return_value = [branch_2_msg]
        with patch("app.services.chat.chat_todo_sync._resolve_workspace_root_safely", new_callable=AsyncMock) as mock_root:
            mock_root.return_value = workspace_root
            await sync_workspace_todos_for_active_branch(chat_id, had_branch_plan=True)

    synced = read_todos_sync_from_workspace(workspace_root, chat_id)
    assert synced is not None
    assert len(synced.todos) == 1
    assert synced.todos[0].id == "b2"
    assert synced.todos[0].status == TodoStatus.IN_PROGRESS


@pytest.mark.asyncio
async def test_sync_workspace_todos_for_active_branch_on_undo_clears_file(tmp_path: Path) -> None:
    """When all messages in conversation are undone/cleared, workspace file is cleanly unlinked."""
    workspace_root = str(tmp_path / "ws_undo")
    chat_id = "chat_undo_test"

    write_todos_sync_to_workspace(
        workspace_root,
        TodoStore(todos=[TodoItem(id="u1", content="To be undone", status=TodoStatus.IN_PROGRESS)]),
        chat_id,
    )
    assert todos_path(workspace_root, chat_id).is_file()

    with patch("app.services.chat.chat_service.ChatService.get_all_messages", new_callable=AsyncMock) as mock_msgs:
        mock_msgs.return_value = []
        with patch("app.services.chat.chat_todo_sync._resolve_workspace_root_safely", new_callable=AsyncMock) as mock_root:
            mock_root.return_value = workspace_root
            await sync_workspace_todos_for_active_branch(chat_id, had_branch_plan=True)

    assert not todos_path(workspace_root, chat_id).is_file()


@pytest.mark.asyncio
async def test_sync_workspace_todos_for_active_branch_on_regenerate(tmp_path: Path) -> None:
    """When regenerating last turn, inactive sibling assistant todos are folded away from workspace."""
    workspace_root = str(tmp_path / "ws_regen")
    chat_id = "chat_regen_test"

    base_store = TodoStore(
        todos=[TodoItem(id="base1", content="Initial approved plan", status=TodoStatus.COMPLETED)],
        revision=1,
    )
    base_msg = assistant_message(
        chat_id=chat_id,
        content="Base plan message",
        extra_data=saved_extra_data(base_store),
    )

    write_todos_sync_to_workspace(
        workspace_root,
        TodoStore(
            todos=[
                TodoItem(id="base1", content="Initial approved plan", status=TodoStatus.COMPLETED),
                TodoItem(id="stale1", content="Abandoned sibling draft", status=TodoStatus.IN_PROGRESS),
            ],
            revision=2,
        ),
        chat_id,
    )

    with patch("app.services.chat.chat_service.ChatService.get_all_messages", new_callable=AsyncMock) as mock_msgs:
        mock_msgs.return_value = [base_msg]
        with patch("app.services.chat.chat_todo_sync._resolve_workspace_root_safely", new_callable=AsyncMock) as mock_root:
            mock_root.return_value = workspace_root
            await sync_workspace_todos_for_active_branch(chat_id, had_branch_plan=True)

    synced = read_todos_sync_from_workspace(workspace_root, chat_id)
    assert synced is not None
    assert len(synced.todos) == 1
    assert synced.todos[0].id == "base1"
    assert synced.todos[0].status == TodoStatus.COMPLETED
