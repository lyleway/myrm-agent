"""E2E: permanently deleting chats removes the context they left in the context root, and no other chat's.

Every link is real: the HTTP routes, the chat database, a turn on the model ``.env.test`` names, and a filesystem and
access tracker under a context root of their own. The chats' context comes from the features that write there (pinned
files, snapshot bookmarks, an offloaded snapshot with its access record), so deletion is judged against what a session
leaves behind, not against what a fake planted.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.runtime.context.file_access_tracker import get_file_access_tracker, reset_tracker
from myrm_agent_harness.runtime.paths.execution_paths import PERSISTENT_ROOT_ENV, ensure_context_dir_exists

from tests.api.agent.utils import check_e2e_errors, get_lite_model_selection
from tests.support.test_secrets import apply_test_secrets_to_environ, resolve_test_env

apply_test_secrets_to_environ()

SNAPSHOT_NAME = "1700000000_ab12cd34.jsonl.gz"
PINNED_FILES = ["notes.md"]


@pytest.fixture
def context_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A context root of its own, with the shared access tracker rebuilt inside it."""
    volume = tmp_path / "volume"
    volume.mkdir()
    monkeypatch.setenv(PERSISTENT_ROOT_ENV, str(volume))
    asyncio.run(reset_tracker())
    yield volume / ".context"
    asyncio.run(reset_tracker())


def _collect_agent_stream(client: TestClient, payload: dict[str, object]) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    with client.stream("POST", "/api/v1/agents/agent-stream", json=payload, timeout=180.0) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if not line or not line.startswith("data: "):
                continue
            if line[6:] == "[DONE]":
                break
            try:
                event = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict):
                events.append(event)
    return events


def _create_chat(client: TestClient, chat_id: str) -> None:
    assert client.post("/api/v1/chats/", json={"chat_id": chat_id}).status_code == 200


def _leave_context(client: TestClient, chat_id: str) -> Path:
    """Leave what a session leaves in the context root: its pins and bookmark, and an offloaded snapshot that is tracked."""
    assert client.put(f"/api/v1/chats/{chat_id}/context/pins", json={"files": PINNED_FILES}).status_code == 200
    snapshot = Path(ensure_context_dir_exists(chat_id, "snapshots")) / SNAPSHOT_NAME
    snapshot.write_bytes(b"snapshot")
    bookmark = client.post(
        f"/api/v1/chats/{chat_id}/context/branches",
        json={"snapshot_path": f".context/{chat_id}/snapshots/{SNAPSHOT_NAME}", "label": "bookmark"},
    )
    assert bookmark.status_code == 200
    asyncio.run(_record_access(snapshot, chat_id))
    return snapshot.parent.parent


async def _record_access(snapshot: Path, chat_id: str) -> None:
    tracker = await get_file_access_tracker()
    await tracker.record_access(str(snapshot), chat_id)


async def _tracked_file_count(chat_id: str) -> int:
    tracker = await get_file_access_tracker()
    return len(await tracker.get_session_files(chat_id))


def _assert_held(chat_id: str, session_dir: Path) -> None:
    """The context root still holds everything the chat left: its manifests, its snapshot and the snapshot's access record."""
    assert {"snapshots", "branches.json", "pinned_context_files.json"} <= {path.name for path in session_dir.iterdir()}
    assert (session_dir / "snapshots" / SNAPSHOT_NAME).is_file()
    assert asyncio.run(_tracked_file_count(chat_id)) == 1


def _assert_removed(chat_id: str, session_dir: Path) -> None:
    assert not session_dir.exists()
    assert asyncio.run(_tracked_file_count(chat_id)) == 0


def _api_pins_and_bookmarks(client: TestClient, chat_id: str) -> tuple[list[str], int]:
    pins = client.get(f"/api/v1/chats/{chat_id}/context/pins")
    branches = client.get(f"/api/v1/chats/{chat_id}/context/branches")
    assert pins.status_code == 200 and branches.status_code == 200
    return pins.json()["data"]["files"], len(branches.json()["data"]["branches"])


def _trashed_ids(client: TestClient) -> set[str]:
    response = client.get("/api/v1/chats/trash")
    assert response.status_code == 200
    return {item["id"] for item in response.json()["data"]["items"]}


@pytest.mark.e2e
@pytest.mark.skipif(
    not resolve_test_env("LITE_API_KEY") and not resolve_test_env("BASIC_API_KEY"),
    reason="E2E test requires LITE_API_KEY or BASIC_API_KEY",
)
def test_permanent_deletion_removes_only_the_deleted_chats_context(client: TestClient, context_root: Path) -> None:
    deleted_id = f"ctxdel_{uuid.uuid4().hex[:10]}"
    trashed_id = f"ctxtrash_{uuid.uuid4().hex[:10]}"
    kept_id = f"ctxkeep_{uuid.uuid4().hex[:10]}"

    # A real turn gives the chat stored history, so the deletion also has real rows and a real workspace to dispose of.
    _create_chat(client, deleted_id)
    turn = {
        "messageId": f"msg_{uuid.uuid4().hex[:8]}",
        "chatId": deleted_id,
        "query": "Reply with the single word OK. Do not call any tool.",
        "modelSelection": get_lite_model_selection(),
        "actionMode": "agent",
    }
    events = _collect_agent_stream(client, turn)
    check_e2e_errors(events)
    answer = "".join(str(event.get("data", "")) for event in events if event.get("type") in ("message", "reasoning"))
    assert answer.strip(), f"the model gave no answer, events={events}"
    stored = client.get(f"/api/v1/chats/{deleted_id}")
    assert stored.status_code == 200 and stored.json()["data"]["message_count"] >= 2

    for chat_id in (trashed_id, kept_id):
        _create_chat(client, chat_id)
    session_dirs = {chat_id: _leave_context(client, chat_id) for chat_id in (deleted_id, trashed_id, kept_id)}
    for chat_id, session_dir in session_dirs.items():
        assert session_dir == context_root / chat_id
        _assert_held(chat_id, session_dir)

    # The trash keeps the chat restorable, so it keeps everything the chat left.
    assert client.delete(f"/api/v1/chats/{deleted_id}").status_code == 200
    assert deleted_id in _trashed_ids(client)
    _assert_held(deleted_id, session_dirs[deleted_id])

    assert client.delete(f"/api/v1/chats/trash/{deleted_id}").status_code == 200
    assert deleted_id not in _trashed_ids(client)
    assert client.get(f"/api/v1/chats/{deleted_id}").status_code == 404
    _assert_removed(deleted_id, session_dirs[deleted_id])
    _assert_held(kept_id, session_dirs[kept_id])
    assert _api_pins_and_bookmarks(client, kept_id) == (PINNED_FILES, 1)

    # A chat that later takes the deleted id starts with no pins or bookmarks of the old one.
    _create_chat(client, deleted_id)
    assert _api_pins_and_bookmarks(client, deleted_id) == ([], 0)

    # Emptying the trash disposes of what it holds the same way, and only that.
    assert client.delete(f"/api/v1/chats/{trashed_id}").status_code == 200
    _assert_held(trashed_id, session_dirs[trashed_id])
    emptied = client.delete("/api/v1/chats/trash")
    assert emptied.status_code == 200 and emptied.json()["data"]["deleted_count"] == 1
    _assert_removed(trashed_id, session_dirs[trashed_id])
    _assert_held(kept_id, session_dirs[kept_id])
    assert _api_pins_and_bookmarks(client, kept_id) == (PINNED_FILES, 1)
