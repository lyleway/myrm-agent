"""Giving a forked chat worktrees of its own.

[INPUT]
- app.services.workspace.session_worktree.fork::isolate_forked_chat (POS: the service under test)
- app.services.workspace.session_worktree.isolate::isolate_chat (POS: makes the parent's copies)

[OUTPUT]
- Coverage that a fork of a chat that works in copies gets copies of its own cut from what the parent committed (and not
  from what it left uncommitted), that the folders a fork does not hold get none, that a fork that cannot get its copies
  is refused, and that a fork of a chat in its repository's own folder is isolated only when asked

[POS]
Two chats writing one directory overwrite each other, so a fork must never share a copy with its parent; and a fork the
user did not ask to isolate must not change the parent.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.database.dto import ChatWorktreeDTO
from app.services.workspace.session_worktree import store
from app.services.workspace.session_worktree.fork import isolate_forked_chat
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.paths import is_session_worktree_path
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure, SkipReason
from tests.support.session_worktree_kit import ChatFactory, GitRunner, RepoFactory, read_chat

pytestmark = pytest.mark.usefixtures("stored")

_AUTHOR = ("-c", "user.name=Developer", "-c", "user.email=developer@example.com")


async def _isolated_parent(make_repo: RepoFactory, make_chat: ChatFactory) -> tuple[str, Path, ChatWorktreeDTO]:
    repo = make_repo("app")
    parent = await make_chat(workspace=repo)
    (record,) = (await isolate_chat(parent, with_command=False)).worktrees
    return parent, repo, record


async def _fork_of(make_chat: ChatFactory, parent_record: ChatWorktreeDTO) -> str:
    """The chat a fork makes: it starts in the folder its parent works in, which is the parent's copy."""
    return await make_chat(workspace=parent_record.path)


class TestAForkOfAChatInCopies:
    async def test_gets_copies_of_its_own_whether_or_not_it_was_asked(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        parent, repo, parent_copy = await _isolated_parent(make_repo, make_chat)
        child = await _fork_of(make_chat, parent_copy)

        result = await isolate_forked_chat(parent, child, requested=False, with_command=False)

        assert result is not None
        (copy,) = result.worktrees
        assert copy.path != parent_copy.path and is_session_worktree_path(copy.path)
        assert copy.source_root == str(repo)
        assert copy.branch == f"myrm/chat-{child[:8]}"
        assert (await read_chat(child)).workspace_dir == copy.path
        assert (await read_chat(parent)).workspace_dir == parent_copy.path

    async def test_starts_from_what_the_parent_committed_and_not_from_what_it_left_uncommitted(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        parent, _, parent_copy = await _isolated_parent(make_repo, make_chat)
        (Path(parent_copy.path) / "committed.txt").write_text("kept\n", encoding="utf-8")
        git(parent_copy.path, "add", "-A")
        git(parent_copy.path, *_AUTHOR, "commit", "-q", "-m", "committed")
        (Path(parent_copy.path) / "wip.txt").write_text("unsaved\n", encoding="utf-8")
        child = await _fork_of(make_chat, parent_copy)

        result = await isolate_forked_chat(parent, child, requested=False, with_command=False)

        assert result is not None
        (copy,) = result.worktrees
        assert (Path(copy.path) / "committed.txt").read_text(encoding="utf-8") == "kept\n"
        assert not (Path(copy.path) / "wip.txt").exists()
        assert result.uncommitted_in_source == {copy.source_root: 1}
        assert copy.base_commit == parent_copy.base_commit
        assert (Path(parent_copy.path) / "wip.txt").read_text(encoding="utf-8") == "unsaved\n"

    async def test_gives_its_working_directory_back_as_its_parent_had_it_before(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        parent, repo, parent_copy = await _isolated_parent(make_repo, make_chat)
        child = await _fork_of(make_chat, parent_copy)

        result = await isolate_forked_chat(parent, child, requested=False, with_command=False)

        assert result is not None
        assert result.worktrees[0].previous_workspace_dir == str(repo)

    async def test_gets_no_copy_of_a_folder_it_does_not_hold(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        app, lib = make_repo("app"), make_repo("lib")
        parent = await make_chat(workspace=app, roots=[(lib, True)])
        copies = {record.source_root: record for record in (await isolate_chat(parent, with_command=False)).worktrees}
        child = await make_chat(workspace=copies[str(app)].path)  # a fork does not inherit the extra folders

        result = await isolate_forked_chat(parent, child, requested=False, with_command=False)

        assert result is not None
        assert [copy.source_root for copy in result.worktrees] == [str(app)]
        assert [copy.source_root for copy in await store.list_records(child)] == [str(app)]

    async def test_that_holds_none_of_its_parents_copies_needs_none(
        self, tmp_path: Path, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        parent, _, _ = await _isolated_parent(make_repo, make_chat)
        plain = tmp_path / "plain"
        plain.mkdir()
        child = await make_chat(workspace=plain)

        assert await isolate_forked_chat(parent, child, requested=False, with_command=False) is None
        assert await store.list_records(child) == []

    async def test_is_refused_when_one_of_its_copies_cannot_be_cut(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        parent, _, parent_copy = await _isolated_parent(make_repo, make_chat)
        child = await _fork_of(make_chat, parent_copy)
        shutil.rmtree(parent_copy.path)

        with pytest.raises(SessionWorktreeError) as refused:
            await isolate_forked_chat(parent, child, requested=False, with_command=False)

        assert refused.value.reason is SessionWorktreeFailure.FORK_NOT_ISOLATED
        assert parent_copy.source_root in str(refused.value)
        assert await store.list_records(child) == []


class TestAForkOfAChatInItsRepository:
    async def test_is_left_in_the_repository_unless_asked(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        repo = make_repo("app")
        parent, child = await make_chat(workspace=repo), await make_chat(workspace=repo)

        assert await isolate_forked_chat(parent, child, requested=False, with_command=False) is None

        assert await store.list_records(child) == []
        assert (await read_chat(child)).workspace_dir == str(repo)

    async def test_gets_copies_of_its_folders_when_asked(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        repo = make_repo("app")
        parent, child = await make_chat(workspace=repo), await make_chat(workspace=repo)

        result = await isolate_forked_chat(parent, child, requested=True, with_command=False)

        assert result is not None
        (copy,) = result.worktrees
        assert (await read_chat(child)).workspace_dir == copy.path
        assert (await read_chat(parent)).workspace_dir == str(repo)
        assert await store.list_records(parent) == []

    async def test_asked_to_isolate_a_folder_that_is_no_repository_is_skipped_not_refused(
        self, tmp_path: Path, make_chat: ChatFactory
    ) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        parent, child = await make_chat(workspace=plain), await make_chat(workspace=plain)

        result = await isolate_forked_chat(parent, child, requested=True, with_command=False)

        assert result is not None
        assert result.worktrees == ()
        assert [skip.reason for skip in result.skipped] == [SkipReason.NOT_A_REPOSITORY]
