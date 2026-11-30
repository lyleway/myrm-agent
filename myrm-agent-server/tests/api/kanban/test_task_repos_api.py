"""A task is created with the repositories it works in, and every response names them.

[INPUT]
- app.api.kanban.router::router (POS: the routes under test, served on the real service and store)
- tests.support.kanban_zone_api (POS: the routes on the real service)

[OUTPUT]
Pins that a created task keeps its working folder, branch and further repositories in canonical form and in the order
given, that the board's task list carries the same three fields the task itself does, which lists are refused and why,
that a refused request stores nothing, and that the list cannot be changed after the task exists.

[POS]
tests/api/kanban/test_task_repos_api.py
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from app.api.kanban.extra_repos import MAX_EXTRA_REPOS
from tests.support.kanban_zone_api import LOCAL, create_board, create_task, fresh_kanban_service, zone_client

_API = "/api/v1/kanban"
HOME = str(Path.home())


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


def _folder(parent: Path, name: str) -> str:
    folder = parent / name
    folder.mkdir()
    return str(folder.resolve())


def _post(client: TestClient, board: str, **fields: object) -> Response:
    return client.post(f"{_API}/boards/{board}/tasks", json={"title": "Fix it", **fields}, headers=LOCAL)


def _refusal(response: Response) -> str:
    """The ``issue`` a 400 names for ``extra_repos``."""
    assert response.status_code == 400, response.text
    (detail,) = response.json()["detail"]["error"]["details"]
    assert detail["field"] == "extra_repos"
    return str(detail["issue"])


def _task_total(client: TestClient, board: str) -> int:
    return int(client.get(f"{_API}/boards/{board}/tasks").json()["total"])


class TestTheTaskNamesItsRepositories:
    def test_the_board_list_carries_the_folder_branch_and_further_repositories_of_each_task(
        self, client: TestClient, board: str, tmp_path: Path
    ) -> None:
        api, web = _folder(tmp_path, "api"), _folder(tmp_path, "web")
        created = create_task(client, board, workspace_path=api, branch="feature/x", extra_repos=[web])

        listed = client.get(f"{_API}/boards/{board}/tasks").json()["items"]

        assert [(t["workspace_path"], t["branch"], t["extra_repos"]) for t in listed] == [(api, "feature/x", [web])]
        fetched = client.get(f"{_API}/tasks/{created['task_id']}").json()
        assert (fetched["workspace_path"], fetched["branch"], fetched["extra_repos"]) == (api, "feature/x", [web])

    def test_the_further_repositories_are_kept_in_the_order_given(self, client: TestClient, board: str, tmp_path: Path) -> None:
        api, web, docs, infra = (_folder(tmp_path, name) for name in ("api", "web", "docs", "infra"))

        created = create_task(client, board, workspace_path=api, extra_repos=[infra, web, docs])

        assert created["extra_repos"] == [infra, web, docs]

    def test_a_folder_given_through_a_link_is_stored_as_the_folder_it_leads_to(
        self, client: TestClient, board: str, tmp_path: Path
    ) -> None:
        api, web = _folder(tmp_path, "api"), _folder(tmp_path, "web")
        link = tmp_path / "web-link"
        link.symlink_to(web)

        created = create_task(client, board, workspace_path=api, extra_repos=[str(link)])

        assert created["extra_repos"] == [os.path.realpath(web)]

    def test_the_default_folder_of_the_board_is_the_working_folder_the_further_repositories_extend(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        api, web = _folder(tmp_path, "api"), _folder(tmp_path, "web")
        with_default = client.post(f"{_API}/boards", json={"name": "Board", "default_workdir": api}).json()["board_id"]

        created = create_task(client, with_default, extra_repos=[web])

        assert (created["workspace_path"], created["extra_repos"]) == (None, [web])

    def test_a_task_that_names_none_spans_none(self, client: TestClient, board: str, tmp_path: Path) -> None:
        created = create_task(client, board, workspace_path=_folder(tmp_path, "api"))

        assert created["extra_repos"] == []
        assert create_task(client, board, extra_repos=[])["extra_repos"] == []

    def test_a_task_can_span_as_many_further_repositories_as_allowed(
        self, client: TestClient, board: str, tmp_path: Path
    ) -> None:
        api = _folder(tmp_path, "api")
        further = [_folder(tmp_path, f"repo-{index}") for index in range(MAX_EXTRA_REPOS)]

        assert create_task(client, board, workspace_path=api, extra_repos=further)["extra_repos"] == further


class TestListsThatAreRefused:
    def test_more_further_repositories_than_allowed_are_refused(self, client: TestClient, board: str, tmp_path: Path) -> None:
        api = _folder(tmp_path, "api")
        further = [_folder(tmp_path, f"repo-{index}") for index in range(MAX_EXTRA_REPOS + 1)]

        response = _post(client, board, workspace_path=api, extra_repos=further)

        assert _refusal(response) == "too_many"
        assert _task_total(client, board) == 0

    def test_further_repositories_without_a_working_folder_are_refused(
        self, client: TestClient, board: str, tmp_path: Path
    ) -> None:
        response = _post(client, board, extra_repos=[_folder(tmp_path, "web")])

        assert _refusal(response) == "needs_working_folder"
        assert _task_total(client, board) == 0

    @pytest.mark.parametrize(
        "further",
        [
            pytest.param(["{api}"], id="the-working-folder-itself"),
            pytest.param(["{api}/inside"], id="inside-the-working-folder"),
            pytest.param(["{root}"], id="holding-the-working-folder"),
            pytest.param(["{web}", "{web}"], id="the-same-folder-twice"),
            pytest.param(["{web}", "{web}/inside"], id="inside-an-earlier-one"),
            pytest.param(["{web}/inside", "{web}"], id="holding-an-earlier-one"),
        ],
    )
    def test_a_repository_that_repeats_or_holds_another_one_is_refused(
        self, client: TestClient, board: str, tmp_path: Path, further: list[str]
    ) -> None:
        api, web = _folder(tmp_path, "api"), _folder(tmp_path, "web")
        (Path(api) / "inside").mkdir()
        (Path(web) / "inside").mkdir()

        response = _post(
            client,
            board,
            workspace_path=api,
            extra_repos=[entry.format(api=api, web=web, root=str(tmp_path.resolve())) for entry in further],
        )

        assert _refusal(response) == "overlapping_repos"
        assert _task_total(client, board) == 0

    @pytest.mark.parametrize(
        ("entry", "issue"),
        [
            (HOME, "too_broad"),
            ("/", "too_broad"),
            (os.path.join(HOME, ".ssh"), "dangerous"),
            ("relative/dir", "not_absolute"),
            ("{missing}", "not_a_directory"),
            ("{file}", "not_a_directory"),
        ],
    )
    def test_a_folder_the_workspace_gate_refuses_is_refused(
        self, client: TestClient, board: str, tmp_path: Path, entry: str, issue: str
    ) -> None:
        file = tmp_path / "notes.txt"
        file.write_text("not a folder", encoding="utf-8")

        response = _post(
            client,
            board,
            workspace_path=_folder(tmp_path, "api"),
            extra_repos=[entry.format(missing=tmp_path / "missing", file=file)],
        )

        assert _refusal(response) == issue
        assert _task_total(client, board) == 0

    def test_a_single_entry_that_is_too_long_is_refused_before_it_is_looked_at(
        self, client: TestClient, board: str, tmp_path: Path
    ) -> None:
        response = _post(client, board, workspace_path=_folder(tmp_path, "api"), extra_repos=["/" + "a" * 1024])

        assert response.status_code == 422
        assert _task_total(client, board) == 0


class TestTheListIsFixedWhenTheTaskIsCreated:
    def test_an_update_neither_changes_nor_drops_the_further_repositories(
        self, client: TestClient, board: str, tmp_path: Path
    ) -> None:
        api, web, docs = (_folder(tmp_path, name) for name in ("api", "web", "docs"))
        created = create_task(client, board, workspace_path=api, extra_repos=[web])

        response = client.patch(
            f"{_API}/tasks/{created['task_id']}", json={"title": "Fix it properly", "extra_repos": [docs]}, headers=LOCAL
        )

        assert response.status_code == 200, response.text
        assert response.json()["title"] == "Fix it properly"
        assert response.json()["extra_repos"] == [web]
        assert client.get(f"{_API}/tasks/{created['task_id']}").json()["extra_repos"] == [web]
