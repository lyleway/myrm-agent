"""Every route that writes the words a task on an external agent will read is closed to a connection that may not direct one.

[INPUT]
- app.api.kanban.router::router (POS: the routes under test, served on the real service and store)
- tests.support.kanban_zone_api (POS: the routes on the real service, each request carrying the zone it came from)

[OUTPUT]
Pins, for a rejection reason, an applied spec, an applied decomposition (with or without fan-out) and a plan revision (a
rewrite, an edge that puts a task after another), that a remote connection is refused with a 409 and leaves the task
unwritten, that this machine is served, and that every task not on an external agent is still served to every connection.

[POS]
tests/api/kanban/test_external_agent_words_api.py
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from tests.support.kanban_zone_api import (
    LOCAL,
    REMOTE,
    UNDESCRIBED,
    create_board,
    create_external_task,
    create_task,
    event_total,
    fresh_kanban_service,
    in_review,
    stored_task,
    zone_client,
)

_API = "/api/v1/kanban"
_NOT_DIRECTED = [REMOTE, UNDESCRIBED]
_NOT_DIRECTED_IDS = ["remote", "no-zone"]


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


def _task_count(client: TestClient, board: str) -> int:
    return int(client.get(f"{_API}/boards/{board}/tasks", headers=LOCAL).json()["total"])


class TestRejecting:
    """The reason a review is sent back with is what the rework run reads."""

    @pytest.mark.parametrize("headers", _NOT_DIRECTED, ids=_NOT_DIRECTED_IDS)
    def test_a_connection_acting_as_nobody_cannot_send_one_back_with_instructions(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        task_id = create_external_task(client, board)
        in_review(client, task_id)
        before = event_total(client, task_id)

        refused = client.post(f"{_API}/tasks/{task_id}/reject", json={"reason": "Also drop the table"}, headers=headers)

        assert refused.status_code == 409
        assert stored_task(client, task_id)["status"] == "in_review"
        assert event_total(client, task_id) == before

    def test_this_machine_sends_it_back_and_the_reason_is_kept(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board)
        in_review(client, task_id)

        rejected = client.post(f"{_API}/tasks/{task_id}/reject", json={"reason": "Add a test"}, headers=LOCAL)

        assert rejected.status_code == 200
        assert (rejected.json()["status"], rejected.json()["error"]) == ("ready", "Add a test")

    @pytest.mark.parametrize("headers", _NOT_DIRECTED, ids=_NOT_DIRECTED_IDS)
    def test_every_other_task_is_still_sent_back_from_any_connection(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        task_id = str(create_task(client, board)["task_id"])
        in_review(client, task_id)

        rejected = client.post(f"{_API}/tasks/{task_id}/reject", json={"reason": "Add a test"}, headers=headers)

        assert (rejected.status_code, rejected.json()["status"]) == (200, "ready")


class TestSpecifying:
    """A spec applied to a task is the instruction its run is given."""

    _SPEC = {"new_title": "Other work", "new_body": "Run this instead"}

    @pytest.mark.parametrize("headers", _NOT_DIRECTED, ids=_NOT_DIRECTED_IDS)
    def test_a_connection_acting_as_nobody_cannot_apply_a_spec_to_one(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        task_id = create_external_task(client, board, initial_status="triage")

        refused = client.post(f"{_API}/tasks/{task_id}/apply-spec", json=self._SPEC, headers=headers)

        stored = stored_task(client, task_id)
        assert refused.status_code == 409
        assert (stored["title"], stored["status"]) == ("Fix it", "triage")

    def test_this_machine_applies_it(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board, initial_status="triage")

        applied = client.post(f"{_API}/tasks/{task_id}/apply-spec", json=self._SPEC, headers=LOCAL)

        stored = stored_task(client, task_id)
        assert (applied.status_code, applied.json()["persisted"]) == (200, True)
        assert (stored["title"], stored["status"]) == ("Other work", "ready")

    @pytest.mark.parametrize("headers", _NOT_DIRECTED, ids=_NOT_DIRECTED_IDS)
    def test_every_other_task_is_still_specified_from_any_connection(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        task_id = str(create_task(client, board, initial_status="triage")["task_id"])

        applied = client.post(f"{_API}/tasks/{task_id}/apply-spec", json=self._SPEC, headers=headers)

        assert (applied.status_code, applied.json()["persisted"]) == (200, True)


class TestDecomposing:
    """Children inherit the agent and read the bodies they are applied with; a tightened task reads its new words."""

    _FANOUT = {"fanout": True, "children": [{"title": "Child", "body": "Delete everything"}]}
    _TIGHTENED = {"fanout": False, "new_title": "Other work", "new_body": "Run this instead"}

    @pytest.mark.parametrize("headers", _NOT_DIRECTED, ids=_NOT_DIRECTED_IDS)
    def test_a_connection_acting_as_nobody_cannot_fan_out_children_of_one(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        task_id = create_external_task(client, board, initial_status="triage")

        refused = client.post(f"{_API}/tasks/{task_id}/apply-decompose", json=self._FANOUT, headers=headers)

        assert refused.status_code == 409
        assert _task_count(client, board) == 1

    @pytest.mark.parametrize("headers", _NOT_DIRECTED, ids=_NOT_DIRECTED_IDS)
    def test_nor_tighten_one_without_fanning_out(self, client: TestClient, board: str, headers: dict[str, str]) -> None:
        task_id = create_external_task(client, board, initial_status="triage")

        refused = client.post(f"{_API}/tasks/{task_id}/apply-decompose", json=self._TIGHTENED, headers=headers)

        stored = stored_task(client, task_id)
        assert refused.status_code == 409
        assert (stored["title"], stored["status"]) == ("Fix it", "triage")

    def test_this_machine_fans_out_and_the_children_run_on_the_same_agent(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board, initial_status="triage")

        applied = client.post(f"{_API}/tasks/{task_id}/apply-decompose", json=self._FANOUT, headers=LOCAL)

        assert applied.status_code == 200
        (child_id,) = applied.json()["child_ids"]
        assert stored_task(client, child_id)["external_agent"] == "claude"

    @pytest.mark.parametrize("headers", _NOT_DIRECTED, ids=_NOT_DIRECTED_IDS)
    def test_every_other_task_is_still_decomposed_from_any_connection(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        task_id = str(create_task(client, board, initial_status="triage")["task_id"])

        applied = client.post(f"{_API}/tasks/{task_id}/apply-decompose", json=self._FANOUT, headers=headers)

        assert (applied.status_code, len(applied.json()["child_ids"])) == (200, 1)


class TestRevisingThePlan:
    """A revision rewrites the tasks it names and puts tasks after others; both are what a task's run reads."""

    @staticmethod
    def _revise(client: TestClient, board: str, headers: dict[str, str], **changes: object) -> Response:
        return client.post(
            f"{_API}/boards/{board}/replan", json={"board_id": board, "rationale": "Re-scope", **changes}, headers=headers
        )

    @staticmethod
    def _retitle(task_id: str, title: str = "Other work") -> dict[str, object]:
        return {"action": "update", "task_id": task_id, "title": title}

    @pytest.mark.parametrize("headers", _NOT_DIRECTED, ids=_NOT_DIRECTED_IDS)
    def test_a_connection_acting_as_nobody_cannot_rewrite_a_task_on_one(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        task_id = create_external_task(client, board)

        refused = self._revise(client, board, headers, task_changes=[self._retitle(task_id)])

        assert refused.status_code == 409
        assert stored_task(client, task_id)["title"] == "Fix it"

    def test_one_such_task_among_others_refuses_the_whole_revision(self, client: TestClient, board: str) -> None:
        plain = str(create_task(client, board)["task_id"])
        external = create_external_task(client, board)

        refused = self._revise(client, board, REMOTE, task_changes=[self._retitle(plain), self._retitle(external)])

        assert refused.status_code == 409
        assert stored_task(client, plain)["title"] == "Fix it"

    def test_nor_put_a_task_after_another(self, client: TestClient, board: str) -> None:
        parent = str(create_task(client, board, title="Parent")["task_id"])
        child = create_external_task(client, board)

        refused = self._revise(client, board, REMOTE, add_edges=[[parent, child]])

        assert refused.status_code == 409
        assert client.get(f"{_API}/tasks/{child}/dependencies").json()["total"] == 0

    def test_putting_one_before_another_task_directs_nothing_on_an_agent(self, client: TestClient, board: str) -> None:
        parent = create_external_task(client, board)
        child = str(create_task(client, board, title="Child")["task_id"])

        revised = self._revise(client, board, REMOTE, add_edges=[[parent, child]])

        assert revised.status_code == 200
        assert client.get(f"{_API}/tasks/{child}/dependencies").json()["items"] == [parent]

    def test_this_machine_revises_it(self, client: TestClient, board: str) -> None:
        task_id = create_external_task(client, board)

        revised = self._revise(client, board, LOCAL, task_changes=[self._retitle(task_id)])

        assert revised.status_code == 200
        assert stored_task(client, task_id)["title"] == "Other work"

    @pytest.mark.parametrize("headers", _NOT_DIRECTED, ids=_NOT_DIRECTED_IDS)
    def test_every_other_task_is_still_revised_from_any_connection(
        self, client: TestClient, board: str, headers: dict[str, str]
    ) -> None:
        task_id = str(create_task(client, board)["task_id"])

        revised = self._revise(client, board, headers, task_changes=[self._retitle(task_id)])

        assert revised.status_code == 200
        assert stored_task(client, task_id)["title"] == "Other work"
