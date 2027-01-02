"""Taking the copies of deleted chats away without losing what they changed.

[INPUT]
- app.services.workspace.session_worktree.remove::dispose_chat_worktrees, sweep_orphans (POS: the teardown under test)
- app.services.workspace.session_worktree.isolate::isolate_chat (POS: cuts the copy a sandbox test needs)
- app.services.infra.kept_sandboxes (POS: the registry the sweep reclaims a kept sandbox from)

[OUTPUT]
- Coverage that a deleted chat's uncommitted work is committed to its branch before the copy goes, that a copy that cannot
  be saved is kept and removed by the next sweep, that one failing copy does not stop the others, that a record the host
  does not own is dropped without touching its directory, that the sweep leaves the copies of chats that still exist, and
  that the sweep reclaims the sandbox a gone copy kept with its repository

[POS]
Deleting a chat is the one removal nobody confirms, so the teardown never discards: it saves first, and when it cannot save
it keeps the copy for the next sweep.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import settings
from app.database.dto import ChatWorktreeDTO
from app.database.models import Chat
from app.services.infra import kept_sandboxes
from app.services.workspace.git_identity import AGENT_IDENTITY
from app.services.workspace.session_worktree import remove, store
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.lock import chat_lock
from app.services.workspace.session_worktree.remove import dispose_chat_worktrees, sweep_orphans
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure
from tests.support.session_worktree_kit import ChatFactory, GitRunner, RepoFactory, copy_record

pytestmark = pytest.mark.usefixtures("stored")
_COMMITTER = ("-c", "user.name=Developer", "-c", "user.email=developer@example.com")


async def _isolated(make_repo: RepoFactory, make_chat: ChatFactory, name: str = "app") -> tuple[str, Path, ChatWorktreeDTO]:
    repo = make_repo(name)
    chat_id = await make_chat(workspace=repo)
    (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
    return chat_id, repo, record


async def _delete_chat(stored: AsyncSession, chat_id: str) -> None:
    await stored.execute(delete(Chat).where(Chat.id == chat_id))
    await stored.commit()


class TestTheWorkOfADeletedChat:
    async def test_is_committed_to_its_branch_before_the_copy_goes(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        (Path(record.path) / "README.md").write_text("edited\n", encoding="utf-8")
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")

        await dispose_chat_worktrees([chat_id])

        assert not os.path.lexists(record.path)
        assert await store.list_records(chat_id) == []
        assert git(repo, "log", "-1", "--format=%s", record.branch) == "Save the work of a deleted chat"
        assert git(repo, "log", "-1", "--format=%an <%ae>", record.branch) == f"{AGENT_IDENTITY.name} <{AGENT_IDENTITY.email}>"
        assert git(repo, "show", f"{record.branch}:new.txt") == "new"
        assert git(repo, "show", f"{record.branch}:README.md") == "edited"
        assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1

    async def test_that_was_already_committed_stays_on_the_branch(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        (Path(record.path) / "done.txt").write_text("done\n", encoding="utf-8")
        git(record.path, "add", "-A")
        git(record.path, "-c", "user.name=D", "-c", "user.email=d@example.com", "commit", "-q", "-m", "done")

        await dispose_chat_worktrees([chat_id])

        assert git(repo, "log", "-1", "--format=%s", record.branch) == "done"

    async def test_a_clean_copy_leaves_no_branch(self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)

        await dispose_chat_worktrees([chat_id])

        assert not os.path.lexists(record.path)
        assert git(repo, "branch", "--list", record.branch) == ""

    async def test_the_repository_itself_is_not_touched(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        (repo / "mine.txt").write_text("mine\n", encoding="utf-8")
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")

        await dispose_chat_worktrees([chat_id])

        assert (repo / "mine.txt").read_text(encoding="utf-8") == "mine\n"
        assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"

    async def test_a_detached_head_with_edits_is_rescued_to_a_detached_branch(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        git(record.path, "checkout", "-q", "--detach", "HEAD")
        (Path(record.path) / "edit.txt").write_text("saved\n", encoding="utf-8")

        await dispose_chat_worktrees([chat_id])

        rescue = f"{record.branch}-detached"
        assert not os.path.lexists(record.path)
        assert git(repo, "show", f"{rescue}:edit.txt") == "saved"
        assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"


class TestACopyThatCannotBeSaved:
    async def test_is_kept_and_removed_by_the_next_sweep(
        self,
        make_repo: RepoFactory,
        make_chat: ChatFactory,
        stored: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        git: GitRunner,
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")
        await _delete_chat(stored, chat_id)

        async def cannot_commit(*args: object, **kwargs: object) -> bool:
            return False

        with monkeypatch.context() as unable:
            unable.setattr(remove, "commit_if_dirty", cannot_commit)
            await dispose_chat_worktrees([chat_id])
            assert (Path(record.path) / "new.txt").read_text(encoding="utf-8") == "new\n"
            assert [item.id for item in await store.list_records(chat_id)] == [record.id]
            await sweep_orphans()
            assert os.path.isdir(record.path)

        await sweep_orphans()

        assert not os.path.lexists(record.path)
        assert await store.list_records(chat_id) == []
        assert git(repo, "show", f"{record.branch}:new.txt") == "new"

    async def test_does_not_stop_the_copies_after_it(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first_chat, _, first = await _isolated(make_repo, make_chat, "one")
        second_chat, _, second = await _isolated(make_repo, make_chat, "two")
        real_delete = remove._delete_directory

        async def failing_first(record: ChatWorktreeDTO) -> None:
            if record.id == first.id:
                raise SessionWorktreeError(SessionWorktreeFailure.REMOVE_FAILED, "busy")
            await real_delete(record)

        monkeypatch.setattr(remove, "_delete_directory", failing_first)

        await dispose_chat_worktrees([first_chat, second_chat])

        assert os.path.isdir(first.path)
        assert [item.id for item in await store.list_records(first_chat)] == [first.id]
        assert not os.path.lexists(second.path)
        assert await store.list_records(second_chat) == []


class TestARecordTheHostDoesNotOwn:
    async def test_is_dropped_and_its_directory_is_left_alone(
        self, tmp_path: Path, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        precious = tmp_path / "precious"
        precious.mkdir()
        (precious / "keep.txt").write_text("mine", encoding="utf-8")
        chat_id = await make_chat(workspace=make_repo("app"))
        await store.add_record(copy_record(chat_id, path=str(precious)))

        await dispose_chat_worktrees([chat_id])

        assert (precious / "keep.txt").read_text(encoding="utf-8") == "mine"
        assert await store.list_records(chat_id) == []

    async def test_a_copy_whose_directory_is_gone_is_just_forgotten(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        shutil.rmtree(record.path)

        await dispose_chat_worktrees([chat_id])

        assert await store.list_records(chat_id) == []
        assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
        assert git(repo, "branch", "--list", record.branch) == ""


class TestTheTeardownWaitsItsTurn:
    async def test_does_not_start_while_something_else_is_working_on_the_chat(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)
        looked_at: list[str] = []
        records_of = remove.list_records

        async def spy(chat: str) -> list[ChatWorktreeDTO]:
            looked_at.append(chat)
            return await records_of(chat)

        monkeypatch.setattr(remove, "list_records", spy)

        async with chat_lock(chat_id):
            teardown = asyncio.create_task(dispose_chat_worktrees([chat_id]))
            for _ in range(5):
                await asyncio.sleep(0)
            assert looked_at == []
            assert os.path.isdir(record.path)

        await teardown
        assert looked_at == [chat_id]
        assert not os.path.lexists(record.path)


class TestTheSweep:
    async def test_removes_the_copies_of_chats_that_are_gone_and_leaves_the_others(
        self, make_repo: RepoFactory, make_chat: ChatFactory, stored: AsyncSession
    ) -> None:
        kept_chat, _, kept = await _isolated(make_repo, make_chat, "kept")
        gone_chat, _, gone = await _isolated(make_repo, make_chat, "gone")
        await _delete_chat(stored, gone_chat)

        await sweep_orphans()

        assert os.path.isdir(kept.path)
        assert [item.id for item in await store.list_records(kept_chat)] == [kept.id]
        assert not os.path.lexists(gone.path)
        assert await store.list_records(gone_chat) == []

    async def test_does_nothing_when_no_chat_is_gone(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)

        await sweep_orphans()

        assert os.path.isdir(record.path)
        assert [item.id for item in await store.list_records(chat_id)] == [record.id]

    async def test_reclaims_the_sandbox_a_gone_copy_kept_with_its_repository(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        make_chat: ChatFactory,
        stored: AsyncSession,
        git: GitRunner,
    ) -> None:
        harness = Path(os.path.realpath(tmp_path / "harness"))
        monkeypatch.setattr(settings.database, "harness_dir", str(harness))
        sandbox = harness / "workspaces" / "chat_owner"
        sandbox.mkdir(parents=True)
        git(sandbox, "init", "-q", "-b", "main")
        (sandbox / "README.md").write_text("hello\n", encoding="utf-8")
        git(sandbox, "add", "-A")
        git(sandbox, *_COMMITTER, "commit", "-q", "-m", "first")
        chat_id = await make_chat(workspace=sandbox)
        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
        await _delete_chat(stored, chat_id)
        # The owner was deleted for good while the copy worked in its sandbox, so the sandbox was kept for the copy.
        kept_sandboxes.keep({"chat_owner"})

        await sweep_orphans()

        assert not os.path.lexists(record.path)
        assert not sandbox.exists(), "the sandbox outlived the copy that kept it"
        assert kept_sandboxes.kept_names() == frozenset()
