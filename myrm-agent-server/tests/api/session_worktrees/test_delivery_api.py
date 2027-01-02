"""The session worktree API: pushing a copy's branch and opening a pull request, and who may.

[INPUT]
- app.api.session_worktrees (POS: the routes under test, served with the application's error handlers)
- a bare repository on disk standing in for the remote (POS: see conftest)

[OUTPUT]
- Coverage that a push goes where the person was shown and nowhere else, that every delivery route is closed to a
  connection the server does not trust with the machine's shell and to a hosted deployment (with the reason), that the list
  tells the panel which, and that the user's setup command runs for a trusted connection only

[POS]
Delivery uses the git account and ``gh`` login of whoever owns the machine, so the gate is tested on every route, not on one.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.services.workspace.session_worktree import gate
from app.services.workspace.session_worktree.settings import WorktreeSetup
from tests.support.session_worktree_api import PREFIX, reason_of
from tests.support.session_worktree_kit import ChatFactory, GitRunner, RepoFactory

pytestmark = pytest.mark.usefixtures("stored")

_REMOTE = {"x-test-zone": "remote_exposed"}


async def _isolated(
    client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
) -> tuple[str, Path, dict[str, str]]:
    repo = make_repo("app")
    chat_id = await make_chat(workspace=repo)
    created = await client.post(f"{PREFIX}/chats/{chat_id}")
    assert created.status_code == 200, created.text
    return chat_id, repo, created.json()["worktrees"][0]


class TestDelivering:
    async def test_a_push_goes_to_the_remote_the_person_was_shown(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, bare_remote: Path
    ) -> None:
        chat_id, repo, worktree = await _isolated(client, make_repo, make_chat)
        git(repo, "remote", "add", "origin", str(bare_remote))
        (Path(worktree["path"]) / "new.txt").write_text("new\n", encoding="utf-8")
        commit = await client.post(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/commit", json={"message": "Add new.txt"})
        base = f"{PREFIX}/chats/{chat_id}/{worktree['id']}"

        shown = await client.get(f"{base}/push-target")
        pushed = await client.post(f"{base}/push", json={"expected_url": shown.json()["url"]})

        assert shown.status_code == 200 and shown.json()["remote"] == "origin"
        assert pushed.status_code == 200
        assert git(bare_remote, "rev-parse", f"refs/heads/{worktree['branch']}") == commit.json()["sha"]

    async def test_a_push_to_a_remote_that_changed_since_is_refused_and_pushes_nothing(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, bare_remote: Path
    ) -> None:
        chat_id, repo, worktree = await _isolated(client, make_repo, make_chat)
        git(repo, "remote", "add", "origin", str(bare_remote))

        response = await client.post(
            f"{PREFIX}/chats/{chat_id}/{worktree['id']}/push", json={"expected_url": "https://example.com/other/repo.git"}
        )

        assert response.status_code == 409
        assert reason_of(response.json()) == "remote-changed"
        assert git(bare_remote, "branch", "--list") == ""

    async def test_without_a_remote_the_push_target_says_so(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id, _, worktree = await _isolated(client, make_repo, make_chat)

        response = await client.get(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/push-target")

        assert response.status_code == 409
        assert reason_of(response.json()) == "no-remote"

    async def test_pushing_an_lfs_repository_is_refused_with_409_and_pushes_nothing(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, bare_remote: Path
    ) -> None:
        chat_id, repo, worktree = await _isolated(client, make_repo, make_chat)
        git(repo, "remote", "add", "origin", str(bare_remote))
        (Path(worktree["path"]) / ".gitattributes").write_text("*.bin filter=lfs diff=lfs merge=lfs -text\n", encoding="utf-8")
        commit = await client.post(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/commit", json={"message": "Add LFS"})
        assert commit.status_code == 200
        base = f"{PREFIX}/chats/{chat_id}/{worktree['id']}"
        shown = await client.get(f"{base}/push-target")

        response = await client.post(f"{base}/push", json={"expected_url": shown.json()["url"]})

        assert response.status_code == 409
        assert reason_of(response.json()) == "lfs-unsupported"
        assert git(bare_remote, "branch", "--list") == ""

    async def test_a_pull_request_that_cannot_be_opened_answers_with_the_reason_and_no_url(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, bare_remote: Path
    ) -> None:
        chat_id, repo, worktree = await _isolated(client, make_repo, make_chat)
        git(repo, "remote", "add", "origin", str(bare_remote))

        response = await client.post(
            f"{PREFIX}/chats/{chat_id}/{worktree['id']}/pull-request", json={"title": "Add new.txt", "body": "Why"}
        )

        assert response.status_code == 200
        body = response.json()
        assert body["url"] is None and body["reason"] is not None


_ROUTES = [
    ("GET", "push-target", None),
    ("POST", "push", {"expected_url": "https://example.com/a/b.git"}),
    ("POST", "pull-request", {"title": "Title"}),
]


class TestWhoMayDeliver:
    @pytest.mark.parametrize("zone", ["remote_exposed", "unknown", "somewhere_else"])
    @pytest.mark.parametrize("method, route, body", _ROUTES)
    async def test_a_connection_that_is_not_trusted_with_the_machine_is_refused_on_every_route(
        self,
        client: httpx.AsyncClient,
        make_repo: RepoFactory,
        make_chat: ChatFactory,
        zone: str,
        method: str,
        route: str,
        body: dict[str, str] | None,
    ) -> None:
        chat_id, _, worktree = await _isolated(client, make_repo, make_chat)

        response = await client.request(
            method, f"{PREFIX}/chats/{chat_id}/{worktree['id']}/{route}", json=body, headers={"x-test-zone": zone}
        )

        assert response.status_code == 403
        assert reason_of(response.json()) == "remote"

    @pytest.mark.parametrize("method, route, body", _ROUTES)
    async def test_a_hosted_deployment_refuses_every_route_to_every_connection(
        self,
        client: httpx.AsyncClient,
        make_repo: RepoFactory,
        make_chat: ChatFactory,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        route: str,
        body: dict[str, str] | None,
    ) -> None:
        chat_id, _, worktree = await _isolated(client, make_repo, make_chat)
        monkeypatch.setattr(
            gate,
            "get_deployment_capabilities",
            lambda: dataclasses.replace(get_deployment_capabilities(), allows_account_delivery=False),
        )

        response = await client.request(method, f"{PREFIX}/chats/{chat_id}/{worktree['id']}/{route}", json=body)

        assert response.status_code == 403
        assert reason_of(response.json()) == "deployment"

    async def test_the_list_tells_the_panel_whether_delivery_is_offered(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat_id, _, _ = await _isolated(client, make_repo, make_chat)
        url = f"{PREFIX}/chats/{chat_id}"

        assert (await client.get(url)).json()["delivery_unavailable"] is None
        assert (await client.get(url, headers=_REMOTE)).json()["delivery_unavailable"] == "remote"
        monkeypatch.setattr(
            gate,
            "get_deployment_capabilities",
            lambda: dataclasses.replace(get_deployment_capabilities(), allows_account_delivery=False),
        )
        assert (await client.get(url)).json()["delivery_unavailable"] == "deployment"

    async def test_everything_that_stays_on_the_machine_is_open_to_a_remote_connection(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id, _, worktree = await _isolated(client, make_repo, make_chat)
        base = f"{PREFIX}/chats/{chat_id}"
        (Path(worktree["path"]) / "new.txt").write_text("new\n", encoding="utf-8")

        assert (await client.get(base, headers=_REMOTE)).status_code == 200
        assert (await client.get(f"{base}/{worktree['id']}/diff", headers=_REMOTE)).status_code == 200
        assert (await client.post(f"{base}/{worktree['id']}/commit", json={"message": "Add"}, headers=_REMOTE)).status_code == 200
        assert (await client.delete(f"{base}/{worktree['id']}", headers=_REMOTE)).status_code == 200


class TestWhoseCommandRuns:
    @pytest.mark.parametrize(
        "zone, headers, runs",
        [("a connection that is trusted", {}, True), ("a remote connection", _REMOTE, False)],
    )
    async def test_the_setup_command_runs_for_a_trusted_connection_only(
        self,
        client: httpx.AsyncClient,
        make_repo: RepoFactory,
        make_chat: ChatFactory,
        setup: SimpleNamespace,
        zone: str,
        headers: dict[str, str],
        runs: bool,
    ) -> None:
        setup.value = WorktreeSetup(copy=(), link=(), command="echo ready > prepared.txt")
        chat_id = await make_chat(workspace=make_repo("app"))

        response = await client.post(f"{PREFIX}/chats/{chat_id}", headers=headers)

        (worktree,) = response.json()["worktrees"]
        assert (Path(worktree["path"]) / "prepared.txt").exists() is runs, zone
        assert response.json()["setup"][worktree["id"]]["command_ok"] is (True if runs else None)
