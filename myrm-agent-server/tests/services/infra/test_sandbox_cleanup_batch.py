"""Cleaning many chats must scan the shared artifact vault once, not once per chat; a chat leaves no sandbox behind unless
another chat still works in it, and that sandbox goes with its last chat."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from myrm_agent_harness.agent.artifacts.vault import ArtifactVault, VaultObject
from sqlalchemy import delete

from app.config.settings import settings
from app.database.models import Chat, ChatWorktree
from app.platform_utils import get_session_factory
from app.services.infra import kept_sandboxes
from app.services.infra.sandbox_cleanup import cleanup_chat_workspace, cleanup_chat_workspaces, reclaim_unused_sandboxes


@pytest.fixture
def harness_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings.database, "harness_dir", str(tmp_path))
    return tmp_path


def _filenames(vault: ArtifactVault) -> list[str]:
    return sorted(obj.filename for obj in vault.list_objects())


@pytest.mark.asyncio
async def test_batch_cleanup_purges_the_vault_objects_of_every_chat_with_one_scan(
    harness_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vault = ArtifactVault(str(harness_dir))
    vault.put("a", "subagent_chat-a.md", description="output of a")
    vault.put("b", "subagent_chat-b.md", description="output of b")
    vault.put("other", "subagent_chat-other.md", description="output of another chat")

    scans = 0
    list_objects = ArtifactVault.list_objects

    def counting_list_objects(self: ArtifactVault) -> list[VaultObject]:
        nonlocal scans
        scans += 1
        return list_objects(self)

    monkeypatch.setattr(ArtifactVault, "list_objects", counting_list_objects)

    results = await cleanup_chat_workspaces(["chat-a", "chat-b"])

    assert results == {"storage_workspace": True, "artifact_vault": True}
    assert scans == 1
    assert _filenames(vault) == ["subagent_chat-other.md"]


@pytest.mark.asyncio
async def test_single_chat_cleanup_purges_the_session_vault_and_the_shared_vault(harness_dir: Path) -> None:
    shared = ArtifactVault(str(harness_dir))
    shared.put("shared", "subagent_chat-x.md", description="shared output")
    session_workspace = harness_dir / "workspaces" / "chat_chat-x"
    session_workspace.mkdir(parents=True)
    session = ArtifactVault(str(session_workspace))
    session.put("session", "report.md", description="session output")

    assert await cleanup_chat_workspace("chat-x") == {"storage_workspace": True, "artifact_vault": True}

    assert _filenames(shared) == []
    assert _filenames(session) == []


@pytest.mark.asyncio
async def test_cleaning_no_chats_touches_nothing(harness_dir: Path) -> None:
    entries_before = set(harness_dir.rglob("*"))

    assert await cleanup_chat_workspaces([]) == {"storage_workspace": True, "artifact_vault": True}

    assert set(harness_dir.rglob("*")) == entries_before


@pytest.mark.asyncio
async def test_vault_cleanup_does_not_stall_the_event_loop(harness_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A vault scan walks and unlinks files; on the loop it froze every other request for the whole purge."""

    def slow_purge(self: ArtifactVault, task_ids: object) -> int:
        time.sleep(0.5)
        return 0

    monkeypatch.setattr(ArtifactVault, "purge_by_task_ids", slow_purge)
    heartbeats = 0

    async def heartbeat() -> None:
        nonlocal heartbeats
        while True:
            await asyncio.sleep(0.01)
            heartbeats += 1

    ticker = asyncio.create_task(heartbeat())
    try:
        assert await cleanup_chat_workspaces(["chat-slow"]) == {"storage_workspace": True, "artifact_vault": True}
    finally:
        ticker.cancel()

    # 0.5 s of purge leaves room for ~50 beats; a blocked loop manages at most one.
    assert heartbeats >= 20


@pytest.mark.asyncio
async def test_a_sandbox_no_run_has_registered_is_removed_with_its_chat(harness_dir: Path) -> None:
    """A long pasted message is saved into the sandbox before the chat's first run."""
    pastes = harness_dir / "workspaces" / "chat_chat-y" / ".myrm" / "pastes"
    pastes.mkdir(parents=True)
    (pastes / "payload_1.md").write_text("pasted text", encoding="utf-8")
    neighbour = harness_dir / "workspaces" / "chat_chat-z"
    neighbour.mkdir(parents=True)

    assert await cleanup_chat_workspace("chat-y") == {"storage_workspace": True, "artifact_vault": True}

    assert not (harness_dir / "workspaces" / "chat_chat-y").exists()
    assert neighbour.exists()


