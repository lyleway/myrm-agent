"""Reading where each copy of a chat stands and what it changed.

[INPUT]
- app.services.workspace.session_worktree.state (POS: the reads under test)

[OUTPUT]
- Coverage that every copy is reported with its commits and uncommitted files, that a copy whose directory was deleted
  or that git cannot read is reported as such instead of failing the list, and that a diff is either everything since the
  copy began or only what is not committed yet

[POS]
The panel shows what the agent changed before the user decides to commit, push or remove; a copy it cannot read must still
be listed so it can be removed.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pytest
from myrm_agent_harness.api.git_workspace import ChangeKind

from app.services.workspace.session_worktree import state, store
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.state import diff_of, list_states
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure, WorktreeState
from tests.support.session_worktree_kit import ChatFactory, GitRunner, RepoFactory, copy_record

pytestmark = pytest.mark.usefixtures("stored")

_AUTHOR = ("-c", "user.name=Developer", "-c", "user.email=developer@example.com")


async def _isolated(make_repo: RepoFactory, make_chat: ChatFactory) -> tuple[str, str]:
    chat_id = await make_chat(workspace=make_repo("app", files={"README.md": "one\n", "src/a.txt": "a\n"}))
    (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
    return chat_id, record.path


def _commit(git: GitRunner, copy: str, name: str, text: str) -> None:
    (Path(copy) / name).write_text(text, encoding="utf-8")
    git(copy, "add", "-A")
    git(copy, *_AUTHOR, "commit", "-q", "-m", f"change {name}")


class TestListingTheCopies:
    async def test_a_chat_without_copies_has_none_to_list(self, make_chat: ChatFactory) -> None:
        assert await list_states(await make_chat()) == []

    async def test_a_fresh_copy_is_readable_and_has_changed_nothing(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id, path = await _isolated(make_repo, make_chat)

        (state,) = await list_states(chat_id)

        assert state.record.path == path
        assert (state.present, state.readable) == (True, True)
        assert state.head == state.record.base_commit
        assert (state.commits, state.files, state.files_truncated) == (0, (), False)
        assert (state.upstream, state.ahead, state.behind) == (None, 0, 0)

    async def test_counts_the_commits_made_since_the_copy_began(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, path = await _isolated(make_repo, make_chat)
        _commit(git, path, "one.txt", "1")
        _commit(git, path, "two.txt", "2")

        (state,) = await list_states(chat_id)

        assert state.commits == 2
        assert state.head == git(path, "rev-parse", "HEAD")

    async def test_lists_the_files_with_changes_that_are_not_committed(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id, path = await _isolated(make_repo, make_chat)
        (Path(path) / "README.md").write_text("two\n", encoding="utf-8")
        (Path(path) / "fresh.txt").write_text("new\n", encoding="utf-8")
        (Path(path) / "src" / "a.txt").unlink()

        (state,) = await list_states(chat_id)

        assert {(file.path, file.kind) for file in state.files} == {
            ("README.md", ChangeKind.MODIFIED),
            ("fresh.txt", ChangeKind.UNTRACKED),
            ("src/a.txt", ChangeKind.DELETED),
        }

    async def test_reports_a_directory_deleted_by_hand_without_failing(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id, path = await _isolated(make_repo, make_chat)
        shutil.rmtree(path)

        (state,) = await list_states(chat_id)

        assert (state.present, state.readable, state.files, state.commits) == (False, False, (), None)

    async def test_reports_a_copy_git_cannot_read_without_failing(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id, path = await _isolated(make_repo, make_chat)
        (Path(path) / ".git").unlink()

        (state,) = await list_states(chat_id)

        assert (state.present, state.readable, state.head) == (True, False, None)

    async def test_reads_every_copy_even_when_there_are_more_than_are_read_at_once(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        repos = [make_repo(f"repo{number}") for number in range(7)]
        chat_id = await make_chat(workspace=repos[0], roots=[(repo, True) for repo in repos[1:]])
        await isolate_chat(chat_id, with_command=False)

        states = await list_states(chat_id)

        assert sorted(state.record.source_root for state in states) == sorted(str(repo) for repo in repos)
        assert all(state.readable for state in states)


class TestReadingWhatACopyChanged:
    async def test_since_the_start_includes_what_was_committed(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, path = await _isolated(make_repo, make_chat)
        record = (await list_states(chat_id))[0].record
        _commit(git, path, "committed.txt", "kept\n")
        (Path(path) / "README.md").write_text("two\n", encoding="utf-8")

        files, more = await diff_of(chat_id, record.id, since_start=True)

        by_path = {file.path: file for file in files}
        assert set(by_path) == {"committed.txt", "README.md"}
        assert by_path["committed.txt"].current == "kept\n"
        assert (by_path["README.md"].original, by_path["README.md"].current) == ("one\n", "two\n")
        assert more is False

    async def test_uncommitted_leaves_out_what_was_committed(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, path = await _isolated(make_repo, make_chat)
        record = (await list_states(chat_id))[0].record
        _commit(git, path, "committed.txt", "kept\n")
        (Path(path) / "README.md").write_text("two\n", encoding="utf-8")

        files, _ = await diff_of(chat_id, record.id, since_start=False)

        assert [file.path for file in files] == ["README.md"]

    async def test_a_copy_that_changed_nothing_has_no_diff(self, make_repo: RepoFactory, make_chat: ChatFactory) -> None:
        chat_id, _ = await _isolated(make_repo, make_chat)
        record = (await list_states(chat_id))[0].record

        assert await diff_of(chat_id, record.id, since_start=True) == ((), False)

    async def test_a_copy_whose_directory_is_gone_has_no_diff_to_read(
        self, make_repo: RepoFactory, make_chat: ChatFactory
    ) -> None:
        chat_id, path = await _isolated(make_repo, make_chat)
        record = (await list_states(chat_id))[0].record
        shutil.rmtree(path)

        with pytest.raises(SessionWorktreeError) as refused:
            await diff_of(chat_id, record.id, since_start=True)

        assert refused.value.reason is SessionWorktreeFailure.DIRECTORY_MISSING

    async def test_a_copy_that_does_not_exist_has_no_diff_to_read(self, make_chat: ChatFactory) -> None:
        with pytest.raises(SessionWorktreeError) as refused:
            await diff_of(await make_chat(), "missing", since_start=True)

        assert refused.value.reason is SessionWorktreeFailure.NOT_FOUND


class TestWhenGitCannotFinish:
    """A git that is out of time or may not run is reported on the copy, never raised out of the list."""

    @pytest.mark.parametrize("step", ["repository_status", "commits_ahead"])
    async def test_a_copy_it_fails_on_is_listed_as_unreadable(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch, step: str
    ) -> None:
        chat_id, _ = await _isolated(make_repo, make_chat)

        async def times_out(*_args: object, **_kwargs: object) -> None:
            raise TimeoutError("git ran out of time")

        monkeypatch.setattr(state, step, times_out)

        (listed,) = await list_states(chat_id)

        assert (listed.present, listed.readable, listed.head) == (True, False, None)

    async def test_a_diff_it_cannot_finish_is_refused_as_unreadable(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat_id, _ = await _isolated(make_repo, make_chat)
        record = (await list_states(chat_id))[0].record

        async def times_out(*_args: object, **_kwargs: object) -> None:
            raise TimeoutError("git ran out of time")

        monkeypatch.setattr(state, "change_diffs", times_out)

        with pytest.raises(SessionWorktreeError) as refused:
            await diff_of(chat_id, record.id, since_start=False)

        assert refused.value.reason is SessionWorktreeFailure.UNREADABLE


async def test_only_a_few_copies_are_read_at_once(make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every read starts several git processes, so a chat with many copies must not start them all together."""
    chat_id = await make_chat()
    for number in range(9):
        await store.add_record(copy_record(chat_id, source_root=f"/work/app-{number}", path=f"/host/copy-{number}"))
    running = peak = 0

    async def read(record: object) -> WorktreeState:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.02)
        running -= 1
        return WorktreeState(record, present=True, readable=True)  # type: ignore[arg-type]

    monkeypatch.setattr(state, "_read", read)

    assert len(await list_states(chat_id)) == 9
    assert 1 < peak <= 4
