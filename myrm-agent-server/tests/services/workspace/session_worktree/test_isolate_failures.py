"""What the copies of a chat look like when something goes wrong while they are made, and how a new copy is prepared.

[INPUT]
- app.services.workspace.session_worktree.isolate (POS: the service under test)
- real git, a real directory for the host's files and an in-memory database (POS: see conftest)

[OUTPUT]
- Coverage that a copy that fails leaves nothing behind and is tried again, that a run that was interrupted is finished by
  the next, that a folder or a parent copy git cannot be run in is skipped with the reason, that a copy git cannot read on
  its own is never cut from, that the folder somebody picks while the copies are cut is not overwritten, and that the
  setup of a new copy runs only where it is allowed

[POS]
A failure at any step must leave every path of the chat in a copy that exists or where it was, and no stray branch,
record or directory behind.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from myrm_agent_harness.api.git_workspace import (
    RepositoryStatus,
    SetupResult,
    SetupSpec,
    WorktreeCreateError,
    WorktreeErrorReason,
    add_worktree,
)

from app.database.dto import ChatWorktreeDTO
from app.services.workspace.session_worktree import isolate, store
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.paths import worktrees_root
from app.services.workspace.session_worktree.settings import WorktreeSetup
from app.services.workspace.session_worktree.types import SkippedRoot, SkipReason
from tests.support.session_worktree_kit import (
    ChatFactory,
    GitRunner,
    RepoFactory,
    read_chat,
    root_paths,
    update_chat,
)

pytestmark = pytest.mark.usefixtures("stored")


class TestACopyThatFails:
    async def test_leaves_nothing_behind_and_the_other_repositories_still_get_theirs(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app, lib = make_repo("app"), make_repo("lib")
        chat_id = await make_chat(workspace=app, roots=[(lib, True)])

        async def failing_for_lib(base_dir: str, *args: str, **kwargs: object) -> str | WorktreeCreateError:
            made = await add_worktree(base_dir, *args, **kwargs)  # type: ignore[arg-type]
            if base_dir == str(lib):  # git made the copy, then the checkout failed: what it left must go
                return WorktreeCreateError(reason=WorktreeErrorReason.ERROR, message="disk full")
            return made

        monkeypatch.setattr(isolate, "add_worktree", failing_for_lib)

        result = await isolate_chat(chat_id, with_command=False)

        assert [record.source_root for record in result.worktrees] == [str(app)]
        assert [(skip.root, skip.reason, skip.message) for skip in result.skipped] == [
            (str(lib), SkipReason.CREATE_FAILED, "disk full")
        ]
        assert [record.source_root for record in await store.list_records(chat_id)] == [str(app)]
        assert len(os.listdir(worktrees_root() / chat_id)) == 1
        assert git(lib, "branch", "--list", "myrm/*") == ""
        assert git(lib, "worktree", "list", "--porcelain").count("worktree ") == 1
        chat = await read_chat(chat_id)
        assert chat.workspace_dir == result.worktrees[0].path
        assert root_paths(chat) == [str(lib)]
        assert result.uncommitted_in_source == {str(app): 0}

    async def test_is_tried_again_by_the_next_request(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo)

        async def failing(*args: object, **kwargs: object) -> WorktreeCreateError:
            return WorktreeCreateError(reason=WorktreeErrorReason.ERROR, message="disk full")

        with monkeypatch.context() as broken:
            broken.setattr(isolate, "add_worktree", failing)
            assert (await isolate_chat(chat_id, with_command=False)).worktrees == ()

        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
        assert (await read_chat(chat_id)).workspace_dir == record.path


class TestACopyAForkWouldStartFromThatGitCannotReadOnItsOwn:
    async def test_no_copy_is_cut_from_what_git_finds_in_a_folder_around_it(
        self,
        make_repo: RepoFactory,
        make_chat: ChatFactory,
        git: GitRunner,
        home: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        parent = await make_chat(workspace=make_repo("app"))
        (record,) = (await isolate_chat(parent, with_command=False)).worktrees
        os.remove(Path(record.path) / ".git")  # the copy no longer says which repository it belongs to...
        git(home, "init", "-q", "-b", "main")  # ...and git reads the repository the host's directory sits in instead
        (home / "notes.txt").write_text("not the app\n", encoding="utf-8")
        git(home, "add", "-A")
        git(home, "-c", "user.name=D", "-c", "user.email=d@example.com", "commit", "-q", "-m", "first")
        child = await make_chat(workspace=record.path)
        cut_in: list[str] = []

        async def spy(base_dir: str, *args: str, **kwargs: object) -> str | WorktreeCreateError:
            cut_in.append(base_dir)
            return await add_worktree(base_dir, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(isolate, "add_worktree", spy)

        result = await isolate_chat(child, with_command=False, inherit=(record,))

        assert cut_in == []
        assert result.worktrees == ()
        assert [(skip.root, skip.reason) for skip in result.skipped] == [(record.source_root, SkipReason.CREATE_FAILED)]


class TestAnInterruptedRun:
    async def test_a_copy_that_exists_but_was_never_pointed_at_is_pointed_at_now(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo)
        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
        await update_chat(chat_id, workspace_dir=str(repo))  # the run died before it rewrote the chat

        result = await isolate_chat(chat_id, with_command=False)

        assert result.created == ()
        assert (await read_chat(chat_id)).workspace_dir == record.path
        assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 2

    async def test_a_copy_whose_directory_is_gone_is_not_pointed_at(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo)
        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
        await update_chat(chat_id, workspace_dir=str(repo))
        shutil.rmtree(record.path)

        result = await isolate_chat(chat_id, with_command=False)

        assert result.created == ()
        assert (await read_chat(chat_id)).workspace_dir == str(repo)


class TestTheSetupOfANewCopy:
    async def test_the_command_runs_in_the_copy_when_it_is_allowed(
        self, make_repo: RepoFactory, make_chat: ChatFactory, setup: SimpleNamespace
    ) -> None:
        setup.value = WorktreeSetup(copy=(), link=(), command="echo ready > prepared.txt")
        chat_id = await make_chat(workspace=make_repo("app"))

        result = await isolate_chat(chat_id, with_command=True)

        (record,) = result.worktrees
        assert result.setup[record.id].command_ok is True
        assert (Path(record.path) / "prepared.txt").read_text(encoding="utf-8").strip() == "ready"

    async def test_the_command_does_not_run_when_it_is_not_allowed(
        self, make_repo: RepoFactory, make_chat: ChatFactory, setup: SimpleNamespace
    ) -> None:
        setup.value = WorktreeSetup(copy=(), link=(), command="echo ready > prepared.txt")
        chat_id = await make_chat(workspace=make_repo("app"))

        result = await isolate_chat(chat_id, with_command=False)

        (record,) = result.worktrees
        assert result.setup[record.id].command_ok is None
        assert not (Path(record.path) / "prepared.txt").exists()

    async def test_a_command_that_fails_is_reported_and_the_copy_is_kept(
        self, make_repo: RepoFactory, make_chat: ChatFactory, setup: SimpleNamespace
    ) -> None:
        setup.value = WorktreeSetup(copy=(), link=(), command="exit 3")
        chat_id = await make_chat(workspace=make_repo("app"))

        result = await isolate_chat(chat_id, with_command=True)

        (record,) = result.worktrees
        assert result.setup[record.id].command_ok is False
        assert (await read_chat(chat_id)).workspace_dir == record.path

    async def test_a_setup_that_raises_is_reported_and_the_copy_is_kept(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def broken(*args: object, **kwargs: object) -> object:
            raise RuntimeError("setup exploded")

        monkeypatch.setattr(isolate, "initialize_worktree", broken)
        chat_id = await make_chat(workspace=make_repo("app"))

        result = await isolate_chat(chat_id, with_command=True)

        (record,) = result.worktrees
        assert result.setup[record.id].command_ok is None
        assert (await read_chat(chat_id)).workspace_dir == record.path


class TestGitThatCannotBeRunInAFolder:
    async def test_that_folder_is_skipped_with_the_reason_and_the_others_still_get_copies(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app, lib = make_repo("app"), make_repo("lib")
        chat_id = await make_chat(workspace=app, roots=[(lib, True)])
        status_of = isolate.repository_status

        async def cannot_run_in_lib(path: str) -> RepositoryStatus | None:
            if path == str(lib):
                raise OSError("git could not be run")
            return await status_of(path)

        monkeypatch.setattr(isolate, "repository_status", cannot_run_in_lib)

        result = await isolate_chat(chat_id, with_command=False)

        assert [record.source_root for record in result.worktrees] == [str(app)]
        assert [(skip.root, skip.reason, skip.message) for skip in result.skipped] == [
            (str(lib), SkipReason.CREATE_FAILED, "git could not be run")
        ]
        assert root_paths(await read_chat(chat_id)) == [str(lib)]

    async def test_a_parent_copy_it_cannot_be_run_in_is_not_forked_from(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        parent = await make_chat(workspace=make_repo("app"))
        (record,) = (await isolate_chat(parent, with_command=False)).worktrees
        child = await make_chat(workspace=record.path)
        status_of = isolate.repository_status

        async def cannot_run_in_the_copy(path: str) -> RepositoryStatus | None:
            if path == record.path:
                raise OSError("git could not be run")
            return await status_of(path)

        monkeypatch.setattr(isolate, "repository_status", cannot_run_in_the_copy)

        result = await isolate_chat(child, with_command=False, inherit=(record,))

        assert result.worktrees == ()
        assert [(skip.root, skip.reason) for skip in result.skipped] == [(record.source_root, SkipReason.CREATE_FAILED)]


class TestAChatChangedWhileItsCopiesAreCut:
    async def test_keeps_the_working_directory_somebody_chose_meanwhile(
        self, make_repo: RepoFactory, make_chat: ChatFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chosen = tmp_path / "chosen"
        chosen.mkdir()
        chat_id = await make_chat(workspace=make_repo("app"))
        cut = isolate._cut

        async def cut_after_the_folder_changed(
            chat: str, seed: isolate._Seed, spec: SetupSpec
        ) -> tuple[ChatWorktreeDTO, SetupResult] | SkippedRoot:
            await update_chat(chat_id, workspace_dir=str(chosen))
            return await cut(chat, seed, spec)

        monkeypatch.setattr(isolate, "_cut", cut_after_the_folder_changed)

        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        assert (await read_chat(chat_id)).workspace_dir == str(chosen)
        assert [item.id for item in await store.list_records(chat_id)] == [record.id]
