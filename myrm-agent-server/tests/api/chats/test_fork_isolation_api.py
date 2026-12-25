"""Forking a conversation gives the branch worktrees of its own when it asks for them or when its parent works in some.

[INPUT]
- app.api.chats.chat.fork (POS: the fork route under test)
- app.services.workspace.session_worktree (POS: the copies a parent holds and the ones a branch is given)
- tests.support.session_worktree_fixtures (POS: real git repositories and the host directory the copies live under)

[OUTPUT]
- Coverage that a branch asked to have worktrees gets one per repository and the parent keeps its own, that a plain fork
  shares the folder, that a fork of a conversation working in worktrees always gets worktrees cut from what the parent has
  committed, that an acceptance verifier keeps looking at the parent's copy, and that a branch which cannot get its copy is
  discarded with everything it made and refused

[POS]
Two chats writing one directory overwrite each other, so a branch of a conversation that works in worktrees must never be
left sharing its parent's. The verifier is the exception on purpose: it audits what the parent produced.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from httpx import ASGITransport
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace, todos_path
from sqlalchemy import select

from app.database.models import Chat, Message
from app.platform_utils import get_session_factory
from app.services.workspace.session_worktree import remove
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.paths import worktrees_root
from app.services.workspace.session_worktree.settings import WorktreeSetup
from app.services.workspace.session_worktree.store import list_records
from tests.services.chat.disposal_support import install_spies, point_event_log_at_scratch
from tests.support.branch_plan import READING_PLAN, saved_extra_data, store_chat, turn_todo_write
from tests.support.minimal_app import build_minimal_app
from tests.support.session_worktree_api import ZoneMiddleware, reason_of
from tests.support.session_worktree_fixtures import git, home, make_repo, own_git_configuration, setup

__all__ = ["git", "home", "make_repo", "own_git_configuration", "setup"]

_REAL_REMOVAL = remove.dispose_chat_worktrees
_COMMITTER = ("-c", "user.name=Developer", "-c", "user.email=developer@example.com")

app = build_minimal_app(preset="chats")
app.add_middleware(ZoneMiddleware)


@pytest.fixture(autouse=True)
def _own_git_and_a_light_teardown(own_git_configuration: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests run git with their own configuration, and a discarded fork is torn down without the memory and vault
    collaborators (the removal of the worktrees is the real one)."""
    install_spies(monkeypatch)
    monkeypatch.setattr(remove, "dispose_chat_worktrees", _REAL_REMOVAL)
    point_event_log_at_scratch(tmp_path, monkeypatch)


@pytest.fixture
async def client(home: Path, setup: object) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver", timeout=60.0) as http:
        yield http


@pytest.fixture
def repo(make_repo) -> Path:  # noqa: ANN001
    return make_repo("app")


async def _stored_chat(workspace: Path | None) -> str:
    chat_id = str(uuid.uuid4())
    now = datetime.now(UTC)
    async with get_session_factory()() as db:
        db.add(
            Chat(
                id=chat_id,
                title="Parent",
                source="web",
                workspace_dir=str(workspace) if workspace is not None else None,
                created_at=now,
                updated_at=now,
            )
        )
        for index in range(3):
            db.add(
                Message(
                    id=str(uuid.uuid4()),
                    chat_id=chat_id,
                    role="user" if index % 2 == 0 else "assistant",
                    content=f"Message {index}",
                    sent_at=now,
                    sent_timezone="UTC",
                )
            )
        await db.commit()
    return chat_id


async def _workspace_of(chat_id: str) -> str | None:
    async with get_session_factory()() as db:
        return (await db.execute(select(Chat.workspace_dir).where(Chat.id == chat_id))).scalar_one()


async def _fork(
    client: httpx.AsyncClient, chat_id: str, *, headers: dict[str, str] | None = None, **body: object
) -> httpx.Response:
    with patch("app.platform_utils.get_checkpointer", return_value=None):
        return await client.post(f"/api/v1/chats/{chat_id}/fork", json={"message_index": 1, **body}, headers=headers)


async def _branches_of(client: httpx.AsyncClient, chat_id: str) -> list[str]:
    response = await client.get(f"/api/v1/chats/{chat_id}/fork-info")
    return [child["chat_id"] for child in response.json()["data"]["children"]]


