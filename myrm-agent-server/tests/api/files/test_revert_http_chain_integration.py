"""Review and revert through the real HTTP chain, from the snapshots a finished turn leaves on disk.

The chain under test: the snapshots are persisted under the chat's workspace, a request hydrates them from disk and
binds that workspace, then the changes list, the review diff and the revert act on the files below the chat workspace,
never on a file of the same name below the server's working directory. A snapshot keeps the path as the tool call
spelled it (``created_e2e.txt``), and a turn can write one file many times.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.agent.file_snapshot.restore_inbox import drain_restore_notifications
from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import FileSnapshot, SnapshotOp

from tests.support.minimal_app import build_minimal_app
from tests.support.revert_chat import create_chat, persist_turns, write_file

app = build_minimal_app("files", preset="chats")

_API = "/api/v1/files/revert"
_BYSTANDER_TEXT = "a file of the server, not the agent's"


@pytest.fixture
def client(init_test_database) -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def _empty_restore_inbox() -> Iterator[None]:
    drain_restore_notifications()
    yield
    drain_restore_notifications()


@pytest.fixture
def server_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The server's working directory: a path read against it finds a file that is not the agent's."""
    cwd = tmp_path / "server_cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.delenv("WORKSPACE_ROOT", raising=False)
    return cwd


@pytest.fixture
def chat_workspace(tmp_path: Path, server_cwd: Path) -> Path:
    root = (tmp_path / "chat_workspace").resolve()
    root.mkdir()
    return root


def _seed_chat(workspace: Path, turns: dict[str, list[FileSnapshot]]) -> str:
    """A chat bound to ``workspace`` whose turns left ``turns`` on disk."""
    chat_id = f"e2erevert{uuid.uuid4().hex[:8]}"
    asyncio.run(create_chat(chat_id, workspace))
    asyncio.run(persist_turns(chat_id, workspace, turns))
    return chat_id


class TestRelativePathThroughTheHttpChain:
    def test_the_review_diff_shows_the_file_below_the_chat_workspace(
        self, client: TestClient, chat_workspace: Path, server_cwd: Path
    ) -> None:
        write_file(chat_workspace / "notes" / "todo.md", "after\n")
        write_file(server_cwd / "notes" / "todo.md", _BYSTANDER_TEXT)
        chat_id = _seed_chat(chat_workspace, {"m1": [FileSnapshot("notes/todo.md", SnapshotOp.MODIFY, "before\n")]})

        response = client.get(f"{_API}/diff/{chat_id}/m1")

        assert response.status_code == 200
        [item] = response.json()
        assert (item["path"], item["original"], item["current"]) == ("notes/todo.md", "before\n", "after\n")

    def test_reverting_a_turn_removes_the_created_file_below_the_chat_workspace(
        self, client: TestClient, chat_workspace: Path, server_cwd: Path
    ) -> None:
        created = write_file(chat_workspace / "created_e2e.txt", "created by the turn")
        bystander = write_file(server_cwd / "created_e2e.txt", _BYSTANDER_TEXT)
        chat_id = _seed_chat(chat_workspace, {"m1": [FileSnapshot("created_e2e.txt", SnapshotOp.CREATE, None)]})

        response = client.post(f"{_API}/message", json={"session_id": chat_id, "message_id": "m1"})

        assert response.status_code == 200
        body = response.json()
        assert (body["success"], body["reverted_files"], body["warnings"]) == (True, ["created_e2e.txt"], [])
        assert not created.exists()
        assert bystander.read_text(encoding="utf-8") == _BYSTANDER_TEXT

    def test_reverting_a_session_restores_every_file_below_the_chat_workspace(
        self, client: TestClient, chat_workspace: Path, server_cwd: Path
    ) -> None:
        edited = write_file(chat_workspace / "notes" / "todo.md", "after\n")
        created = write_file(chat_workspace / "created_e2e.txt", "created by the turn")
        bystanders = [
            write_file(server_cwd / "notes" / "todo.md", _BYSTANDER_TEXT),
            write_file(server_cwd / "created_e2e.txt", _BYSTANDER_TEXT),
        ]
        chat_id = _seed_chat(
            chat_workspace,
            {
                "m1": [FileSnapshot("notes/todo.md", SnapshotOp.MODIFY, "before\n")],
                "m2": [FileSnapshot("created_e2e.txt", SnapshotOp.CREATE, None)],
            },
        )

        response = client.post(f"{_API}/session", json={"session_id": chat_id})

        assert response.status_code == 200
        body = response.json()
        assert (body["success"], set(body["reverted_files"]), body["warnings"]) == (
            True,
            {"notes/todo.md", "created_e2e.txt"},
            [],
        )
        assert edited.read_text(encoding="utf-8") == "before\n"
        assert not created.exists()
        assert [bystander.read_text(encoding="utf-8") for bystander in bystanders] == [_BYSTANDER_TEXT] * 2


