"""A fork gets a list file of its own, written from the list its branch held at the fork point.

[INPUT]
- app.api.chats.chat.fork (POS: the fork route under test, through the real ASGI app)
- app.services.chat.chat_todo_sync::resolve_session_todo_store (POS: the list a chat shows: its file first, else its branch's)
- app.services.agent.turn_lease::hold_chat (POS: a running turn in the parent)
- tests.support.branch_plan (POS: the real todo_write a turn calls and the snapshot the real collector saves with it)

[OUTPUT]
- Coverage that a fork's list file equals the list its branch held at the fork point, that a status change on it works
  and leaves the parent's file untouched, that a fork from an earlier point takes that point's list and not the parent's
  current file, that a finished list, an acceptance verifier and a parent with a running turn keep the same rule, that a
  failing write does not fail the fork and the panel still shows the list, and that a new chat has neither a file nor a list, and that a fork whose shared sandbox is recycled gets its list back in
  that folder, trashed or not, while a fork running a turn is not written into

[POS]
The agent reads the list file only and the user sees the file first, so a fork without a file of its own shows a plan the
agent cannot change: a status change fails with "content is required for new item". The files and snapshots here come from
the real todo_write and the real collector, never from a hand-written plan slot.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from httpx import ASGITransport
from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoStore
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace, todos_path

from app.services.agent.params.workspace_resolve import default_chat_workspace_path
from app.services.agent.turn_lease import hold_chat
from app.services.chat.chat_todo_sync import resolve_session_todo_store, seed_todos_in_workspace
from app.services.infra import sandbox_cleanup
from tests.services.chat.disposal_support import install_spies, point_event_log_at_scratch
from tests.support.branch_plan import (
    FINISHED_PLAN,
    READING_PLAN,
    REVIEWED_PLAN,
    saved_extra_data,
    shown_and_read,
    store_chat,
    turn_todo_write,
)
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="chats")
_REAL_SANDBOX_CLEANUP = sandbox_cleanup.cleanup_chat_workspaces


@pytest.fixture(autouse=True)
def _event_log_in_scratch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fork records its anchor in the event log, which no test may write into the real one."""
    point_event_log_at_scratch(tmp_path, monkeypatch)


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver", timeout=60.0) as http:
        yield http


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    return project


def _file_of(workspace: Path, chat_id: str) -> TodoStore:
    store = read_todos_sync_from_workspace(str(workspace), chat_id)
    assert store is not None, f"chat {chat_id} has no list file"
    return store


async def _fork(client: httpx.AsyncClient, chat_id: str, **body: object) -> httpx.Response:
    """Fork at message 1, the second active message of the parent."""
    with patch("app.platform_utils.get_checkpointer", return_value=None):
        return await client.post(f"/api/v1/chats/{chat_id}/fork", json={"message_index": 1, **body})


