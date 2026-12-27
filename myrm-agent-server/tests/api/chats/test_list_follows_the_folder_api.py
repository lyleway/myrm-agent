"""A chat's list follows the folder the chat works in when the chat is given a copy of its own or gives one back.

[INPUT]
- app.api.session_worktrees (POS: the isolate and removal routes under test)
- app.services.chat.chat_todo_sync::resolve_session_todo_store (POS: the list a chat shows)
- tests.support.branch_plan (POS: the real todo_write a turn calls, the snapshot the collector saves with it, and the pair of lists a chat shows and its agent reads)
- tests.support.session_worktree_fixtures (POS: real git repositories and the host directory the copies live under)

[OUTPUT]
- Coverage that an isolated chat's list is written into the copy it now works in, that removing the copy hands back the plan its branch holds rather than the list the repository kept, that a list the agent wrote into a copy does not make removal refuse, that a failing write fails neither request, that a chat without a plan gets no list, and that a chat whose working folder did not move keeps its list

[POS]
A copy starts from the last commit, and the list lives in the folder the chat works in: a change of copy leaves the agent without its list while the user still sees the plan the branch holds. The two requests write the list from the branch under the same hold that moves the folder, so no turn can start between the move and the write. The lists come from the real todo_write and the real collector, never from a hand-written plan slot.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from httpx import ASGITransport
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace, todos_path

from tests.support.branch_plan import (
    READING_PLAN,
    REVIEWED_PLAN,
    saved_extra_data,
    shown_and_read,
    store_chat,
    store_messages,
    turn_todo_write,
)
from tests.support.minimal_app import build_minimal_app
from tests.support.session_worktree_api import PREFIX, ZoneMiddleware
from tests.support.session_worktree_fixtures import git, home, make_repo, own_git_configuration, setup
from tests.support.session_worktree_kit import RepoFactory

__all__ = ["git", "home", "make_repo", "own_git_configuration", "setup"]

app = build_minimal_app("chats", "session_worktrees")
app.add_middleware(ZoneMiddleware)
_WRITE = "app.services.chat.chat_todo_sync.write_todos_sync_to_workspace"


@pytest.fixture(autouse=True)
def _git_is_the_tests_own(own_git_configuration: None) -> None:
    """No test reads or changes the developer's own git configuration."""


@pytest.fixture
async def client(home: Path, setup: SimpleNamespace) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver", timeout=60.0) as http:
        yield http


async def _chat_with_a_plan(repo: Path) -> tuple[str, dict[str, object]]:
    """A chat working in ``repo`` whose list file and branch both hold the reading plan."""
    chat = str(uuid.uuid4())
    reading = turn_todo_write(repo, chat, READING_PLAN)
    await store_chat(chat, repo, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])
    return chat, reading.model_dump()


class TestTheListOfAnIsolatedChat:
    async def test_the_copy_the_chat_now_works_in_holds_the_list_its_branch_holds(
        self, client: httpx.AsyncClient, make_repo: RepoFactory
    ) -> None:
        chat, reading = await _chat_with_a_plan(make_repo("app"))

        response = await client.post(f"{PREFIX}/chats/{chat}")

        assert response.status_code == 200, response.text
        assert response.json()["created"], "the chat was not given a copy, so the case did not happen"
        shown, read = await shown_and_read(chat)
        assert read is not None and read.model_dump() == reading, "the copy the chat works in has no list"
        assert shown == read

    async def test_removing_the_copy_hands_back_the_plan_its_branch_holds_not_the_list_the_repository_kept(
        self, client: httpx.AsyncClient, make_repo: RepoFactory
    ) -> None:
        chat, _reading = await _chat_with_a_plan(make_repo("app"))
        response = await client.post(f"{PREFIX}/chats/{chat}")
        [made] = response.json()["worktrees"]
        reviewed = turn_todo_write(Path(made["path"]), chat, REVIEWED_PLAN)
        await store_messages(chat, [("user", "Go on", None), ("assistant", "Reviewed", saved_extra_data(reviewed))])

        removed = await client.delete(f"{PREFIX}/chats/{chat}/{made['id']}", params={"discard": "true"})

        assert removed.status_code == 200, removed.text
        shown, read = await shown_and_read(chat)
        assert read is not None and read.model_dump() == reviewed.model_dump(), "the repository kept a list its branch moved past"
        assert shown == read

    async def test_a_list_the_agent_wrote_into_a_copy_does_not_make_its_removal_refuse(
        self, client: httpx.AsyncClient, make_repo: RepoFactory
    ) -> None:
        chat, _reading = await _chat_with_a_plan(make_repo("app"))
        [made] = (await client.post(f"{PREFIX}/chats/{chat}")).json()["worktrees"]
        turn_todo_write(Path(made["path"]), chat, REVIEWED_PLAN)

        removed = await client.delete(f"{PREFIX}/chats/{chat}/{made['id']}")

        assert removed.status_code == 200, removed.text

    async def test_a_failing_write_fails_neither_the_isolation_nor_the_removal(
        self, client: httpx.AsyncClient, make_repo: RepoFactory
    ) -> None:
        chat, _reading = await _chat_with_a_plan(make_repo("app"))

        with patch(_WRITE, side_effect=OSError("disk full")) as isolating_write:
            isolated = await client.post(f"{PREFIX}/chats/{chat}")
        assert isolated.status_code == 200, isolated.text
        [made] = isolated.json()["worktrees"]
        with patch(_WRITE, side_effect=OSError("disk full")) as removing_write:
            removed = await client.delete(f"{PREFIX}/chats/{chat}/{made['id']}", params={"discard": "true"})

        assert removed.status_code == 200, removed.text
        isolating_write.assert_called_once()
        removing_write.assert_called_once()

    async def test_a_chat_without_a_plan_gets_no_list_in_its_copy(
        self, client: httpx.AsyncClient, make_repo: RepoFactory
    ) -> None:
        chat = str(uuid.uuid4())
        await store_chat(chat, make_repo("app"), [("user", "Hi", None), ("assistant", "Hello", None)])

        [made] = (await client.post(f"{PREFIX}/chats/{chat}")).json()["worktrees"]

        assert not todos_path(made["path"], chat).exists()

    async def test_a_chat_whose_working_folder_did_not_move_keeps_the_list_it_has(
        self, client: httpx.AsyncClient, make_repo: RepoFactory, tmp_path: Path
    ) -> None:
        folder = tmp_path / "plain"
        folder.mkdir()
        scratch = tmp_path / "scratch"
        scratch.mkdir()
        chat = str(uuid.uuid4())
        reading = turn_todo_write(folder, chat, READING_PLAN)
        reviewed = turn_todo_write(scratch, chat, REVIEWED_PLAN)
        await store_chat(
            chat,
            folder,
            [("user", "Plan it", None), ("assistant", "Reviewed", saved_extra_data(reviewed))],
            roots=[make_repo("app")],
        )

        response = await client.post(f"{PREFIX}/chats/{chat}")

        assert response.status_code == 200, response.text
        assert response.json()["created"], "the access root was not given a copy, so the case did not happen"
        kept = read_todos_sync_from_workspace(str(folder), chat)
        assert kept is not None and kept.model_dump() == reading.model_dump(), "the folder the chat still works in was rewritten"