@pytest.fixture
def turn_that_wrote_files_many_times(chat_workspace: Path) -> str:
    """One turn created ``report.md`` and edited it twice, and edited ``notes/todo.md`` twice: five writes in all.

    The turn typed ``report.md`` three ways (relative, the container alias, absolute), as a model does.
    """
    write_file(chat_workspace / "report.md", "report v3")
    write_file(chat_workspace / "notes" / "todo.md", "todo t2")
    return _seed_chat(
        chat_workspace,
        {
            "m1": [
                FileSnapshot("report.md", SnapshotOp.CREATE, None, timestamp=1.0),
                FileSnapshot("notes/todo.md", SnapshotOp.MODIFY, "todo t0", timestamp=2.0),
                FileSnapshot("/workspace/report.md", SnapshotOp.MODIFY, "report v1", timestamp=3.0),
                FileSnapshot("notes/todo.md", SnapshotOp.MODIFY, "todo t1", timestamp=4.0),
                FileSnapshot(str(chat_workspace / "report.md"), SnapshotOp.MODIFY, "report v2", timestamp=5.0),
            ]
        },
    )


class TestAFileWrittenManyTimesThroughTheHttpChain:
    def test_the_changes_name_each_file_once(self, client: TestClient, turn_that_wrote_files_many_times: str) -> None:
        chat_id = turn_that_wrote_files_many_times

        by_message = client.get(f"{_API}/changes/{chat_id}").json()
        of_the_message = client.get(f"{_API}/changes/{chat_id}/m1").json()

        expected = [("report.md", "create", False), ("notes/todo.md", "modify", True)]
        assert [(c["path"], c["operation"], c["has_original"]) for c in of_the_message] == expected
        assert {m: [(c["path"], c["operation"], c["has_original"]) for c in changes] for m, changes in by_message.items()} == {
            "m1": expected
        }

    def test_the_review_diff_sets_the_text_before_the_turn_against_the_text_now(
        self, client: TestClient, turn_that_wrote_files_many_times: str
    ) -> None:
        chat_id = turn_that_wrote_files_many_times

        of_the_message = client.get(f"{_API}/diff/{chat_id}/m1").json()
        by_message = client.get(f"{_API}/diff/{chat_id}").json()

        expected = [("report.md", None, "report v3"), ("notes/todo.md", "todo t0", "todo t2")]
        assert [(d["path"], d["original"], d["current"]) for d in of_the_message] == expected
        assert [(d["path"], d["original"], d["current"]) for d in by_message["m1"]] == expected

    def test_reverting_the_turn_returns_every_file_to_the_text_before_the_turn(
        self, client: TestClient, chat_workspace: Path, turn_that_wrote_files_many_times: str
    ) -> None:
        chat_id = turn_that_wrote_files_many_times

        response = client.post(f"{_API}/message", json={"session_id": chat_id, "message_id": "m1"})

        assert not (chat_workspace / "report.md").exists()
        assert (chat_workspace / "notes" / "todo.md").read_text(encoding="utf-8") == "todo t0"
        body = response.json()
        assert (body["success"], sorted(body["reverted_files"]), body["warnings"]) == (
            True,
            ["notes/todo.md", "report.md"],
            [],
        )
        assert client.get(f"{_API}/changes/{chat_id}/m1").json() == []

    @pytest.mark.parametrize(
        ("first_turn", "second_turn"),
        [("a-first", "z-second"), ("z-first", "a-second")],
        ids=["ids_sort_with_the_turns", "ids_sort_against_the_turns"],
    )
    def test_reverting_the_session_returns_a_file_edited_in_two_turns_to_the_text_before_the_session(
        self, client: TestClient, chat_workspace: Path, first_turn: str, second_turn: str
    ) -> None:
        """Turns come back from disk in the order of their file names, which need not be the order they ran in."""
        todo = write_file(chat_workspace / "notes" / "todo.md", "todo t2")
        chat_id = _seed_chat(
            chat_workspace,
            {
                first_turn: [FileSnapshot("notes/todo.md", SnapshotOp.MODIFY, "todo t0", timestamp=100.0)],
                second_turn: [FileSnapshot("notes/todo.md", SnapshotOp.MODIFY, "todo t1", timestamp=200.0)],
            },
        )

        response = client.post(f"{_API}/session", json={"session_id": chat_id})

        body = response.json()
        assert (body["success"], body["reverted_files"], body["warnings"]) == (True, ["notes/todo.md"], [])
        assert todo.read_text(encoding="utf-8") == "todo t0"