async def _isolated_parent(repo: Path) -> tuple[str, str]:
    """A chat working in a worktree of ``repo``: its id and the worktree's directory."""
    chat_id = await _stored_chat(repo)
    await isolate_chat(chat_id, with_command=False)
    return chat_id, (await list_records(chat_id))[0].path


class TestAskingForWorktrees:
    async def test_a_branch_gets_a_worktree_of_its_own_and_the_parent_keeps_its_folder(
        self, client: httpx.AsyncClient, repo: Path
    ) -> None:
        parent = await _stored_chat(repo)

        response = await _fork(client, parent, isolate_workspace=True)

        assert response.status_code == 200
        data = response.json()["data"]
        child = data["new_chat_id"]
        [made] = data["isolation"]["worktrees"]
        assert made["source_root"] == str(repo)
        assert os.path.realpath(Path(made["path"]).parent) == os.path.realpath(worktrees_root() / child)
        assert await _workspace_of(child) == made["path"]
        assert await _workspace_of(parent) == str(repo)
        assert await list_records(parent) == []
        assert [record.chat_id for record in await list_records(child)] == [child]

    async def test_a_branch_with_worktrees_keeps_its_list_file_in_its_own_copy(
        self, client: httpx.AsyncClient, repo: Path, tmp_path: Path
    ) -> None:
        parent = str(uuid.uuid4())
        reading = turn_todo_write(tmp_path, parent, READING_PLAN)
        await store_chat(parent, repo, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])

        response = await _fork(client, parent, isolate_workspace=True)

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        child = data["new_chat_id"]
        [made] = data["isolation"]["worktrees"]
        child_list = read_todos_sync_from_workspace(made["path"], child)
        assert child_list is not None and child_list.model_dump() == reading.model_dump()
        assert not todos_path(str(repo), child).parent.exists(), "the branch's list landed in the parent's folder"

    async def test_a_plain_fork_shares_the_folder_and_says_nothing_about_worktrees(
        self, client: httpx.AsyncClient, repo: Path
    ) -> None:
        parent = await _stored_chat(repo)

        response = await _fork(client, parent)

        data = response.json()["data"]
        assert response.status_code == 200
        assert data["isolation"] is None
        assert await _workspace_of(data["new_chat_id"]) == str(repo)
        assert await list_records(data["new_chat_id"]) == []

    async def test_a_folder_that_is_not_a_repository_is_reported_not_refused(
        self, client: httpx.AsyncClient, tmp_path: Path
    ) -> None:
        folder = tmp_path / "plain"
        folder.mkdir()
        parent = await _stored_chat(folder)

        response = await _fork(client, parent, isolate_workspace=True)

        assert response.status_code == 200
        isolation = response.json()["data"]["isolation"]
        assert isolation["worktrees"] == []
        assert [skip["reason"] for skip in isolation["skipped"]] == ["not-a-repository"]
        assert await _workspace_of(response.json()["data"]["new_chat_id"]) == str(folder)

    async def test_it_is_for_a_full_clone_only_and_no_branch_is_made(self, client: httpx.AsyncClient, repo: Path) -> None:
        parent = await _stored_chat(repo)

        response = await _fork(client, parent, isolate_workspace=True, fork_mode="acceptance_verifier")

        assert response.status_code == 400
        assert await _branches_of(client, parent) == []


