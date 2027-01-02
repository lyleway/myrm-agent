"""Removing a chat's copy at the user's request.

[INPUT]
- app.services.workspace.session_worktree.remove::remove_copy (POS: the service under test)
- app.services.workspace.session_worktree.isolate::isolate_chat (POS: makes the copies that are removed)

[OUTPUT]
- Coverage that a removal gives the chat its folders back, refuses while uncommitted files would be lost, keeps the branch
  when it holds commits no other branch has, copes with a copy that is damaged or whose directory is gone, never acts on a
  record that points outside the host's directory, and is refused while a turn runs

[POS]
Removal is the one place where the app deletes a directory on the user's disk, so these tests hold two lines: what was
done in a copy is never lost without the user's word, and nothing outside the host's own directory is ever deleted.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.dto import ChatWorktreeDTO
from app.database.models import ChatWorktree
from app.services.agent.turn_lease import hold_chat
from app.services.workspace.session_worktree import remove, store
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.remove import dispose_chat_worktrees, remove_copy
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure
from tests.support.session_worktree_kit import ChatFactory, GitRunner, RepoFactory, copy_record, read_chat

pytestmark = pytest.mark.usefixtures("stored")

_AUTHOR = ("-c", "user.name=Developer", "-c", "user.email=developer@example.com")


async def _isolated(make_repo: RepoFactory, make_chat: ChatFactory) -> tuple[str, Path, ChatWorktreeDTO]:
    repo = make_repo("app")
    chat_id = await make_chat(workspace=repo)
    (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
    return chat_id, repo, record


def _commit(git: GitRunner, copy: str, name: str) -> None:
    (Path(copy) / name).write_text(name, encoding="utf-8")
    git(copy, "add", "-A")
    git(copy, *_AUTHOR, "commit", "-q", "-m", f"add {name}")


def _worktrees_of(git: GitRunner, repo: Path) -> int:
    return git(repo, "worktree", "list", "--porcelain").count("worktree ")


class TestACleanCopy:
    async def test_goes_and_the_chat_works_in_the_repository_again(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)

        await remove_copy(chat_id, record.id, discard=False)

        assert not os.path.lexists(record.path)
        assert await store.list_records(chat_id) == []
        assert (await read_chat(chat_id)).workspace_dir == str(repo)
        assert _worktrees_of(git, repo) == 1

    async def test_takes_its_branch_with_it_when_it_made_no_commit(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)

        result = await remove_copy(chat_id, record.id, discard=False)

        assert (result.kept_branch, result.kept_commits) == (None, 0)
        assert git(repo, "branch", "--list", record.branch) == ""

    async def test_leaves_its_branch_when_it_holds_commits_no_other_branch_has(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        _commit(git, record.path, "one.txt")
        _commit(git, record.path, "two.txt")

        result = await remove_copy(chat_id, record.id, discard=False)

        assert (result.kept_branch, result.kept_commits) == (record.branch, 2)
        assert git(repo, "log", "--format=%s", record.branch, "-2").splitlines() == ["add two.txt", "add one.txt"]
        assert not os.path.lexists(record.path)

    async def test_takes_its_branch_when_every_commit_is_on_another_branch(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        _commit(git, record.path, "one.txt")
        git(repo, "merge", "--ff-only", record.branch)

        result = await remove_copy(chat_id, record.id, discard=False)

        assert (result.kept_branch, result.kept_commits) == (None, 0)
        assert git(repo, "branch", "--list", record.branch) == ""
        assert (repo / "one.txt").exists()

    async def test_can_be_made_again_afterwards(self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        _commit(git, record.path, "one.txt")
        await remove_copy(chat_id, record.id, discard=False)

        (again,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        assert again.id != record.id
        assert again.branch == f"{record.branch}-2"
        assert (await read_chat(chat_id)).workspace_dir == again.path
        assert git(repo, "branch", "--list", record.branch) != ""


class TestHowTheDirectoryGoes:
    async def test_git_removes_what_it_knows_and_the_host_deletes_nothing_itself(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        asked: list[tuple[str, str]] = []
        removed_by_git = remove.remove_worktree

        async def spy(base_dir: str, path: str, *, context: str) -> bool:
            asked.append((base_dir, path))
            return await removed_by_git(base_dir, path, context=context)

        def deleted_by_the_host(path: str) -> None:
            raise AssertionError("the host deleted a directory that git had already removed")

        monkeypatch.setattr(remove, "remove_worktree", spy)
        monkeypatch.setattr(remove, "shutil", SimpleNamespace(rmtree=deleted_by_the_host))

        await remove_copy(chat_id, record.id, discard=False)

        assert asked == [(str(repo), record.path)]
        assert not os.path.lexists(record.path)

    async def test_a_directory_git_refuses_to_remove_is_deleted_by_the_host_and_forgotten_by_the_repository(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        monkeypatch.setattr(remove, "remove_worktree", _no_removal)

        await remove_copy(chat_id, record.id, discard=False)

        assert not os.path.lexists(record.path)
        assert _worktrees_of(git, repo) == 1
        assert git(repo, "branch", "--list", record.branch) == ""


class TestARepositoryThatIsGone:
    async def test_leaves_no_branch_to_settle_and_the_copy_still_goes(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        shutil.rmtree(repo)

        result = await remove_copy(chat_id, record.id, discard=True)

        assert (result.kept_branch, result.kept_commits) == (None, 0)
        assert not os.path.lexists(record.path)
        assert await store.list_records(chat_id) == []


class TestAnotherRootOfTheChat:
    async def test_only_the_removed_copys_paths_go_back(
        self, make_repo: RepoFactory, make_chat: ChatFactory, stored: AsyncSession
    ) -> None:
        app, lib = make_repo("app"), make_repo("lib")
        chat_id = await make_chat(workspace=app, roots=[(lib, True)])
        records = {record.source_root: record for record in (await isolate_chat(chat_id, with_command=False)).worktrees}

        await remove_copy(chat_id, records[str(lib)].id, discard=False)

        chat = await read_chat(chat_id)
        assert chat.workspace_dir == records[str(app)].path
        assert [root["path"] for root in chat.session_access_roots or []] == [str(lib)]
        assert [record.id for record in await store.list_records(chat_id)] == [records[str(app)].id]

    async def test_roots_that_end_up_in_one_place_are_listed_once_as_the_first_of_them(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        await store.repoint_chat(
            chat_id,
            lambda chat: {
                "session_access_roots": [
                    {"path": record.path, "writable": True, "label": "the copy", "source": "persisted"},
                    {"path": str(repo), "writable": False, "label": "the repository", "source": "persisted"},
                ]
            },
        )

        await remove_copy(chat_id, record.id, discard=False)

        assert [(root["path"], root["label"]) for root in (await read_chat(chat_id)).session_access_roots or []] == [
            (str(repo), "the copy")
        ]

    async def test_a_working_directory_a_project_gave_goes_back_to_the_project(
        self, make_repo: RepoFactory, make_chat: ChatFactory, stored: AsyncSession
    ) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)
        await stored.execute(update(ChatWorktree).where(ChatWorktree.id == record.id).values(previous_workspace_dir=None))
        await stored.commit()

        await remove_copy(chat_id, record.id, discard=False)

        assert (await read_chat(chat_id)).workspace_dir is None

    async def test_a_working_directory_in_a_subfolder_goes_back_to_that_subfolder(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        repo = make_repo("mono", files={"README.md": "x\n", "packages/app/index.ts": "x\n"})
        chat_id = await make_chat(workspace=repo / "packages" / "app")
        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        await remove_copy(chat_id, record.id, discard=False)

        assert (await read_chat(chat_id)).workspace_dir == str(repo / "packages" / "app")


class TestUncommittedFiles:
    async def test_refuse_the_removal_and_change_nothing(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)
        (Path(record.path) / "README.md").write_text("edited\n", encoding="utf-8")
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")

        with pytest.raises(SessionWorktreeError) as refused:
            await remove_copy(chat_id, record.id, discard=False)

        assert refused.value.reason is SessionWorktreeFailure.UNDELIVERED_WORK
        assert refused.value.files == 2
        assert (Path(record.path) / "new.txt").exists()
        assert [item.id for item in await store.list_records(chat_id)] == [record.id]
        assert (await read_chat(chat_id)).workspace_dir == record.path

    async def test_are_lost_only_when_the_user_says_so(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")

        await remove_copy(chat_id, record.id, discard=True)

        assert not os.path.lexists(record.path)
        assert not (repo / "new.txt").exists()
        assert (await read_chat(chat_id)).workspace_dir == str(repo)
        assert _worktrees_of(git, repo) == 1

    async def test_that_git_cannot_read_count_as_work_that_would_be_lost(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        (Path(record.path) / ".git").unlink()  # the copy no longer knows what repository it belongs to

        with pytest.raises(SessionWorktreeError) as refused:
            await remove_copy(chat_id, record.id, discard=False)
        assert refused.value.reason is SessionWorktreeFailure.UNREADABLE
        assert os.path.isdir(record.path)

        await remove_copy(chat_id, record.id, discard=True)

        assert not os.path.lexists(record.path)
        assert (await read_chat(chat_id)).workspace_dir == str(repo)


class TestACopyWhoseDirectoryIsGone:
    async def test_is_removed_without_asking_and_forgotten_by_the_repository(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        shutil.rmtree(record.path)

        await remove_copy(chat_id, record.id, discard=False)

        assert await store.list_records(chat_id) == []
        assert (await read_chat(chat_id)).workspace_dir == str(repo)
        assert _worktrees_of(git, repo) == 1


class TestARecordTheHostDoesNotOwn:
    async def test_a_path_outside_the_hosts_directory_is_never_deleted(
        self, tmp_path: Path, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        precious = tmp_path / "precious"
        precious.mkdir()
        (precious / "keep.txt").write_text("mine", encoding="utf-8")
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo)
        record = copy_record(chat_id, source_root=str(repo), path=str(precious))
        await store.add_record(record)

        with pytest.raises(SessionWorktreeError) as refused:
            await remove_copy(chat_id, record.id, discard=True)

        assert refused.value.reason is SessionWorktreeFailure.NOT_FOUND
        assert (precious / "keep.txt").read_text(encoding="utf-8") == "mine"

    async def test_a_path_that_leads_out_through_a_symlink_is_never_deleted(
        self, tmp_path: Path, make_repo: RepoFactory, make_chat: ChatFactory, home: Path
    ) -> None:
        precious = tmp_path / "precious"
        precious.mkdir()
        (precious / "keep.txt").write_text("mine", encoding="utf-8")
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo)
        link = home / "session-worktrees" / chat_id / "link"
        link.parent.mkdir(parents=True)
        link.symlink_to(precious)
        record = copy_record(chat_id, source_root=str(repo), path=str(link))
        await store.add_record(record)

        with pytest.raises(SessionWorktreeError):
            await remove_copy(chat_id, record.id, discard=True)

        assert (precious / "keep.txt").read_text(encoding="utf-8") == "mine"


class TestARefusedRemoval:
    async def test_a_copy_that_does_not_exist(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))

        with pytest.raises(SessionWorktreeError) as refused:
            await remove_copy(chat_id, "missing", discard=False)

        assert refused.value.reason is SessionWorktreeFailure.NOT_FOUND

    async def test_a_copy_of_another_chat(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        _, _, record = await _isolated(make_repo, make_chat)
        other = await make_chat()

        with pytest.raises(SessionWorktreeError) as refused:
            await remove_copy(other, record.id, discard=True)

        assert refused.value.reason is SessionWorktreeFailure.NOT_FOUND
        assert os.path.isdir(record.path)

    async def test_while_a_turn_runs(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)

        async with hold_chat(chat_id):
            with pytest.raises(SessionWorktreeError) as refused:
                await remove_copy(chat_id, record.id, discard=True)

        assert refused.value.reason is SessionWorktreeFailure.CHAT_BUSY
        assert os.path.isdir(record.path)
        assert (await read_chat(chat_id)).workspace_dir == record.path

    async def test_a_directory_that_cannot_be_deleted_keeps_the_record_and_the_chat(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)

        def refuse(path: str) -> None:
            raise PermissionError("read-only")

        monkeypatch.setattr(remove, "shutil", SimpleNamespace(rmtree=refuse))
        monkeypatch.setattr(remove, "remove_worktree", _no_removal)

        with pytest.raises(SessionWorktreeError) as refused:
            await remove_copy(chat_id, record.id, discard=True)

        assert refused.value.reason is SessionWorktreeFailure.REMOVE_FAILED
        assert [item.id for item in await store.list_records(chat_id)] == [record.id]
        assert (await read_chat(chat_id)).workspace_dir == record.path


async def test_a_detached_head_with_own_commit_is_rescued_when_removing_copy(
    make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
) -> None:
    chat_id, repo, record = await _isolated(make_repo, make_chat)
    git(record.path, "checkout", "-q", "--detach", "HEAD")
    _commit(git, record.path, "detached.txt")
    commit_sha = git(record.path, "rev-parse", "HEAD")

    result = await remove_copy(chat_id, record.id, discard=False)

    assert not os.path.lexists(record.path)
    assert result.kept_branch == f"{record.branch}-detached"
    assert result.kept_commits == 1
    assert git(repo, "rev-parse", result.kept_branch) == commit_sha
    assert git(repo, "show", f"{result.kept_branch}:detached.txt") == "detached.txt"


async def test_a_clean_detached_head_without_own_commits_creates_no_rescue_branch(
    make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
) -> None:
    chat_id, repo, record = await _isolated(make_repo, make_chat)
    git(record.path, "checkout", "-q", "--detach", "HEAD")

    result = await remove_copy(chat_id, record.id, discard=False)

    assert not os.path.lexists(record.path)
    assert (result.kept_branch, result.kept_commits) == (None, 0)
    assert git(repo, "branch", "--list", f"{record.branch}-detached") == ""


async def test_a_detached_head_with_own_commit_is_rescued_when_saving_for_deletion(
    make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
) -> None:
    chat_id, repo, record = await _isolated(make_repo, make_chat)
    git(record.path, "checkout", "-q", "--detach", "HEAD")
    _commit(git, record.path, "detached.txt")
    (Path(record.path) / "unsaved.txt").write_text("unsaved\n", encoding="utf-8")

    await dispose_chat_worktrees([chat_id])

    rescue = f"{record.branch}-detached"
    assert not os.path.lexists(record.path)
    assert git(repo, "branch", "--list", rescue) != ""
    assert git(repo, "show", f"{rescue}:detached.txt") == "detached.txt"
    assert git(repo, "show", f"{rescue}:unsaved.txt") == "unsaved"


async def test_a_copy_mid_rebase_is_not_rescued_and_directory_is_kept(
    make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
) -> None:
    chat_id, repo, record = await _isolated(make_repo, make_chat)
    git(record.path, "checkout", "-q", "--detach", "HEAD")
    git_dir = Path(git(record.path, "rev-parse", "--path-format=absolute", "--git-dir"))
    (git_dir / "rebase-merge").mkdir()

    with pytest.raises(SessionWorktreeError) as refused:
        await remove_copy(chat_id, record.id, discard=True)
    assert refused.value.reason is SessionWorktreeFailure.REMOVE_FAILED
    assert os.path.isdir(record.path)
    assert git(repo, "branch", "--list", f"{record.branch}-detached") == ""

    await dispose_chat_worktrees([chat_id])
    assert os.path.isdir(record.path)
    assert git(repo, "branch", "--list", f"{record.branch}-detached") == ""


async def _no_removal(base_dir: str, path: str, *, context: str) -> bool:
    return False