@pytest.mark.asyncio
async def test_a_chat_id_that_could_name_a_path_outside_the_sandboxes_removes_nothing(harness_dir: Path) -> None:
    bystander = harness_dir / "bystander"
    bystander.mkdir()
    (harness_dir / "workspaces" / "chat_x").mkdir(parents=True)

    await cleanup_chat_workspace("x/../../bystander")

    assert bystander.exists()


@pytest.mark.asyncio
async def test_a_sandbox_another_chat_works_in_is_kept_with_its_vault_until_that_chat_leaves(harness_dir: Path) -> None:
    """A fork works in its parent's sandbox: deleting the parent keeps the folder and the vault objects inside it."""
    folder = harness_dir / "workspaces" / "chat_chat-parent"
    folder.mkdir(parents=True)
    ArtifactVault(str(folder)).put("parent", "report.md", description="the parent's output")
    now = datetime.now(UTC)
    async with get_session_factory()() as session:
        session.add(Chat(id="chat-fork", title="Fork", source="web", workspace_dir=str(folder), created_at=now, updated_at=now))
        await session.commit()
    try:
        assert await cleanup_chat_workspace("chat-parent") == {"storage_workspace": True, "artifact_vault": True}

        assert folder.exists()
        assert _filenames(ArtifactVault(str(folder))) == ["report.md"]
        assert "chat_chat-parent" in kept_sandboxes.kept_names()
    finally:
        async with get_session_factory()() as session:
            await session.execute(delete(Chat).where(Chat.id == "chat-fork"))
            await session.commit()


@pytest.mark.asyncio
async def test_a_kept_sandbox_is_reclaimed_once_no_chat_works_in_it(harness_dir: Path) -> None:
    folder = harness_dir / "workspaces" / "chat_chat-gone"
    folder.mkdir(parents=True)
    kept_sandboxes.keep({"chat_chat-gone"})

    await reclaim_unused_sandboxes()

    assert not folder.exists()
    assert kept_sandboxes.kept_names() == frozenset()


@pytest.mark.asyncio
async def test_a_chat_below_a_sandbox_or_holding_a_folder_in_it_keeps_the_sandbox_but_a_resembling_name_does_not(
    harness_dir: Path,
) -> None:
    """A chat may point its working folder or an extra folder at any directory, so a folder inside a sandbox is held even
    when it is not the sandbox itself; a folder that only extends a sandbox's name is a different folder."""
    below = harness_dir / "workspaces" / "chat_chat-below"
    (below / "app").mkdir(parents=True)
    extra = harness_dir / "workspaces" / "chat_chat-extra"
    (extra / "docs").mkdir(parents=True)
    resembling = harness_dir / "workspaces" / "chat_chat-resembling"
    resembling.mkdir(parents=True)
    now = datetime.now(UTC)
    holders = [
        Chat(id="holder-below", title="Below", source="web", workspace_dir=str(below / "app"), created_at=now, updated_at=now),
        Chat(
            id="holder-extra",
            title="Extra",
            source="web",
            workspace_dir=str(harness_dir / "elsewhere"),
            session_access_roots=[{"path": str(extra / "docs"), "writable": True}],
            created_at=now,
            updated_at=now,
        ),
        Chat(
            id="holder-resembling",
            title="Resembling",
            source="web",
            workspace_dir=str(harness_dir / "workspaces" / "chat_chat-resembling-2"),
            created_at=now,
            updated_at=now,
        ),
    ]
    async with get_session_factory()() as session:
        session.add_all(holders)
        await session.commit()
    try:
        assert await cleanup_chat_workspaces(["chat-below", "chat-extra", "chat-resembling"]) == {
            "storage_workspace": True,
            "artifact_vault": True,
        }

        assert below.exists()
        assert extra.exists()
        assert not resembling.exists(), "a sandbox no chat works in was kept because another folder only resembles its name"
        assert {"chat_chat-below", "chat_chat-extra"} <= kept_sandboxes.kept_names()
    finally:
        async with get_session_factory()() as session:
            await session.execute(delete(Chat).where(Chat.id.in_([holder.id for holder in holders])))
            await session.commit()