class TestAParentThatWorksInWorktrees:
    async def test_the_branch_always_gets_worktrees_of_its_own_cut_from_what_the_parent_committed(
        self, client: httpx.AsyncClient, repo: Path, git
    ) -> None:  # noqa: ANN001
        parent, parent_copy = await _isolated_parent(repo)
        (Path(parent_copy) / "feature.txt").write_text("done\n", encoding="utf-8")
        git(parent_copy, "add", "-A")
        git(parent_copy, *_COMMITTER, "commit", "-q", "-m", "feature")
        (Path(parent_copy) / "draft.txt").write_text("not yet\n", encoding="utf-8")

        response = await _fork(client, parent)

        assert response.status_code == 200
        data = response.json()["data"]
        child = data["new_chat_id"]
        [made] = data["isolation"]["worktrees"]
        assert made["path"] != parent_copy
        assert (Path(made["path"]) / "feature.txt").read_text(encoding="utf-8") == "done\n"
        assert not (Path(made["path"]) / "draft.txt").exists()
        assert data["isolation"]["uncommitted_in_source"] == {str(repo): 1}
        assert made["base_commit"] == (await list_records(parent))[0].base_commit
        assert await _workspace_of(child) == made["path"]
        assert await _workspace_of(parent) == parent_copy

    async def test_an_acceptance_verifier_keeps_looking_at_the_parents_copy(self, client: httpx.AsyncClient, repo: Path) -> None:
        parent, parent_copy = await _isolated_parent(repo)

        response = await _fork(client, parent, fork_mode="acceptance_verifier")

        data = response.json()["data"]
        assert response.status_code == 200
        assert data["isolation"] is None
        assert await _workspace_of(data["new_chat_id"]) == parent_copy
        assert await list_records(data["new_chat_id"]) == []

    async def test_a_branch_that_cannot_get_its_copy_is_discarded_with_all_it_made_and_refused(
        self, client: httpx.AsyncClient, repo: Path
    ) -> None:
        parent, parent_copy = await _isolated_parent(repo)
        (Path(parent_copy) / ".git").unlink()

        response = await _fork(client, parent)

        assert response.status_code == 409
        assert reason_of(response.json()) == "fork-not-isolated"
        assert await _branches_of(client, parent) == []
        assert sorted(entry.name for entry in worktrees_root().iterdir()) == [parent]

    async def test_a_branch_discarded_for_want_of_its_copy_leaves_no_list_file_behind(
        self, client: httpx.AsyncClient, repo: Path, tmp_path: Path
    ) -> None:
        parent = str(uuid.uuid4())
        reading = turn_todo_write(tmp_path, parent, READING_PLAN)
        await store_chat(parent, repo, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])
        await isolate_chat(parent, with_command=False)
        parent_copy = (await list_records(parent))[0].path
        (Path(parent_copy) / ".git").unlink()

        response = await _fork(client, parent)

        assert response.status_code == 409
        assert reason_of(response.json()) == "fork-not-isolated"
        assert [path.parent.name for path in Path(parent_copy).rglob("todos.json")] == [parent], (
            "only the parent's own list may sit in its copy: the discarded branch's list must not"
        )
        assert list(repo.rglob("todos.json")) == []


class TestWhoseCommandRuns:
    """The setup command is the user's shell line: it runs for a connection the server trusts with the machine's shell and
    never for a remote one, whose fork still gets its worktree."""

    @pytest.fixture(autouse=True)
    def _a_setup_command(self, setup: SimpleNamespace) -> None:
        setup.value = WorktreeSetup(copy=(), link=(), command="echo ready > prepared.txt")

    async def test_it_runs_for_a_trusted_connection(self, client: httpx.AsyncClient, repo: Path) -> None:
        parent = await _stored_chat(repo)

        response = await _fork(client, parent, isolate_workspace=True)

        [made] = response.json()["data"]["isolation"]["worktrees"]
        assert (Path(made["path"]) / "prepared.txt").read_text(encoding="utf-8") == "ready\n"

    async def test_it_does_not_run_for_a_remote_connection_whose_fork_still_gets_its_worktree(
        self, client: httpx.AsyncClient, repo: Path
    ) -> None:
        parent = await _stored_chat(repo)

        response = await _fork(client, parent, isolate_workspace=True, headers={"x-test-zone": "remote_exposed"})

        assert response.status_code == 200
        [made] = response.json()["data"]["isolation"]["worktrees"]
        assert Path(made["path"]).is_dir()
        assert not (Path(made["path"]) / "prepared.txt").exists()

    async def test_it_does_not_run_for_a_connection_the_middleware_did_not_describe(
        self, client: httpx.AsyncClient, repo: Path
    ) -> None:
        parent = await _stored_chat(repo)

        response = await _fork(client, parent, isolate_workspace=True, headers={"x-test-zone": "unknown"})

        [made] = response.json()["data"]["isolation"]["worktrees"]
        assert not (Path(made["path"]) / "prepared.txt").exists()
