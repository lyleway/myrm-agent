"""The session worktree API: give a chat copies of its repositories, see what they changed, commit and remove them.

[INPUT]
- app.api.session_worktrees (POS: the routes under test, served with the application's error handlers)
- real git, a real directory for the host's files and an in-memory database (POS: see conftest)

[OUTPUT]
- Coverage that the routes isolate a chat, list its copies with their commits and uncommitted files, read a diff, commit,
  and remove (refusing, with the number of files, while uncommitted files would be lost), and that every refusal answers
  with its reason as a machine-readable detail

[POS]
HTTP layer only: status codes, the error body, and that what the service does is reachable from every connection that can
reach the chat; the service itself is covered under ``tests/services/workspace/session_worktree``.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.services.agent.turn_lease import hold_chat
from tests.support.session_worktree_api import PREFIX, details_of, reason_of
from tests.support.session_worktree_kit import ChatFactory, GitRunner, RepoFactory

pytestmark = pytest.mark.usefixtures("stored")


async def _isolate(client: httpx.AsyncClient, chat_id: str) -> dict[str, object]:
    response = await client.post(f"{PREFIX}/chats/{chat_id}")
    assert response.status_code == 200, response.text
    return response.json()


class TestIsolating:
    async def test_answers_with_the_copies_and_what_was_left_out(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory, tmp_path: Path
    ) -> None:
        repo, plain = make_repo("app"), tmp_path / "plain"
        plain.mkdir()
        (repo / "README.md").write_text("edited\n", encoding="utf-8")
        chat_id = await make_chat(workspace=repo, roots=[(plain, True)])

        body = await _isolate(client, chat_id)

        (worktree,) = body["worktrees"]
        assert body["created"] == [worktree["id"]]
        assert worktree["source_root"] == str(repo)
        assert worktree["branch"] == f"myrm/chat-{chat_id[:8]}"
        assert worktree["base_branch"] == "main"
        assert worktree["workspace_subpath"] == ""
        assert body["skipped"] == [{"root": str(plain), "reason": "not-a-repository", "message": ""}]
        assert body["uncommitted_in_source"] == {str(repo): 1}
        assert body["setup"][worktree["id"]]["command_ok"] is None

    async def test_a_second_request_changes_nothing(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        first = await _isolate(client, chat_id)

        second = await _isolate(client, chat_id)

        assert second["created"] == []
        assert [item["id"] for item in second["worktrees"]] == [item["id"] for item in first["worktrees"]]

    async def test_a_chat_that_does_not_exist_is_a_404_with_its_reason(self, client: httpx.AsyncClient) -> None:
        response = await client.post(f"{PREFIX}/chats/missing")

        assert response.status_code == 404
        assert reason_of(response.json()) == "chat-not-found"

    async def test_an_incognito_chat_is_refused(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"), incognito=True)

        response = await client.post(f"{PREFIX}/chats/{chat_id}")

        assert response.status_code == 409
        assert reason_of(response.json()) == "incognito-chat"

    async def test_a_chat_with_a_turn_running_is_refused(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))

        async with hold_chat(chat_id):
            response = await client.post(f"{PREFIX}/chats/{chat_id}")

        assert response.status_code == 409
        assert reason_of(response.json()) == "chat-busy"


class TestListing:
    async def test_shows_each_copy_with_its_commits_and_uncommitted_files(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        (worktree,) = (await _isolate(client, chat_id))["worktrees"]
        (Path(worktree["path"]) / "committed.txt").write_text("kept\n", encoding="utf-8")
        git(worktree["path"], "add", "-A")
        git(worktree["path"], "-c", "user.name=D", "-c", "user.email=d@example.com", "commit", "-q", "-m", "work")
        (Path(worktree["path"]) / "README.md").write_text("edited\n", encoding="utf-8")

        response = await client.get(f"{PREFIX}/chats/{chat_id}")

        assert response.status_code == 200
        body = response.json()
        (state,) = body["worktrees"]
        assert state["worktree"]["id"] == worktree["id"]
        assert (state["present"], state["readable"], state["commits"]) == (True, True, 1)
        assert state["files"] == [{"path": "README.md", "kind": "modified", "original_path": None}]
        assert body["delivery_unavailable"] is None

    async def test_a_chat_without_copies_has_none(self, client: httpx.AsyncClient, make_chat: ChatFactory) -> None:
        response = await client.get(f"{PREFIX}/chats/{await make_chat()}")

        assert response.json()["worktrees"] == []


class TestReadingAndCommitting:
    async def test_the_diff_is_everything_since_the_start_or_only_what_is_not_committed(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        (worktree,) = (await _isolate(client, chat_id))["worktrees"]
        (Path(worktree["path"]) / "new.txt").write_text("new\n", encoding="utf-8")
        committed = await client.post(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/commit", json={"message": "Add new.txt"})
        assert committed.status_code == 200
        (Path(worktree["path"]) / "README.md").write_text("edited\n", encoding="utf-8")

        since_start = await client.get(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/diff")
        uncommitted = await client.get(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/diff", params={"scope": "uncommitted"})

        assert sorted(file["path"] for file in since_start.json()["files"]) == ["README.md", "new.txt"]
        assert [file["path"] for file in uncommitted.json()["files"]] == ["README.md"]
        readme = uncommitted.json()["files"][0]
        assert (readme["original"], readme["current"], readme["additions"], readme["deletions"]) == ("hello\n", "edited\n", 1, 1)

    async def test_a_commit_answers_with_its_sha_and_the_files_it_holds(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        (worktree,) = (await _isolate(client, chat_id))["worktrees"]
        (Path(worktree["path"]) / "new.txt").write_text("new\n", encoding="utf-8")

        response = await client.post(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/commit", json={"message": "Add new.txt"})

        assert response.status_code == 200
        assert response.json() == {"sha": git(worktree["path"], "rev-parse", "HEAD"), "files": 1}

    @pytest.mark.parametrize(
        "message, status, reason",
        [("Nothing here", 409, "nothing-to-commit")],
    )
    async def test_a_commit_that_cannot_be_made_says_why(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory, message: str, status: int, reason: str
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        (worktree,) = (await _isolate(client, chat_id))["worktrees"]

        response = await client.post(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/commit", json={"message": message})

        assert response.status_code == status
        assert reason_of(response.json()) == reason

    async def test_a_blank_message_is_refused_before_anything_is_committed(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        (worktree,) = (await _isolate(client, chat_id))["worktrees"]
        (Path(worktree["path"]) / "new.txt").write_text("new\n", encoding="utf-8")

        empty = await client.post(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/commit", json={"message": ""})
        blank = await client.post(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/commit", json={"message": "   "})

        assert empty.status_code == 422
        assert blank.status_code == 400 and reason_of(blank.json()) == "empty-message"

    async def test_a_copy_of_another_chat_is_not_found(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        (worktree,) = (await _isolate(client, chat_id))["worktrees"]
        other = await make_chat()

        diff = await client.get(f"{PREFIX}/chats/{other}/{worktree['id']}/diff")

        assert diff.status_code == 404
        assert reason_of(diff.json()) == "worktree-not-found"


class TestRemoving:
    async def test_is_refused_with_the_number_of_files_while_uncommitted_files_would_be_lost(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        (worktree,) = (await _isolate(client, chat_id))["worktrees"]
        (Path(worktree["path"]) / "a.txt").write_text("a\n", encoding="utf-8")
        (Path(worktree["path"]) / "b.txt").write_text("b\n", encoding="utf-8")

        response = await client.delete(f"{PREFIX}/chats/{chat_id}/{worktree['id']}")

        assert response.status_code == 409
        body = response.json()
        assert reason_of(body) == "undelivered-work"
        assert {"field": "files", "issue": "2"} in details_of(body)
        assert Path(worktree["path"]).is_dir()

    async def test_goes_when_the_user_says_to_discard(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        (worktree,) = (await _isolate(client, chat_id))["worktrees"]
        (Path(worktree["path"]) / "a.txt").write_text("a\n", encoding="utf-8")

        response = await client.delete(f"{PREFIX}/chats/{chat_id}/{worktree['id']}", params={"discard": "true"})

        assert response.status_code == 200
        assert response.json() == {"kept_branch": None, "kept_commits": 0}
        assert not Path(worktree["path"]).exists()
        assert (await client.get(f"{PREFIX}/chats/{chat_id}")).json()["worktrees"] == []

    async def test_says_which_branch_it_left_behind(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        (worktree,) = (await _isolate(client, chat_id))["worktrees"]
        (Path(worktree["path"]) / "new.txt").write_text("new\n", encoding="utf-8")
        await client.post(f"{PREFIX}/chats/{chat_id}/{worktree['id']}/commit", json={"message": "Add new.txt"})

        response = await client.delete(f"{PREFIX}/chats/{chat_id}/{worktree['id']}")

        assert response.json() == {"kept_branch": worktree["branch"], "kept_commits": 1}

    async def test_a_copy_that_does_not_exist_is_a_404(self, client: httpx.AsyncClient, make_chat: ChatFactory) -> None:
        response = await client.delete(f"{PREFIX}/chats/{await make_chat()}/missing")

        assert response.status_code == 404
        assert reason_of(response.json()) == "worktree-not-found"