class TestTheListOfAFork:
    async def test_the_fork_gets_the_list_its_branch_held_and_a_status_change_on_it_works(
        self, client: httpx.AsyncClient, tmp_path: Path
    ) -> None:
        workspace = _project(tmp_path)
        parent = str(uuid.uuid4())
        reading = turn_todo_write(workspace, parent, READING_PLAN)
        parent_file = todos_path(str(workspace), parent)
        parent_bytes = parent_file.read_bytes()
        await store_chat(parent, workspace, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])

        response = await _fork(client, parent)

        assert response.status_code == 200, response.text
        child = response.json()["data"]["new_chat_id"]
        assert _file_of(workspace, child).model_dump() == reading.model_dump()
        merged = turn_todo_write(workspace, child, [{"id": "1", "status": "completed"}], merge=True)
        assert [(item.id, item.status.value) for item in merged.todos] == [("1", "completed"), ("2", "pending")]
        assert parent_file.read_bytes() == parent_bytes, "the fork or the branch's change rewrote the parent's list"

    async def test_a_fork_from_an_earlier_point_gets_that_points_list_not_the_parents_current_file(
        self, client: httpx.AsyncClient, tmp_path: Path
    ) -> None:
        workspace = _project(tmp_path)
        parent = str(uuid.uuid4())
        reading = turn_todo_write(workspace, parent, READING_PLAN)
        reviewed = turn_todo_write(workspace, parent, REVIEWED_PLAN)
        await store_chat(
            parent,
            workspace,
            [
                ("user", "Plan it", None),
                ("assistant", "Planned", saved_extra_data(reading)),
                ("user", "Go on", None),
                ("assistant", "Reviewed", saved_extra_data(reviewed)),
            ],
        )

        response = await _fork(client, parent)

        assert response.status_code == 200, response.text
        child = response.json()["data"]["new_chat_id"]
        assert _file_of(workspace, child).model_dump() == reading.model_dump()
        assert _file_of(workspace, parent).model_dump() == reviewed.model_dump()

    async def test_a_fork_of_a_finished_list_gets_the_finished_items_and_a_later_change_still_works(
        self, client: httpx.AsyncClient, tmp_path: Path
    ) -> None:
        workspace = _project(tmp_path)
        parent = str(uuid.uuid4())
        finished = turn_todo_write(workspace, parent, FINISHED_PLAN)
        await store_chat(parent, workspace, [("user", "Plan it", None), ("assistant", "Finished", saved_extra_data(finished))])

        response = await _fork(client, parent)

        assert response.status_code == 200, response.text
        child = response.json()["data"]["new_chat_id"]
        assert _file_of(workspace, child).model_dump() == finished.model_dump()
        reopened = turn_todo_write(workspace, child, [{"id": "2", "status": "in_progress"}], merge=True)
        assert [(item.id, item.status.value) for item in reopened.todos] == [("1", "completed"), ("2", "in_progress")]

    async def test_an_acceptance_verifier_gets_the_list_it_audits(self, client: httpx.AsyncClient, tmp_path: Path) -> None:
        workspace = _project(tmp_path)
        parent = str(uuid.uuid4())
        reading = turn_todo_write(workspace, parent, READING_PLAN)
        await store_chat(parent, workspace, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])

        response = await _fork(client, parent, fork_mode="acceptance_verifier")

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["isolation"] is None
        assert _file_of(workspace, data["new_chat_id"]).model_dump() == reading.model_dump()

    async def test_a_fork_while_the_parent_runs_a_turn_leaves_the_parents_file_alone(
        self, client: httpx.AsyncClient, tmp_path: Path
    ) -> None:
        workspace = _project(tmp_path)
        parent = str(uuid.uuid4())
        reading = turn_todo_write(workspace, parent, READING_PLAN)
        parent_file = todos_path(str(workspace), parent)
        parent_bytes = parent_file.read_bytes()
        await store_chat(parent, workspace, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])

        async with hold_chat(parent):
            response = await _fork(client, parent)

        assert response.status_code == 200, response.text
        child = response.json()["data"]["new_chat_id"]
        assert _file_of(workspace, child).model_dump() == reading.model_dump()
        assert parent_file.read_bytes() == parent_bytes

    async def test_a_failing_write_does_not_fail_the_fork_and_the_panel_still_shows_the_list(
        self, client: httpx.AsyncClient, tmp_path: Path
    ) -> None:
        workspace = _project(tmp_path)
        parent = str(uuid.uuid4())
        reading = turn_todo_write(workspace, parent, READING_PLAN)
        await store_chat(parent, workspace, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])

        with patch("app.services.chat.chat_todo_sync.write_todos_sync_to_workspace", side_effect=OSError("disk full")) as write:
            response = await _fork(client, parent)

        assert response.status_code == 200, response.text
        write.assert_called_once()
        child = response.json()["data"]["new_chat_id"]
        assert read_todos_sync_from_workspace(str(workspace), child) is None
        shown = await resolve_session_todo_store(child)
        assert shown is not None and shown.model_dump() == reading.model_dump()


class TestAChatWithoutAFork:
    async def test_a_new_chat_has_neither_a_list_file_nor_a_list(self, client: httpx.AsyncClient) -> None:
        chat = str(uuid.uuid4())

        response = await client.post("/api/v1/chats/", json={"chat_id": chat, "title": "New chat", "messages": []})

        assert response.status_code == 200, response.text
        assert await resolve_session_todo_store(chat) is None


