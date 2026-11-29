"""Giving a chat a git worktree of its own for every repository it works in.

[INPUT]
- app.services.workspace.session_worktree.isolate (POS: the service under test)
- real git, a real directory for the host's files and an in-memory database (POS: see conftest)

[OUTPUT]
- Coverage that a chat ends up working in a copy of each repository (working directory, writable roots, subfolders), that
  folders without a repository are left alone, that isolating twice changes nothing, that two requests at once make one
  copy, and that a chat that is busy, incognito or missing is refused

[POS]
The directory a chat works in changes under it, so each path the chat holds must end up either in a copy that exists or
where it was; never in a copy that is half made or gone. What happens when something goes wrong half way is in
``test_isolate_failures.py``.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from app.services.agent.turn_lease import hold_chat
from app.services.chat.effective_workspace import resolve_effective_chat_workspace
from app.services.workspace.session_worktree import store
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.paths import is_session_worktree_path, worktrees_root
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure, SkipReason
from tests.support.session_worktree_kit import (
    ChatFactory,
    GitRunner,
    RepoFactory,
    read_chat,
    root_paths,
    update_chat,
)

pytestmark = pytest.mark.usefixtures("stored")


class TestAChatInARepository:
    async def test_works_in_a_copy_of_it_afterwards(self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner) -> None:
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo)

        result = await isolate_chat(chat_id, with_command=False)

        (record,) = result.worktrees
        assert result.created == (record.id,)
        assert result.skipped == ()
        assert is_session_worktree_path(record.path)
        assert (Path(record.path) / "README.md").read_text(encoding="utf-8") == "hello\n"
        assert record.source_root == str(repo)
        assert record.branch == f"myrm/chat-{chat_id[:8]}"
        assert record.base_branch == "main"
        assert record.base_commit == git(repo, "rev-parse", "HEAD")
        assert record.workspace_subpath == ""
        assert record.previous_workspace_dir == str(repo)
        assert (await read_chat(chat_id)).workspace_dir == record.path
        assert git(record.path, "rev-parse", "--abbrev-ref", "HEAD") == record.branch

    async def test_leaves_the_folder_it_was_cut_from_as_it_was(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo)

        await isolate_chat(chat_id, with_command=False)

        assert git(repo, "status", "--porcelain") == ""
        assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
        assert sorted(os.listdir(repo)) == [".git", "README.md"]

    async def test_is_resolved_to_its_copy_for_the_runs_of_the_chat(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))

        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        assert await resolve_effective_chat_workspace(await read_chat(chat_id), jit_fallback=False) == record.path

    async def test_gets_the_files_git_does_not_track_that_the_user_listed(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        repo = make_repo("app", files={".gitignore": ".env\n.env.local\nnotes.txt\n", "README.md": "x\n"})
        (repo / ".env").write_text("TOKEN=1\n", encoding="utf-8")
        (repo / "notes.txt").write_text("not listed\n", encoding="utf-8")
        chat_id = await make_chat(workspace=repo)

        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        assert (Path(record.path) / ".env").read_text(encoding="utf-8") == "TOKEN=1\n"
        assert not (Path(record.path) / "notes.txt").exists()

    async def test_works_in_the_same_subfolder_of_the_copy(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        repo = make_repo("mono", files={"README.md": "x\n", "packages/app/index.ts": "export {}\n"})
        chat_id = await make_chat(workspace=repo / "packages" / "app")

        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        assert record.workspace_subpath == "packages/app"
        assert (await read_chat(chat_id)).workspace_dir == str(Path(record.path) / "packages" / "app")
        assert record.previous_workspace_dir == str(repo / "packages" / "app")

    async def test_works_at_the_root_of_the_copy_when_the_copy_lacks_the_subfolder(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        repo = make_repo("app")
        (repo / "scratch").mkdir()  # an empty folder is not tracked, so a copy cannot have it
        chat_id = await make_chat(workspace=repo / "scratch")

        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        assert (await read_chat(chat_id)).workspace_dir == record.path

    async def test_counts_the_uncommitted_files_the_copy_does_not_have(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        repo = make_repo("app")
        (repo / "README.md").write_text("edited\n", encoding="utf-8")
        (repo / "new.txt").write_text("new\n", encoding="utf-8")
        chat_id = await make_chat(workspace=repo)

        result = await isolate_chat(chat_id, with_command=False)

        (record,) = result.worktrees
        assert result.uncommitted_in_source == {str(repo): 2}
        assert (Path(record.path) / "README.md").read_text(encoding="utf-8") == "hello\n"
        assert not (Path(record.path) / "new.txt").exists()

    async def test_starts_a_new_branch_when_the_usual_one_exists(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo)
        usual = f"myrm/chat-{chat_id[:8]}"
        git(repo, "branch", usual)
        taken = git(repo, "rev-parse", usual)

        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        assert record.branch == f"{usual}-2"
        assert git(repo, "rev-parse", usual) == taken


class TestFoldersWithoutACopy:
    async def test_a_folder_that_is_not_a_repository_is_skipped_and_kept(
        self, tmp_path: Path, make_chat: ChatFactory, make_repo: RepoFactory
    ) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo, roots=[(plain, True)])

        result = await isolate_chat(chat_id, with_command=False)

        assert [(skip.root, skip.reason) for skip in result.skipped] == [(str(plain), SkipReason.NOT_A_REPOSITORY)]
        chat = await read_chat(chat_id)
        assert root_paths(chat) == [str(plain)]
        assert chat.workspace_dir == result.worktrees[0].path

    async def test_a_repository_without_a_commit_is_skipped(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        repo = make_repo("fresh", commit=False)
        chat_id = await make_chat(workspace=repo)

        result = await isolate_chat(chat_id, with_command=False)

        assert result.worktrees == ()
        assert [(skip.root, skip.reason) for skip in result.skipped] == [(str(repo), SkipReason.NO_COMMITS)]
        assert (await read_chat(chat_id)).workspace_dir == str(repo)

    async def test_a_chat_without_any_folder_has_nothing_to_isolate(self, make_chat: ChatFactory) -> None:
        chat_id = await make_chat()

        result = await isolate_chat(chat_id, with_command=False)

        assert result.worktrees == () and result.skipped == () and result.created == ()

    async def test_a_read_only_folder_is_not_copied(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        repo, reference = make_repo("app"), make_repo("reference")
        chat_id = await make_chat(workspace=repo, roots=[(reference, False)])

        result = await isolate_chat(chat_id, with_command=False)

        assert [record.source_root for record in result.worktrees] == [str(repo)]
        assert root_paths(await read_chat(chat_id)) == [str(reference)]


class TestSeveralRepositories:
    async def test_every_writable_root_gets_a_copy_and_its_path_moves(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        app, lib = make_repo("app"), make_repo("lib")
        chat_id = await make_chat(workspace=app, roots=[(lib, True)])

        result = await isolate_chat(chat_id, with_command=False)

        by_source = {record.source_root: record for record in result.worktrees}
        assert set(by_source) == {str(app), str(lib)}
        chat = await read_chat(chat_id)
        assert chat.workspace_dir == by_source[str(app)].path
        assert root_paths(chat) == [by_source[str(lib)].path]
        assert by_source[str(app)].path != by_source[str(lib)].path
        assert by_source[str(app)].workspace_subpath == ""
        assert by_source[str(lib)].workspace_subpath is None
        assert by_source[str(lib)].previous_workspace_dir is None

    async def test_two_repositories_with_one_name_keep_apart(
        self, tmp_path: Path, git: GitRunner, make_chat: ChatFactory
    ) -> None:
        paths: list[Path] = []
        for parent in ("one", "two"):
            path = tmp_path / parent / "app"
            path.mkdir(parents=True)
            git(path, "init", "-q", "-b", "main")
            (path / "name.txt").write_text(parent, encoding="utf-8")
            git(path, "add", "-A")
            git(path, "-c", "user.name=D", "-c", "user.email=d@example.com", "commit", "-q", "-m", "first")
            paths.append(path)
        chat_id = await make_chat(workspace=paths[0], roots=[(paths[1], True)])

        result = await isolate_chat(chat_id, with_command=False)

        assert sorted((Path(record.path) / "name.txt").read_text(encoding="utf-8") for record in result.worktrees) == [
            "one",
            "two",
        ]

    async def test_a_subfolder_root_of_a_repository_moves_into_the_one_copy(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        repo = make_repo("mono", files={"README.md": "x\n", "docs/a.md": "a\n"})
        chat_id = await make_chat(workspace=repo, roots=[(repo / "docs", True)])

        result = await isolate_chat(chat_id, with_command=False)

        (record,) = result.worktrees
        assert root_paths(await read_chat(chat_id)) == [str(Path(record.path) / "docs")]
        assert record.workspace_subpath == ""
        assert record.previous_workspace_dir == str(repo)

    async def test_a_workspace_subfolder_and_another_root_of_one_repository_share_one_copy(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        repo = make_repo("mono", files={"README.md": "x\n", "web/a.txt": "a\n", "docs/b.md": "b\n"})
        chat_id = await make_chat(workspace=repo / "web", roots=[(repo / "docs", True)])

        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        assert record.workspace_subpath == "web"
        assert record.previous_workspace_dir == str(repo / "web")
        chat = await read_chat(chat_id)
        assert chat.workspace_dir == str(Path(record.path) / "web")
        assert root_paths(chat) == [str(Path(record.path) / "docs")]

    async def test_roots_that_end_up_in_the_same_place_are_listed_once(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        repo = make_repo("mono")
        for name in ("scratch", "drafts"):
            (repo / name).mkdir()  # git tracks no empty folder, so a copy has neither: both roots end at the copy's root
        chat_id = await make_chat(workspace=repo, roots=[(repo / "scratch", True), (repo / "drafts", True)])

        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

        assert root_paths(await read_chat(chat_id)) == [record.path]


class TestRunningTwice:
    async def test_changes_nothing_the_second_time(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))
        first = await isolate_chat(chat_id, with_command=False)
        before = await read_chat(chat_id)

        second = await isolate_chat(chat_id, with_command=False)

        assert second.created == ()
        assert [(record.id, record.path) for record in second.worktrees] == [
            (record.id, record.path) for record in first.worktrees
        ]
        assert second.uncommitted_in_source == {}
        assert await read_chat(chat_id) == before

    async def test_changes_nothing_the_second_time_when_it_works_in_several_repositories(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id = await make_chat(workspace=make_repo("app"), roots=[(make_repo("lib"), True)])
        first = await isolate_chat(chat_id, with_command=False)
        before = await read_chat(chat_id)

        second = await isolate_chat(chat_id, with_command=False)

        assert second.created == ()
        assert {record.id for record in second.worktrees} == {record.id for record in first.worktrees}
        assert len(await store.list_records(chat_id)) == 2
        assert await read_chat(chat_id) == before

    async def test_a_root_added_later_gets_its_copy_and_the_others_keep_theirs(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        app, lib = make_repo("app"), make_repo("lib")
        chat_id = await make_chat(workspace=app)
        (first,) = (await isolate_chat(chat_id, with_command=False)).worktrees
        await update_chat(
            chat_id, session_access_roots=[{"path": str(lib), "writable": True, "label": "", "source": "persisted"}]
        )

        second = await isolate_chat(chat_id, with_command=False)

        assert len(second.created) == 1
        assert {record.source_root for record in second.worktrees} == {str(app), str(lib)}
        assert first.id in {record.id for record in second.worktrees}

    async def test_two_requests_at_once_make_one_copy(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id = await make_chat(workspace=make_repo("app"))

        results = await asyncio.gather(isolate_chat(chat_id, with_command=False), isolate_chat(chat_id, with_command=False))

        assert sorted(len(result.created) for result in results) == [0, 1]
        assert len(await store.list_records(chat_id)) == 1
        assert len(os.listdir(worktrees_root() / chat_id)) == 1


class TestARefusedChat:
    async def test_a_chat_that_does_not_exist(self) -> None:
        with pytest.raises(SessionWorktreeError) as refused:
            await isolate_chat("missing", with_command=False)

        assert refused.value.reason is SessionWorktreeFailure.CHAT_NOT_FOUND

    async def test_an_incognito_chat_keeps_no_trace(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id = await make_chat(workspace=make_repo("app"), incognito=True)

        with pytest.raises(SessionWorktreeError) as refused:
            await isolate_chat(chat_id, with_command=False)

        assert refused.value.reason is SessionWorktreeFailure.INCOGNITO_CHAT
        assert await store.list_records(chat_id) == []

    async def test_a_chat_with_a_turn_running_is_left_alone(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        repo = make_repo("app")
        chat_id = await make_chat(workspace=repo)

        async with hold_chat(chat_id):
            with pytest.raises(SessionWorktreeError) as refused:
                await isolate_chat(chat_id, with_command=False)

        assert refused.value.reason is SessionWorktreeFailure.CHAT_BUSY
        assert await store.list_records(chat_id) == []
        assert (await read_chat(chat_id)).workspace_dir == str(repo)
        assert not (worktrees_root() / chat_id).exists()
