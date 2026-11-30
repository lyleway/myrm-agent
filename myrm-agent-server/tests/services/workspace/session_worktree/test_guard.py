"""A copy that lost its ``.git`` file is never mistaken for the repository around it.

[INPUT]
- app.services.workspace.session_worktree (POS: every step that treats a copy as a repository)

[OUTPUT]
- Coverage that, when the host's directory lies inside a repository of the user's (a home directory kept in git), a copy
  whose ``.git`` file is gone is reported unreadable, cannot be committed to, diffed, pushed or forked from, is refused
  by a removal that does not discard it, and is kept by the teardown of a deleted chat: none of them ever commits or reads
  the surrounding repository

[POS]
The user's home directory (dotfiles) or a synchronised folder is often a git repository, and the host's directory sits
below one of them. Git then resolves a copy without its own ``.git`` to that repository; these tests hold the line that
nothing the service does follows it there.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.database.dto import ChatWorktreeDTO
from app.services.workspace.session_worktree import guard, store
from app.services.workspace.session_worktree.deliver import commit_changes, read_push_target
from app.services.workspace.session_worktree.fork import isolate_forked_chat
from app.services.workspace.session_worktree.guard import is_own_repository, require_own_repository
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.remove import dispose_chat_worktrees, remove_copy
from app.services.workspace.session_worktree.state import diff_of, list_states
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure
from tests.support.session_worktree_kit import ChatFactory, GitRunner, RepoFactory

pytestmark = pytest.mark.usefixtures("stored")

_AUTHOR = ("-c", "user.name=Developer", "-c", "user.email=developer@example.com")


@pytest.fixture
def surrounding(home: Path, git: GitRunner) -> Path:
    """The host's directory sits inside a repository of the user's, one with an uncommitted file."""
    git(home, "init", "-q", "-b", "main")
    (home / "dotfile").write_text("tracked\n", encoding="utf-8")
    git(home, "add", "-A")
    git(home, *_AUTHOR, "commit", "-q", "-m", "dotfiles")
    (home / "private.txt").write_text("not committed\n", encoding="utf-8")
    return home


async def _detached(make_repo: RepoFactory, make_chat: ChatFactory) -> tuple[str, Path, ChatWorktreeDTO]:
    """A chat with a copy that has lost its ``.git`` file, and an uncommitted file in it."""
    repo = make_repo("app")
    chat_id = await make_chat(workspace=repo)
    (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
    (Path(record.path) / ".git").unlink()
    (Path(record.path) / "work.txt").write_text("unsaved\n", encoding="utf-8")
    return chat_id, repo, record


def _commits(git: GitRunner, repo: Path) -> str:
    return git(repo, "rev-list", "--all", "--count")


async def test_a_copy_with_its_git_file_is_a_repository_of_its_own(make_repo: RepoFactory, make_chat: ChatFactory) -> None:
    chat_id = await make_chat(workspace=make_repo("app"))
    (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees

    assert await is_own_repository(record.path)
    await require_own_repository(record.path)


@pytest.mark.usefixtures("surrounding")
async def test_a_copy_without_its_git_file_is_not_while_a_repository_surrounds_it(
    make_repo: RepoFactory, make_chat: ChatFactory
) -> None:
    _, _, record = await _detached(make_repo, make_chat)

    assert not await is_own_repository(record.path)
    with pytest.raises(SessionWorktreeError) as refused:
        await require_own_repository(record.path)
    assert refused.value.reason is SessionWorktreeFailure.UNREADABLE


async def test_a_directory_that_is_gone_or_has_no_repository_is_not_one(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()

    assert not await is_own_repository(str(tmp_path / "plain"))
    assert not await is_own_repository(str(tmp_path / "missing"))


@pytest.mark.usefixtures("surrounding")
async def test_it_is_listed_as_unreadable_instead_of_showing_the_surrounding_repository(
    make_repo: RepoFactory, make_chat: ChatFactory
) -> None:
    chat_id, _, record = await _detached(make_repo, make_chat)

    (state,) = await list_states(chat_id)

    assert (state.record.id, state.present, state.readable, state.files) == (record.id, True, False, ())


@pytest.mark.usefixtures("surrounding")
async def test_it_cannot_be_diffed_or_asked_for_a_push_target(make_repo: RepoFactory, make_chat: ChatFactory) -> None:
    chat_id, _, record = await _detached(make_repo, make_chat)

    for step in (diff_of(chat_id, record.id, since_start=False), read_push_target(chat_id, record.id)):
        with pytest.raises(SessionWorktreeError) as refused:
            await step
        assert refused.value.reason is SessionWorktreeFailure.UNREADABLE


async def test_it_is_never_committed_to_the_surrounding_repository(
    surrounding: Path, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
) -> None:
    chat_id, _, record = await _detached(make_repo, make_chat)
    before = _commits(git, surrounding)

    with pytest.raises(SessionWorktreeError) as refused:
        await commit_changes(chat_id, record.id, "Work")

    assert refused.value.reason is SessionWorktreeFailure.UNREADABLE
    assert _commits(git, surrounding) == before
    assert "private.txt" in git(surrounding, "status", "--porcelain")


async def test_a_removal_that_does_not_discard_is_refused(
    make_repo: RepoFactory, make_chat: ChatFactory, surrounding: Path
) -> None:
    chat_id, repo, record = await _detached(make_repo, make_chat)

    with pytest.raises(SessionWorktreeError) as refused:
        await remove_copy(chat_id, record.id, discard=False)

    assert refused.value.reason is SessionWorktreeFailure.UNREADABLE
    assert (Path(record.path) / "work.txt").exists()

    await remove_copy(chat_id, record.id, discard=True)
    assert not Path(record.path).exists()


async def test_the_teardown_of_a_deleted_chat_keeps_it_and_commits_nothing_elsewhere(
    surrounding: Path, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
) -> None:
    chat_id, _, record = await _detached(make_repo, make_chat)
    before = _commits(git, surrounding)

    await dispose_chat_worktrees([chat_id])

    assert (Path(record.path) / "work.txt").read_text(encoding="utf-8") == "unsaved\n"
    assert [item.id for item in await store.list_records(chat_id)] == [record.id]
    assert _commits(git, surrounding) == before


@pytest.mark.usefixtures("surrounding")
async def test_a_fork_is_not_cut_from_it(make_repo: RepoFactory, make_chat: ChatFactory) -> None:
    parent, _, record = await _detached(make_repo, make_chat)
    child = await make_chat(workspace=record.path)  # a fork starts in the folder its parent works in

    with pytest.raises(SessionWorktreeError) as refused:
        await isolate_forked_chat(parent, child, requested=True, with_command=False)

    assert refused.value.reason is SessionWorktreeFailure.FORK_NOT_ISOLATED
    assert await store.list_records(child) == []


class TestWhatGitAnswers:
    """The decision rests on git's own answer, so each way that answer can be wrong is checked with a git that gives it."""

    @pytest.fixture(autouse=True)
    def _empty_answers_resolve_to_this_directory(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)

    @staticmethod
    def _git_answers(monkeypatch: pytest.MonkeyPatch, answer: SimpleNamespace | BaseException) -> None:
        async def run_git(*_args: object, **_kwargs: object) -> SimpleNamespace:
            if isinstance(answer, BaseException):
                raise answer
            return answer

        monkeypatch.setattr(guard, "run_git", run_git)

    async def test_the_directory_itself_as_the_top_of_the_repository_is_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._git_answers(monkeypatch, SimpleNamespace(stdout=f"{tmp_path}\n", returncode=0))

        assert await is_own_repository(str(tmp_path))

    @pytest.mark.parametrize(
        ("stdout", "returncode"),
        [
            pytest.param("", 0, id="no-answer"),
            pytest.param("{path}\n", 128, id="a-failure-that-still-names-it"),
            pytest.param("/somewhere/else\n", 0, id="another-top"),
        ],
    )
    async def test_any_other_answer_is_not(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stdout: str, returncode: int
    ) -> None:
        self._git_answers(monkeypatch, SimpleNamespace(stdout=stdout.format(path=tmp_path), returncode=returncode))

        assert not await is_own_repository(str(tmp_path))

    @pytest.mark.parametrize("failure", [TimeoutError("git ran out of time"), PermissionError("git may not run here")])
    async def test_a_git_that_cannot_answer_is_not(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: OSError
    ) -> None:
        self._git_answers(monkeypatch, failure)

        assert not await is_own_repository(str(tmp_path))
