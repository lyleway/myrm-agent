"""A kanban task can run on an external agent of the user, and only a connection acting as the user can direct it.

[INPUT]
- app.api.kanban.router::router (POS: the routes under test, served on the real service and store)
- app.api.kanban.routes.external_agent_gate (POS: refuses a connection the agent's own shell tool is closed to)
- tests.support.kanban_zone_api (POS: the routes on the real service, each request carrying the zone it came from)

[OUTPUT]
Pins the contract of ``external_agent`` over HTTP: it is stored and returned, never combined with what shapes the built-in
worker, cleared by null; a remote connection can neither assign it nor change what a task on it is told (its own fields,
a comment, a dependency), a connection with no recorded zone is refused the same way, the refusal is a 409 (a 403 would
sign the web client out), a trusted connection is answered without a task being read, and scheduling stays open to all.
The availability answer a client asks before offering the choice follows the very same decision.

[POS]
tests/api/kanban/test_external_agent_api.py
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection

from app.api.kanban.routes.external_agent_gate import require_host_trust_to_direct
from app.services.kanban.race_orchestrator import LaneSpec
from tests.support.kanban_zone_api import (
    LOCAL,
    MANAGED,
    REMOTE,
    UNDESCRIBED,
    create_board,
    create_external_task,
    create_task,
    event_total,
    fresh_kanban_service,
    record_failures,
    stored_task,
    zone_client,
)

_GATE = "app.api.kanban.routes.external_agent_gate"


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


class TestAvailability:
    """A client offers the executor choice only where assigning would not be refused, so none is ever sent to a refusal."""

    @pytest.mark.parametrize(
        ("headers", "available"),
        [(LOCAL, True), (MANAGED, True), (REMOTE, False), (UNDESCRIBED, False)],
        ids=["local", "managed", "remote", "no-zone"],
    )
    def test_the_answer_is_the_decision_assigning_would_get(
        self, client: TestClient, board: str, headers: dict[str, str], available: bool
    ) -> None:
        answer = client.get("/api/v1/kanban/external-agents/availability", headers=headers)
        assigned = client.post(
            f"/api/v1/kanban/boards/{board}/tasks", json={"title": "Fix it", "external_agent": "claude"}, headers=headers
        )

        assert answer.status_code == 200
        assert answer.json() == {"available": available}
        assert (assigned.status_code == 201) is available


class TestAssigning:
    def test_a_task_is_created_on_an_external_agent_from_this_machine(self, client: TestClient, board: str) -> None:
        created = create_task(client, board, external_agent="  claude ")

        assert created["external_agent"] == "claude"
        assert stored_task(client, str(created["task_id"]))["external_agent"] == "claude"

    def test_a_task_from_a_managed_deployment_may_name_one_too(self, client: TestClient, board: str) -> None:
        assert create_task(client, board, MANAGED, external_agent="claude")["external_agent"] == "claude"

    @pytest.mark.parametrize("headers", [REMOTE, UNDESCRIBED], ids=["remote", "no-zone"])
    def test_a_connection_acting_as_nobody_on_this_machine_cannot_name_one(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        response = client.post(
            f"/api/v1/kanban/boards/{board}/tasks", json={"title": "Fix it", "external_agent": "claude"}, headers=headers
        )

        assert response.status_code == 409
        assert client.get(f"/api/v1/kanban/boards/{board}/tasks", headers=LOCAL).json()["total"] == 0

    @pytest.mark.parametrize("headers", [REMOTE, UNDESCRIBED], ids=["remote", "no-zone"])
    def test_every_other_task_is_still_created_from_any_connection(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        assert create_task(client, board, headers)["external_agent"] is None

    @pytest.mark.parametrize(
        "fields",
        [
            {"external_agent": "claude", "agent_id": "writer"},
            {"external_agent": "claude", "goal_mode": True},
            {"external_agent": "   "},
        ],
        ids=["agent", "goal-mode", "blank-name"],
    )
    def test_the_agent_is_not_combined_with_what_shapes_the_built_in_worker(
        self, client: TestClient, board: str, fields: dict[str, object]
    ) -> None:
        response = client.post(f"/api/v1/kanban/boards/{board}/tasks", json={"title": "Fix it", **fields}, headers=LOCAL)

        assert response.status_code == 400

    def test_a_name_longer_than_a_column_holds_is_refused(self, client: TestClient, board: str) -> None:
        response = client.post(
            f"/api/v1/kanban/boards/{board}/tasks", json={"title": "Fix it", "external_agent": "a" * 256}, headers=LOCAL
        )

        assert response.status_code == 422


class TestChanging:
    def test_a_task_is_put_on_an_external_agent_and_taken_off_again(self, client: TestClient, board: str) -> None:
        task_id = str(create_task(client, board)["task_id"])

        on = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"external_agent": "codex"}, headers=LOCAL)
        off = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"external_agent": None}, headers=LOCAL)

        assert (on.status_code, on.json()["external_agent"]) == (200, "codex")
        assert (off.status_code, off.json()["external_agent"]) == (200, None)

    def test_an_edit_that_leaves_the_agent_alone_keeps_it(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board)

        edited = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"title": "Renamed"}, headers=LOCAL)

        assert edited.json()["external_agent"] == "claude"

    def test_switching_to_a_worker_agent_clears_the_external_agent_in_the_same_edit(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board)

        refused = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"agent_id": "writer"}, headers=LOCAL)
        switched = client.patch(
            f"/api/v1/kanban/tasks/{task_id}", json={"agent_id": "writer", "external_agent": None}, headers=LOCAL
        )

        assert refused.status_code == 400
        assert (switched.json()["agent_id"], switched.json()["external_agent"]) == ("writer", None)

    def test_changing_the_agent_clears_the_failures_that_blocked_the_old_one(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board)
        record_failures(client, task_id, count=3, error="The external agent isn't available here")

        kept = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"title": "Renamed"}, headers=LOCAL).json()
        changed = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"external_agent": "codex"}, headers=LOCAL).json()

        assert (kept["consecutive_failures"], kept["error"]) == (3, "The external agent isn't available here")
        assert (changed["consecutive_failures"], changed["error"]) == (0, "")

    def test_a_remote_connection_cannot_put_a_task_on_one(self, client: TestClient, board: str) -> None:
        task_id = str(create_task(client, board)["task_id"])

        refused = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"external_agent": "claude"}, headers=REMOTE)

        assert refused.status_code == 409
        assert stored_task(client, task_id)["external_agent"] is None


class TestDirecting:
    """What a task on an external agent is told is what its agent runs as the user: only a connection acting as the user may write it."""

    @pytest.mark.parametrize(
        "fields",
        [{"title": "Other work"}, {"description": "Run this instead"}, {"external_agent": None}],
        ids=["title", "description", "unassign"],
    )
    def test_a_remote_connection_cannot_change_a_task_on_an_external_agent(
        self, client: TestClient, board: str, fields: dict[str, object]
    ) -> None:
        task_id = create_external_task(client, board)

        refused = client.patch(f"/api/v1/kanban/tasks/{task_id}", json=fields, headers=REMOTE)

        assert refused.status_code == 409
        assert stored_task(client, task_id)["title"] == "Fix it"
        assert stored_task(client, task_id)["external_agent"] == "claude"

    def test_a_remote_connection_cannot_comment_on_one(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board)

        before = event_total(client, task_id)

        refused = client.post(f"/api/v1/kanban/tasks/{task_id}/comments", json={"body": "Also drop the table"}, headers=REMOTE)

        assert refused.status_code == 409
        assert event_total(client, task_id) == before

    def test_a_remote_connection_cannot_put_a_task_before_one(self, client: TestClient, board: str) -> None:
        child = create_external_task(client, board)
        parent = str(create_task(client, board, title="Parent")["task_id"])

        refused = client.post(f"/api/v1/kanban/tasks/{child}/dependencies", json={"parent_task_id": parent}, headers=REMOTE)

        assert refused.status_code == 409

    def test_this_machine_directs_it_freely(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board)
        parent = str(create_task(client, board, title="Parent")["task_id"])

        edited = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"title": "Other work"}, headers=LOCAL)
        commented = client.post(f"/api/v1/kanban/tasks/{task_id}/comments", json={"body": "Also add a test"}, headers=LOCAL)
        ordered = client.post(f"/api/v1/kanban/tasks/{task_id}/dependencies", json={"parent_task_id": parent}, headers=LOCAL)

        assert (edited.status_code, commented.status_code, ordered.status_code) == (200, 201, 201)

    def test_a_remote_connection_still_works_on_every_other_task(self, client: TestClient, board: str) -> None:
        task_id = str(create_task(client, board)["task_id"])

        edited = client.patch(f"/api/v1/kanban/tasks/{task_id}", json={"title": "Other work"}, headers=REMOTE)
        commented = client.post(f"/api/v1/kanban/tasks/{task_id}/comments", json={"body": "Also add a test"}, headers=REMOTE)

        assert (edited.status_code, commented.status_code) == (200, 201)

    def test_a_remote_connection_can_still_schedule_a_task_on_an_external_agent(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board, initial_status="backlog")

        moved = client.post(f"/api/v1/kanban/tasks/{task_id}/move", json={"status": "ready"}, headers=REMOTE)

        assert moved.status_code == 200
        assert moved.json()["external_agent"] == "claude"


class TestBulkReassign:
    def test_reassigning_an_external_task_to_an_agent_ends_its_run_there(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board)

        response = client.post(
            f"/api/v1/kanban/boards/{board}/tasks/bulk-action",
            json={"action": "reassign", "task_ids": [task_id], "params": {"agent_id": "writer"}},
            headers=LOCAL,
        )

        assert response.json()["succeeded"] == 1
        stored = stored_task(client, task_id)
        assert (stored["agent_id"], stored["external_agent"]) == ("writer", None)

    def test_unassigning_keeps_the_external_agent(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board)

        response = client.post(
            f"/api/v1/kanban/boards/{board}/tasks/bulk-action",
            json={"action": "reassign", "task_ids": [task_id], "params": {"agent_id": ""}},
            headers=LOCAL,
        )

        assert response.json()["succeeded"] == 1
        assert stored_task(client, task_id)["external_agent"] == "claude"


class TestRace:
    @pytest.fixture
    def started(self) -> Iterator[AsyncMock]:
        outcome = {
            "parent_task_id": "t1",
            "lane_ids": ["l1", "l2"],
            "estimate": {"lanes": 2, "per_lane_avg_tokens": 0, "total_tokens": 0, "based_on_completed_tasks": 0},
        }
        with patch("app.api.kanban.routes.race.start_race", new=AsyncMock(return_value=outcome)) as start:
            yield start

    @staticmethod
    def _lanes(*external: str | None) -> dict[str, object]:
        return {"lanes": [{"external_agent": name} for name in external], "confirm_cost": True}

    def test_a_lane_names_the_external_agent_it_runs_on(self, client: TestClient, board: str, started: AsyncMock) -> None:
        response = client.post(f"/api/v1/kanban/boards/{board}/tasks/t1/race", json=self._lanes("claude", None), headers=LOCAL)

        assert response.status_code == 201
        lanes = started.await_args.args[3]
        assert [lane.external_agent for lane in lanes] == ["claude", None]
        assert all(isinstance(lane, LaneSpec) for lane in lanes)

    def test_a_remote_connection_cannot_race_an_external_agent(self, client: TestClient, board: str, started: AsyncMock) -> None:
        response = client.post(f"/api/v1/kanban/boards/{board}/tasks/t1/race", json=self._lanes("claude", None), headers=REMOTE)

        assert response.status_code == 409
        started.assert_not_awaited()

    def test_a_remote_connection_still_races_the_built_in_worker(
        self, client: TestClient, board: str, started: AsyncMock
    ) -> None:
        response = client.post(f"/api/v1/kanban/boards/{board}/tasks/t1/race", json=self._lanes(None, None), headers=REMOTE)

        assert response.status_code == 201

    def test_a_lane_that_pairs_the_agent_with_a_worker_setting_is_a_bad_request(
        self, client: TestClient, board: str, started: AsyncMock
    ) -> None:
        lanes = {"lanes": [{"external_agent": "claude", "agent_id": "writer"}, {}], "confirm_cost": True}

        response = client.post(f"/api/v1/kanban/boards/{board}/tasks/t1/race", json=lanes, headers=LOCAL)

        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "bad_lane_executor"
        started.assert_not_awaited()


class TestGate:
    """The decision itself, asked without a request, against a service that fails the test the moment a task is read."""

    @staticmethod
    def _connection(zone: str | None) -> HTTPConnection:
        return HTTPConnection({"type": "http", "headers": [], "state": {} if zone is None else {"trust_zone": zone}})

    @staticmethod
    @contextmanager
    def _service_that_reads_no_task() -> Iterator[None]:
        service = AsyncMock()
        service.get_task.side_effect = AssertionError("read a task")
        with patch(f"{_GATE}.get_kanban_service", return_value=service):
            yield

    @pytest.mark.asyncio
    async def test_a_trusted_connection_is_answered_without_reading_any_task(self) -> None:
        with self._service_that_reads_no_task():
            await require_host_trust_to_direct(self._connection("local_trusted"), "t1", "t2")

    @pytest.mark.asyncio
    async def test_assigning_from_a_remote_connection_is_refused_without_reading_any_task(self) -> None:
        with self._service_that_reads_no_task(), pytest.raises(HTTPException) as refused:
            await require_host_trust_to_direct(self._connection("remote_exposed"), "t1", assigning=True)

        assert refused.value.status_code == 409

    @pytest.mark.asyncio
    async def test_a_remote_connection_that_names_no_task_changes_nothing_on_an_agent(self) -> None:
        with self._service_that_reads_no_task():
            await require_host_trust_to_direct(self._connection("remote_exposed"))

    @pytest.mark.asyncio
    async def test_a_task_that_does_not_exist_is_not_the_gates_to_refuse(self) -> None:
        service = AsyncMock()
        service.get_task.return_value = None
        with patch(f"{_GATE}.get_kanban_service", return_value=service):
            await require_host_trust_to_direct(self._connection("remote_exposed"), "missing")