class TestAListOfAFolderThatIsRecycled:
    """A fork of a chat that works in a sandbox shares that sandbox. Deleting the parent for good removes the sandbox, so
    the fork's list goes with it unless it is written back into the folder the fork still works in."""

    @pytest.fixture(autouse=True)
    def _the_real_sandbox_cleanup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        install_spies(monkeypatch)
        monkeypatch.setattr("app.services.infra.sandbox_cleanup.cleanup_chat_workspaces", _REAL_SANDBOX_CLEANUP)

    @staticmethod
    async def _fork_of_a_sandbox(client: httpx.AsyncClient) -> tuple[str, str, Path, TodoStore]:
        """A parent working in its sandbox with a plan and a note of its own, and a fork that shares the sandbox."""
        parent = str(uuid.uuid4())
        folder = default_chat_workspace_path(parent)
        folder.mkdir(parents=True)
        (folder / "notes.txt").write_text("the agent's own file\n", encoding="utf-8")
        reading = turn_todo_write(folder, parent, READING_PLAN)
        await store_chat(parent, folder, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])
        response = await _fork(client, parent)
        assert response.status_code == 200, response.text
        return parent, response.json()["data"]["new_chat_id"], folder, reading

    async def test_a_fork_keeps_its_list_when_the_sandbox_it_shares_is_recycled(self, client: httpx.AsyncClient) -> None:
        parent, child, folder, reading = await self._fork_of_a_sandbox(client)

        assert (await client.delete(f"/api/v1/chats/{parent}")).status_code == 200
        assert (await client.delete(f"/api/v1/chats/trash/{parent}")).status_code == 200
        assert not (folder / "notes.txt").exists(), "the sandbox was not recycled, so the case did not happen"

        shown, read = await shown_and_read(child)
        assert read is not None and read.model_dump() == reading.model_dump(), "the fork's list did not return to its folder"
        assert shown == read

    async def test_a_failing_write_does_not_fail_the_permanent_delete(self, client: httpx.AsyncClient) -> None:
        parent, _child, _folder, _reading = await self._fork_of_a_sandbox(client)
        assert (await client.delete(f"/api/v1/chats/{parent}")).status_code == 200

        with patch("app.services.chat.chat_todo_sync.write_todos_sync_to_workspace", side_effect=OSError("disk full")) as write:
            response = await client.delete(f"/api/v1/chats/trash/{parent}")

        assert response.status_code == 200, response.text
        write.assert_called_once()

    async def test_a_fork_running_a_turn_is_not_written_into_while_its_folder_is_recycled(
        self, client: httpx.AsyncClient
    ) -> None:
        parent, child, folder, _reading = await self._fork_of_a_sandbox(client)
        assert (await client.delete(f"/api/v1/chats/{parent}")).status_code == 200

        async with hold_chat(child):
            assert (await client.delete(f"/api/v1/chats/trash/{parent}")).status_code == 200

        assert read_todos_sync_from_workspace(str(folder), child) is None

    async def test_a_trashed_fork_gets_its_list_back_in_the_folder_it_returns_to(self, client: httpx.AsyncClient) -> None:
        parent, child, folder, reading = await self._fork_of_a_sandbox(client)
        assert (await client.delete(f"/api/v1/chats/{child}")).status_code == 200
        assert (await client.delete(f"/api/v1/chats/{parent}")).status_code == 200
        assert (await client.delete(f"/api/v1/chats/trash/{parent}")).status_code == 200
        assert not (folder / "notes.txt").exists(), "the sandbox was not recycled, so the case did not happen"
        assert _file_of(folder, child).model_dump() == reading.model_dump(), "the trashed fork's list was not written back"

        restored = await client.post(f"/api/v1/chats/trash/{child}/restore")

        assert restored.status_code == 200, restored.text
        shown, read = await shown_and_read(child)
        assert read is not None and read.model_dump() == reading.model_dump(), "the restored fork lost its list"
        assert shown == read


async def test_the_seed_writes_nothing_into_a_chat_that_runs_a_turn(tmp_path: Path) -> None:
    workspace = _project(tmp_path)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    chat = str(uuid.uuid4())
    reading = turn_todo_write(scratch, chat, READING_PLAN)
    await store_chat(chat, workspace, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])

    async with hold_chat(chat):
        await seed_todos_in_workspace(chat)

    assert read_todos_sync_from_workspace(str(workspace), chat) is None
