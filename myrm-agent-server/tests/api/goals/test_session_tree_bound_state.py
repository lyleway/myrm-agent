"""Tests for the plan endpoint: the workspace list over the branch archive, and one plan per forked branch.

[INPUT]
- app.api.goals.router::router (POS: Goal endpoints router)
- tests.support.branch_plan::saved_extra_data, assistant_message (POS: messages that carry a plan the way a saved turn carries it)
- myrm_agent_harness.agent.meta_tools.progress.schemas::TodoItem, TodoStatus, TodoStore

[OUTPUT]
- Test cases verifying branch isolation and the workspace list taking precedence over the branch archive.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from myrm_agent_harness.agent.meta_tools.progress.schemas import (
    TodoItem,
    TodoStatus,
    TodoStore,
)
from myrm_agent_harness.agent.meta_tools.progress.storage import write_todos_sync_to_workspace
from myrm_agent_harness.toolkits.code_execution import create_workspace_service

from app.api.goals.router import router as goals_router
from app.database.dto import MessageDTO
from tests.support.branch_plan import assistant_message, saved_extra_data


@pytest.fixture
def test_client_fixture(tmp_path: Path):
    app = FastAPI()
    app.include_router(goals_router, prefix="/api/v1")

    feature_set = MagicMock()
    feature_set.enabled.return_value = True

    with patch("app.api.goals.router.get_features", return_value=feature_set):
        with TestClient(app) as client:
            yield client, tmp_path


@pytest.mark.asyncio
async def test_get_goal_plan_serves_the_workspace_list_over_the_branch_archive(
    test_client_fixture: tuple[TestClient, Path],
) -> None:
    """The list the agent reads and writes is the plan shown; the branch archive lags it until the turn is saved."""
    client, tmp_path = test_client_fixture
    chat_id = "session-branch-priority-1"

    workspace_svc = create_workspace_service(root_dir=tmp_path)
    workspace = await workspace_svc.get_or_create(session_id=f"chat_{chat_id}")
    workspace_root = workspace_svc.get_workspace_absolute_path(workspace)

    # 1. The list the running agent has just written
    write_todos_sync_to_workspace(
        workspace_root,
        TodoStore(
            goal="Live workspace goal",
            todos=[
                TodoItem(id="step_1", content="Explore repository", status=TodoStatus.COMPLETED),
                TodoItem(id="step_2", content="Refactor architecture", status=TodoStatus.IN_PROGRESS),
            ],
            revision=3,
        ),
        chat_id,
    )

    # 2. The plan archived with the last saved message of the branch
    branch_store = TodoStore(
        goal="Archived branch goal",
        todos=[TodoItem(id="old_1", content="Explore repository", status=TodoStatus.IN_PROGRESS)],
        revision=2,
    )
    branch_message = assistant_message(
        chat_id=chat_id,
        content="Plan updated",
        extra_data=saved_extra_data(branch_store),
    )

    with patch("app.config.settings.get_settings") as mock_settings:
        mock_settings.return_value.database.harness_dir = str(tmp_path)
        with patch("app.services.chat.chat_service.ChatService.get_all_messages", new_callable=AsyncMock) as mock_msgs:
            mock_msgs.return_value = [branch_message]

            response = client.get(f"/api/v1/goals/{chat_id}/plan")

        mock_msgs.assert_not_awaited()

    assert response.status_code == 200
    plan = response.json().get("plan")
    assert plan is not None
    assert plan["goal"] == "Live workspace goal"
    assert plan["revision"] == 3
    assert len(plan["steps"]) == 2
    assert plan["steps"][0]["step_id"] == "step_1"
    assert plan["steps"][1]["step_id"] == "step_2"
    assert plan["steps"][1]["status"] == "in_progress"


@pytest.mark.asyncio
async def test_forked_branches_isolation(test_client_fixture: tuple[TestClient, Path]) -> None:
    """Parent and child forked sessions retain independent plan states."""
    client, tmp_path = test_client_fixture
    parent_chat_id = "parent-session-1"
    child_chat_id = "child-session-fork-2"

    parent_store = TodoStore(
        goal="Base plan",
        todos=[TodoItem(id="init", content="Initial setup", status=TodoStatus.COMPLETED)],
        revision=1,
    )
    child_store = TodoStore(
        goal="Branch specialized plan",
        todos=[
            TodoItem(id="init", content="Initial setup", status=TodoStatus.COMPLETED),
            TodoItem(id="child_task", content="Fork specific experiment", status=TodoStatus.IN_PROGRESS),
        ],
        revision=2,
    )

    parent_msg = assistant_message(
        chat_id=parent_chat_id,
        content="",
        extra_data=saved_extra_data(parent_store),
    )
    child_msg = assistant_message(
        chat_id=child_chat_id,
        content="",
        extra_data=saved_extra_data(child_store),
    )

    async def fake_get_all_messages(session_id: str) -> list[MessageDTO]:
        if session_id == parent_chat_id:
            return [parent_msg]
        if session_id == child_chat_id:
            return [child_msg]
        return []

    with patch("app.config.settings.get_settings") as mock_settings:
        mock_settings.return_value.database.harness_dir = str(tmp_path)
        with patch("app.services.chat.chat_service.ChatService.get_all_messages", side_effect=fake_get_all_messages):
            resp_parent = client.get(f"/api/v1/goals/{parent_chat_id}/plan")
            resp_child = client.get(f"/api/v1/goals/{child_chat_id}/plan")

    assert resp_parent.status_code == 200
    assert len(resp_parent.json()["plan"]["steps"]) == 1
    assert resp_parent.json()["plan"]["steps"][0]["step_id"] == "init"

    assert resp_child.status_code == 200
    assert len(resp_child.json()["plan"]["steps"]) == 2
    assert resp_child.json()["plan"]["steps"][1]["step_id"] == "child_task"
