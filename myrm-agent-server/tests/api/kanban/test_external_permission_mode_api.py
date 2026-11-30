"""What a task's external agent may do without asking is chosen by the person when the task is made, and by nothing after.

[INPUT]
- app.api.kanban.router::router (POS: the routes under test, served on the real service and store)
- tests.support.kanban_zone_api (POS: the routes on the real service, each request carrying the zone it came from)

[OUTPUT]
Pins the contract of ``external_permission_mode`` over HTTP: a task is made asking first, a connection acting as the user
may let the agent act unasked as it creates the task and a remote one may not (a 409, like naming the agent), the mode
is stored and returned by the task and by the board's list, it needs an agent, a word that is not a mode is refused,
another agent starts asking again, and no edit lets an agent act unasked.

[POS]
tests/api/kanban/test_external_permission_mode_api.py
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tests.support.kanban_zone_api import (
    LOCAL,
    MANAGED,
    REMOTE,
    UNDESCRIBED,
    create_board,
    create_task,
    fresh_kanban_service,
    stored_task,
    zone_client,
)


@pytest.fixture(autouse=True)
def _fresh_service() -> Iterator[None]:
    with fresh_kanban_service():
        yield


@pytest.fixture
def client() -> Iterator[TestClient]:
    with zone_client() as test_client:
        yield test_client


@pytest.fixture
def board(client: TestClient) -> str:
    return create_board(client)


def _acting_task(client: TestClient, board: str) -> str:
    return str(create_task(client, board, external_agent="claude", external_permission_mode="allow_all")["task_id"])


class TestChoosing:
    def test_a_task_is_made_asking_first(self, client: TestClient, board: str) -> None:
        created = create_task(client, board, external_agent="claude")

        assert created["external_permission_mode"] == "safe"

    def test_a_task_that_names_no_agent_asks_first_too(self, client: TestClient, board: str) -> None:
        assert create_task(client, board)["external_permission_mode"] == "safe"

    def test_the_person_lets_the_agent_act_as_the_task_is_made(self, client: TestClient, board: str) -> None:
        task_id = _acting_task(client, board)

        assert stored_task(client, task_id)["external_permission_mode"] == "allow_all"
        listed = client.get(f"/api/v1/kanban/boards/{board}/tasks", headers=LOCAL).json()["items"]
        assert [task["external_permission_mode"] for task in listed] == ["allow_all"]

    def test_a_managed_deployment_may_let_the_agent_act_too(self, client: TestClient, board: str) -> None:
        created = create_task(client, board, MANAGED, external_agent="claude", external_permission_mode="allow_all")

        assert created["external_permission_mode"] == "allow_all"

    @pytest.mark.parametrize("headers", [REMOTE, UNDESCRIBED], ids=["remote", "no-zone"])
    def test_a_connection_acting_as_nobody_on_this_machine_cannot_let_the_agent_act(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        response = client.post(
            f"/api/v1/kanban/boards/{board}/tasks",
            json={"title": "Fix it", "external_agent": "claude", "external_permission_mode": "allow_all"},
            headers=headers,
        )

        assert response.status_code == 409
        assert client.get(f"/api/v1/kanban/boards/{board}/tasks", headers=LOCAL).json()["total"] == 0

    def test_letting_an_agent_act_needs_an_agent(self, client: TestClient, board: str) -> None:
        response = client.post(
            f"/api/v1/kanban/boards/{board}/tasks",
            json={"title": "Fix it", "external_permission_mode": "allow_all"},
            headers=LOCAL,
        )

        assert response.status_code == 400
        assert client.get(f"/api/v1/kanban/boards/{board}/tasks", headers=LOCAL).json()["total"] == 0

    @pytest.mark.parametrize("word", ["bypass", "ask", "ALLOW_ALL", ""])
    def test_a_word_that_is_not_a_mode_is_refused(self, client: TestClient, board: str, word: str) -> None:
        response = client.post(
            f"/api/v1/kanban/boards/{board}/tasks",
            json={"title": "Fix it", "external_agent": "claude", "external_permission_mode": word},
            headers=LOCAL,
        )

        assert response.status_code == 422


class TestChanging:
    def test_another_agent_starts_asking_again(self, client: TestClient, board: str) -> None:
        task_id = _acting_task(client, board)

        changed = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"external_agent": "codex"}, headers=LOCAL)

        assert (changed.json()["external_agent"], changed.json()["external_permission_mode"]) == ("codex", "safe")
        assert stored_task(client, task_id)["external_permission_mode"] == "safe"

    def test_going_back_to_the_worker_and_to_the_agent_again_still_asks(self, client: TestClient, board: str) -> None:
        task_id = _acting_task(client, board)

        client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"external_agent": None}, headers=LOCAL)
        back = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"external_agent": "claude"}, headers=LOCAL)

        assert (back.json()["external_agent"], back.json()["external_permission_mode"]) == ("claude", "safe")

    def test_an_edit_that_leaves_the_agent_alone_keeps_what_it_may_do(self, client: TestClient, board: str) -> None:
        task_id = _acting_task(client, board)

        edited = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"title": "Renamed"}, headers=LOCAL)

        assert edited.json()["external_permission_mode"] == "allow_all"

    def test_no_edit_lets_an_agent_act_unasked(self, client: TestClient, board: str) -> None:
        task_id = str(create_task(client, board, external_agent="claude")["task_id"])

        edited = client.patch(
            f"/api/v1/kanban/tasks/{task_id}",
            json={"title": "Renamed", "external_permission_mode": "allow_all"},
            headers=LOCAL,
        )

        assert edited.status_code == 200
        assert edited.json()["external_permission_mode"] == "safe"
        assert stored_task(client, task_id)["external_permission_mode"] == "safe"
