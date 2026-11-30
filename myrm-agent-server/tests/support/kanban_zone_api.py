"""The kanban routes on the real service and store, where each request says which trust zone it came from.

[INPUT]
- app.api.kanban.router::router (POS: the routes served)
- app.core.kanban.adapters.sqlalchemy_store::SqlAlchemyKanbanStore (POS: the store the service reads, written to directly to leave a task in a state a run would)
- app.services.kanban::KanbanService (POS: the real service behind the routes, reset for each test)

[OUTPUT]
- LOCAL, REMOTE, UNDESCRIBED, MANAGED: the request headers naming each zone (``UNDESCRIBED`` carries none)
- fresh_kanban_service, zone_client: context managers for an isolated service and a client that carries the zone
- create_board, create_task, create_external_task, stored_task, event_total: setup and reads through the routes
- in_review, record_failures: leave a task the way a finished or failed run of its agent would

[POS]
tests/support/kanban_zone_api.py
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.kanban.types import KanbanTask, TaskStatus
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.kanban.router import router as kanban_router
from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.services.kanban import KanbanService

LOCAL = {"x-test-zone": "local_trusted"}
REMOTE = {"x-test-zone": "remote_exposed"}
UNDESCRIBED = {"x-test-zone": "unknown"}
MANAGED = {"x-test-zone": "managed"}


class _ZoneMiddleware:
    """Stands in for the authentication middlewares: the ``x-test-zone`` header is the zone the connection came from."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            zone = dict(scope["headers"]).get(b"x-test-zone", b"local_trusted").decode()
            if zone != "unknown":
                scope.setdefault("state", {})["trust_zone"] = zone
        await self.app(scope, receive, send)


@contextmanager
def fresh_kanban_service() -> Iterator[None]:
    KanbanService._instance = None
    with patch.object(KanbanService, "_validate_agent_id", new_callable=AsyncMock):
        yield
    KanbanService._instance = None


@contextmanager
def zone_client() -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(kanban_router, prefix="/api/v1")
    app.add_middleware(_ZoneMiddleware)
    with TestClient(app) as test_client:
        yield test_client


def create_board(client: TestClient) -> str:
    response = client.post("/api/v1/kanban/boards", json={"name": "Board"})
    assert response.status_code == 201
    return str(response.json()["board_id"])


def create_task(client: TestClient, board: str, headers: dict[str, str] = LOCAL, **fields: object) -> dict[str, object]:
    response = client.post(f"/api/v1/kanban/boards/{board}/tasks", json={"title": "Fix it", **fields}, headers=headers)
    assert response.status_code == 201, response.text
    return dict(response.json())


def create_external_task(client: TestClient, board: str, **fields: object) -> str:
    return str(create_task(client, board, external_agent="claude", **fields)["task_id"])


def stored_task(client: TestClient, task_id: str) -> dict[str, object]:
    response = client.get(f"/api/v1/kanban/tasks/{task_id}")
    assert response.status_code == 200
    return dict(response.json())


def event_total(client: TestClient, task_id: str) -> int:
    return int(client.get(f"/api/v1/kanban/tasks/{task_id}/events", headers=LOCAL).json()["total"])


def _edit_stored(client: TestClient, task_id: str, edit: Callable[[KanbanTask], None]) -> None:
    """Change the task through the store the service reads, on the app's own loop."""

    async def apply() -> None:
        store = SqlAlchemyKanbanStore()
        task = await store.get_task(task_id)
        assert task is not None
        edit(task)
        await store.save_task(task)

    assert client.portal is not None
    client.portal.call(apply)


def in_review(client: TestClient, task_id: str) -> None:
    """Leave the task awaiting review, where a finished run puts it."""

    def edit(task: KanbanTask) -> None:
        task.status = TaskStatus.IN_REVIEW

    _edit_stored(client, task_id, edit)


def record_failures(client: TestClient, task_id: str, *, count: int, error: str) -> None:
    """Give the task the failures a run of its agent left behind."""

    def edit(task: KanbanTask) -> None:
        task.consecutive_failures = count
        task.error = error

    _edit_stored(client, task_id, edit)
