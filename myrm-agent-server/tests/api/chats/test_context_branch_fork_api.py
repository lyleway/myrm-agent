"""API tests for context branch snapshot fork.

[INPUT]
- app.services.chat.context_branch_fork::ContextBranchForkService (POS: the bookmark fork under test, through its route)
- app.services.chat.chat_todo_sync::resolve_session_todo_store (POS: the list a chat shows)
- tests.support.branch_plan (POS: the real todo_write and the snapshot the real collector saves for the parent's list)

[OUTPUT]
- Coverage that a bookmark fork, whose messages carry no plan slot, gets neither a list file nor a list, while its parent
  keeps the list it had, so the file and the branch agree on the child

[POS]
A bookmark snapshot keeps five message keys and no plan, so the child's branch folds to no list and the child gets no
file. That is consistent on purpose; a test here stops a later change from copying the parent's file into the child.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace
from myrm_agent_harness.runtime.paths.execution_paths import PERSISTENT_ROOT_ENV

from app.services.chat.chat_todo_sync import resolve_session_todo_store
from tests.support.branch_plan import READING_PLAN, saved_extra_data, store_chat, turn_todo_write
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="chats")


@pytest.fixture
async def async_client() -> httpx.AsyncClient:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Content-Type": "application/json"},
        timeout=60.0,
    ) as client:
        yield client


async def _create_chat(chat_id: str) -> None:
    from app.database.models.chat import Chat
    from app.platform_utils import get_session_factory

    session_factory = get_session_factory()
    async with session_factory() as db:
        db.add(
            Chat(
                id=chat_id,
                title="Branch fork probe",
                action_mode="agent",
                source="web",
            )
        )
        await db.commit()


@pytest.mark.asyncio
async def test_fork_context_branch_missing_snapshot_returns_400(
    async_client: httpx.AsyncClient,
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "persistent"
    root.mkdir()
    monkeypatch.setenv(PERSISTENT_ROOT_ENV, str(root))

    chat_id = f"test-branch-missing-{uuid.uuid4().hex[:8]}"
    await _create_chat(chat_id)

    branch_res = await async_client.post(
        f"/api/v1/chats/{chat_id}/context/branches",
        json={"snapshot_path": ".context/missing.jsonl", "label": "Missing"},
    )
    assert branch_res.status_code == 200, branch_res.text
    branch_id = branch_res.json()["data"]["branch_id"]

    fork_res = await async_client.post(
        f"/api/v1/chats/{chat_id}/context/branches/{branch_id}/fork",
    )
    assert fork_res.status_code == 400, fork_res.text


@pytest.mark.asyncio
async def test_a_bookmark_fork_gets_neither_a_list_file_nor_a_list(
    async_client: httpx.AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "persistent"
    (root / ".context").mkdir(parents=True)
    monkeypatch.setenv(PERSISTENT_ROOT_ENV, str(root))
    workspace = tmp_path / "project"
    workspace.mkdir()
    parent = str(uuid.uuid4())
    reading = turn_todo_write(workspace, parent, READING_PLAN)
    await store_chat(parent, workspace, [("user", "Plan it", None), ("assistant", "Planned", saved_extra_data(reading))])
    (root / ".context" / "snap.jsonl").write_text(
        '{"type": "human", "content": "Plan it"}\n{"type": "ai", "content": "Planned"}\n', encoding="utf-8"
    )
    branch_res = await async_client.post(
        f"/api/v1/chats/{parent}/context/branches",
        json={"snapshot_path": ".context/snap.jsonl", "label": "Before"},
    )
    assert branch_res.status_code == 200, branch_res.text
    branch_id = branch_res.json()["data"]["branch_id"]

    fork_res = await async_client.post(f"/api/v1/chats/{parent}/context/branches/{branch_id}/fork")

    assert fork_res.status_code == 200, fork_res.text
    child = fork_res.json()["data"]["new_chat_id"]
    assert read_todos_sync_from_workspace(str(workspace), parent) is not None, "the parent keeps its list"
    assert read_todos_sync_from_workspace(str(workspace), child) is None
    assert await resolve_session_todo_store(child) is None
