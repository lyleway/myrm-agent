"""API/DTO strict validation for `completion_criteria` on create and update.

[INPUT]
- app.api.kanban.router::router (POS: REST endpoints under test)
- app.api.kanban.schemas::TaskCreate, TaskUpdate (POS: DTO validation boundary)

[OUTPUT]
Pins create/update rejection of explicit empty/mixed bad criteria and metadata/metadata_patch overrides, and the
UNSET vs explicit-null distinction on PATCH.

[POS]
tests/api/kanban/test_completion_criteria_validation.py
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.kanban.router import router as kanban_router
from app.api.kanban.schemas import TaskCreate, TaskUpdate
from app.services.kanban import KanbanService

_INVALID_CRITERIA: tuple[object, ...] = (
    [],
    "",
    "   ",
    [{"type": "unknown"}],
    [{"type": "semantic", "criteria": "ok"}, {"type": "shell", "command": " "}],
    [{"type": "semantic", "criteria": "ok"}, {"type": "shell", "command": "ls", "timeout_seconds": "60"}],
    [{"type": "semantic", "criteria": "ok"}, {"type": "shell", "command": "ls", "timeout_seconds": True}],
    ["ok", "   "],
)


@pytest.fixture(autouse=True)
def _reset_singleton() -> None:
    KanbanService._instance = None
    yield
    KanbanService._instance = None


@pytest.fixture(autouse=True)
def _skip_agent_validation() -> None:
    with patch.object(KanbanService, "_validate_agent_id", new_callable=AsyncMock):
        yield


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(kanban_router, prefix="/api/v1")
    with TestClient(app) as c:
        yield c


def _create_board(client: TestClient) -> str:
    resp = client.post("/api/v1/kanban/boards", json={"name": "CriteriaValidation"})
    assert resp.status_code == 201
    return str(resp.json()["board_id"])


def _create_task(client: TestClient, board_id: str, body: dict[str, object]) -> str:
    resp = client.post(f"/api/v1/kanban/boards/{board_id}/tasks", json={"title": "Task", **body})
    assert resp.status_code == 201
    return str(resp.json()["task_id"])


@pytest.mark.parametrize("bad_value", _INVALID_CRITERIA)
def test_create_rejects_invalid_criteria(client: TestClient, bad_value: object) -> None:
    board_id = _create_board(client)

    resp = client.post(
        f"/api/v1/kanban/boards/{board_id}/tasks",
        json={"title": "Bad", "completion_criteria": bad_value},
    )

    assert resp.status_code in (400, 422)


@pytest.mark.parametrize("bad_value", _INVALID_CRITERIA)
def test_update_rejects_invalid_criteria(client: TestClient, bad_value: object) -> None:
    board_id = _create_board(client)
    task_id = _create_task(client, board_id, {"completion_criteria": "keep me"})

    resp = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"completion_criteria": bad_value})

    assert resp.status_code in (400, 422)
    assert client.get(f"/api/v1/kanban/tasks/{task_id}").json()["completion_criteria"] == "keep me"


def test_dto_rejects_empty_criteria_but_allows_null() -> None:
    with pytest.raises(ValidationError):
        TaskCreate(title="Bad", completion_criteria=[])
    with pytest.raises(ValidationError):
        TaskUpdate(completion_criteria="   ")
    assert TaskCreate(title="Null", completion_criteria=None).completion_criteria is None
    assert TaskUpdate(completion_criteria=None).completion_criteria is None


def test_create_rejects_metadata_criteria_override(client: TestClient) -> None:
    board_id = _create_board(client)

    resp = client.post(
        f"/api/v1/kanban/boards/{board_id}/tasks",
        json={"title": "MetaOverride", "completion_criteria": "real", "metadata": {"completion_criteria": "fake"}},
    )

    assert resp.status_code == 400
    listed = client.get(f"/api/v1/kanban/boards/{board_id}/tasks").json()["items"]
    assert listed == []


def test_update_rejects_metadata_criteria_override(client: TestClient) -> None:
    board_id = _create_board(client)
    task_id = _create_task(client, board_id, {"completion_criteria": "real"})

    resp = client.patch(
        f"/api/v1/kanban/tasks/{task_id}",
        json={"metadata": {"completion_criteria": "fake"}},
    )

    assert resp.status_code == 400
    assert client.get(f"/api/v1/kanban/tasks/{task_id}").json()["completion_criteria"] == "real"


def test_patch_unset_vs_explicit_null_clear(client: TestClient) -> None:
    board_id = _create_board(client)
    task_id = _create_task(client, board_id, {"completion_criteria": "keep me"})

    renamed = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"title": "Renamed"})
    assert renamed.status_code == 200
    assert renamed.json()["completion_criteria"] == "keep me"

    cleared = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"completion_criteria": None})
    assert cleared.status_code == 200
    assert cleared.json()["completion_criteria"] is None