@pytest.mark.asyncio
async def test_a_sandbox_holding_the_repository_of_a_copy_stays_until_the_copy_row_is_gone(harness_dir: Path) -> None:
    """An isolated copy commits into the repository it was cut from, so that repository's sandbox outlives the chat that owns
    it: even with no chat working in the sandbox, the folder goes only once the copy's row is removed."""
    folder = harness_dir / "workspaces" / "chat_chat-owner"
    (folder / "repo").mkdir(parents=True)
    copy = ChatWorktree(
        id="copy-held",
        chat_id="chat-copy",
        source_root=str(folder / "repo"),
        path=str(harness_dir / "session-worktrees" / "copy-held"),
        branch="copy-held-branch",
        base_commit="a" * 40,
    )
    async with get_session_factory()() as session:
        session.add(copy)
        await session.commit()
    try:
        assert await cleanup_chat_workspace("chat-owner") == {"storage_workspace": True, "artifact_vault": True}
        await reclaim_unused_sandboxes()
        assert folder.exists(), "the repository of a live copy was removed"
        assert "chat_chat-owner" in kept_sandboxes.kept_names()

        async with get_session_factory()() as session:
            await session.execute(delete(ChatWorktree).where(ChatWorktree.id == "copy-held"))
            await session.commit()
        await reclaim_unused_sandboxes()

        assert not folder.exists()
        assert "chat_chat-owner" not in kept_sandboxes.kept_names()
    finally:
        async with get_session_factory()() as session:
            await session.execute(delete(ChatWorktree).where(ChatWorktree.id == "copy-held"))
            await session.commit()


@pytest.mark.asyncio
async def test_a_sandbox_inside_the_repository_of_a_copy_stays_until_the_copy_row_is_gone(harness_dir: Path) -> None:
    """A repository can enclose the whole harness directory, and a copy cut from it commits into it: the sandbox inside it
    goes only once the copy's row is removed."""
    folder = harness_dir / "workspaces" / "chat_chat-enclosed"
    folder.mkdir(parents=True)
    copy = ChatWorktree(
        id="copy-enclosing",
        chat_id="chat-enclosed-copy",
        source_root=str(harness_dir),
        path=str(harness_dir / "session-worktrees" / "copy-enclosing"),
        branch="copy-enclosing-branch",
        base_commit="b" * 40,
    )
    async with get_session_factory()() as session:
        session.add(copy)
        await session.commit()
    try:
        assert await cleanup_chat_workspace("chat-enclosed") == {"storage_workspace": True, "artifact_vault": True}
        await reclaim_unused_sandboxes()
        assert folder.exists(), "the sandbox inside the repository of a live copy was removed"

        async with get_session_factory()() as session:
            await session.execute(delete(ChatWorktree).where(ChatWorktree.id == "copy-enclosing"))
            await session.commit()
        await reclaim_unused_sandboxes()

        assert not folder.exists()
        assert "chat_chat-enclosed" not in kept_sandboxes.kept_names()
    finally:
        async with get_session_factory()() as session:
            await session.execute(delete(ChatWorktree).where(ChatWorktree.id == "copy-enclosing"))
            await session.commit()


@pytest.mark.asyncio
async def test_a_repository_beside_a_sandbox_does_not_keep_it(harness_dir: Path) -> None:
    """Only a repository that encloses a sandbox or lies inside it shares its files with it; a sibling's copy leaves it alone."""
    folder = harness_dir / "workspaces" / "chat_chat-free"
    folder.mkdir(parents=True)
    sibling = harness_dir / "other-repository"
    sibling.mkdir()
    copy = ChatWorktree(
        id="copy-sibling",
        chat_id="chat-sibling-copy",
        source_root=str(sibling),
        path=str(harness_dir / "session-worktrees" / "copy-sibling"),
        branch="copy-sibling-branch",
        base_commit="c" * 40,
    )
    async with get_session_factory()() as session:
        session.add(copy)
        await session.commit()
    try:
        assert await cleanup_chat_workspace("chat-free") == {"storage_workspace": True, "artifact_vault": True}
        assert not folder.exists()
    finally:
        async with get_session_factory()() as session:
            await session.execute(delete(ChatWorktree).where(ChatWorktree.id == "copy-sibling"))
            await session.commit()
