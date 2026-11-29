"""Delivering the work of a chat's copy: commit it, push its branch, open a pull request.

[INPUT]
- app.services.workspace.session_worktree.deliver (POS: the delivery steps under test)
- a bare repository on disk standing in for the remote (POS: see conftest)

[OUTPUT]
- Coverage that a commit holds everything the copy changed under the right author, that a push goes to the remote the person
  was shown and to no other, that a pull request needs a base branch, and that every step refuses a copy that is gone

[POS]
Each step is a person's decision; the service's job is to do exactly what they were shown and to say why when it cannot.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from myrm_agent_harness.api.git_workspace import DeliveryError, DeliveryFailure

from app.database.dto import ChatWorktreeDTO
from app.services.workspace.git_identity import AGENT_IDENTITY
from app.services.workspace.session_worktree import deliver
from app.services.workspace.session_worktree.deliver import (
    commit_changes,
    open_pull_request,
    push_changes,
    read_push_target,
)
from app.services.workspace.session_worktree.isolate import isolate_chat
from app.services.workspace.session_worktree.lock import chat_lock
from app.services.workspace.session_worktree.types import SessionWorktreeError, SessionWorktreeFailure
from tests.support.session_worktree_kit import ChatFactory, GitRunner, RepoFactory

pytestmark = pytest.mark.usefixtures("stored")


async def _isolated(make_repo: RepoFactory, make_chat: ChatFactory) -> tuple[str, Path, ChatWorktreeDTO]:
    repo = make_repo("app")
    chat_id = await make_chat(workspace=repo)
    (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
    return chat_id, repo, record


class TestCommitting:
    async def test_commits_everything_the_copy_changed_on_its_own_branch(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        (Path(record.path) / "README.md").write_text("edited\n", encoding="utf-8")
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")

        committed = await commit_changes(chat_id, record.id, "Add new.txt")

        assert committed.files == 2
        assert committed.sha == git(record.path, "rev-parse", "HEAD")
        assert git(repo, "log", "-1", "--format=%s", record.branch) == "Add new.txt"
        assert git(record.path, "status", "--porcelain") == ""
        assert git(repo, "rev-parse", "HEAD") == record.base_commit

    async def test_is_authored_by_the_agent_when_the_repository_has_no_author(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")

        await commit_changes(chat_id, record.id, "Add new.txt")

        assert git(record.path, "log", "-1", "--format=%an <%ae>") == f"{AGENT_IDENTITY.name} <{AGENT_IDENTITY.email}>"

    async def test_keeps_the_author_the_repository_has(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        repo = make_repo("app")
        git(repo, "config", "user.name", "Real Person")
        git(repo, "config", "user.email", "real@example.com")
        chat_id = await make_chat(workspace=repo)
        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")

        await commit_changes(chat_id, record.id, "Add new.txt")

        assert git(record.path, "log", "-1", "--format=%an <%ae>") == "Real Person <real@example.com>"

    async def test_refuses_a_copy_with_nothing_to_commit(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)

        with pytest.raises(DeliveryError) as refused:
            await commit_changes(chat_id, record.id, "Nothing")

        assert refused.value.reason is DeliveryFailure.NOTHING_TO_COMMIT

    async def test_refuses_an_empty_message(self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")

        with pytest.raises(DeliveryError) as refused:
            await commit_changes(chat_id, record.id, "   ")

        assert refused.value.reason is DeliveryFailure.EMPTY_MESSAGE
        assert git(record.path, "rev-parse", "HEAD") == record.base_commit


class TestPushing:
    async def test_without_a_remote_there_is_nothing_to_show(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner
    ) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)

        with pytest.raises(DeliveryError) as refused:
            await read_push_target(chat_id, record.id)

        assert refused.value.reason is DeliveryFailure.NO_REMOTE

    async def test_goes_to_the_remote_the_person_was_shown(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, bare_remote: Path
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        git(repo, "remote", "add", "origin", str(bare_remote))
        (Path(record.path) / "new.txt").write_text("new\n", encoding="utf-8")
        committed = await commit_changes(chat_id, record.id, "Add new.txt")

        shown = await read_push_target(chat_id, record.id)
        pushed = await push_changes(chat_id, record.id, expected_url=shown.url)

        assert (shown.remote, pushed.url) == ("origin", shown.url)
        assert git(bare_remote, "rev-parse", f"refs/heads/{record.branch}") == committed.sha

    async def test_is_refused_when_the_remote_points_elsewhere_by_then(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, bare_remote: Path, tmp_path: Path
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        git(repo, "remote", "add", "origin", str(bare_remote))
        shown = await read_push_target(chat_id, record.id)
        other = tmp_path / "other.git"
        git(tmp_path, "init", "-q", "--bare", "-b", "main", str(other))
        git(repo, "remote", "set-url", "origin", str(other))

        with pytest.raises(DeliveryError) as refused:
            await push_changes(chat_id, record.id, expected_url=shown.url)

        assert refused.value.reason is DeliveryFailure.REMOTE_CHANGED
        assert git(other, "branch", "--list") == ""
        assert git(bare_remote, "branch", "--list") == ""


class TestOpeningAPullRequest:
    async def test_needs_a_base_branch(self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner) -> None:
        repo = make_repo("app")
        git(repo, "checkout", "-q", "--detach")  # a detached HEAD has no branch to measure from
        chat_id = await make_chat(workspace=repo)
        (record,) = (await isolate_chat(chat_id, with_command=False)).worktrees
        assert record.base_branch is None

        with pytest.raises(DeliveryError) as refused:
            await open_pull_request(chat_id, record.id, base=None, title="Change", body="")

        assert refused.value.reason is DeliveryFailure.INVALID_BRANCH

    async def test_says_why_none_was_opened_when_the_remote_is_not_a_host_it_knows(
        self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, bare_remote: Path
    ) -> None:
        chat_id, repo, record = await _isolated(make_repo, make_chat)
        git(repo, "remote", "add", "origin", str(bare_remote))

        result = await open_pull_request(chat_id, record.id, base=None, title="Change", body="")

        assert result.url is None
        assert result.reason is not None

    @pytest.mark.parametrize(("chosen", "measured_from"), [("release", "release"), (None, "main")])
    async def test_is_measured_from_the_base_the_person_chose_else_the_branch_the_copy_was_cut_from(
        self,
        make_repo: RepoFactory,
        make_chat: ChatFactory,
        monkeypatch: pytest.MonkeyPatch,
        chosen: str | None,
        measured_from: str,
    ) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)
        asked: dict[str, object] = {}

        async def create(path: str, **fields: object) -> SimpleNamespace:
            asked.update(path=path, **fields)
            return SimpleNamespace(url=None, compare_url=None, reason=None)

        monkeypatch.setattr(deliver, "create_pull_request", create)

        await open_pull_request(chat_id, record.id, base=chosen, title="Change", body="Details")

        assert asked == {"path": record.path, "base": measured_from, "title": "Change", "body": "Details"}


class TestOneStepAtATime:
    """A removal must not take the directory away while a push runs, so the steps of one chat wait for each other."""

    @pytest.mark.parametrize("step", ["commit", "push", "pull-request"])
    async def test_a_step_waits_while_another_change_of_the_chat_is_running(
        self, make_repo: RepoFactory, make_chat: ChatFactory, monkeypatch: pytest.MonkeyPatch, step: str
    ) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)
        started = asyncio.Event()

        async def commit_all(*_args: object, **_kwargs: object) -> None:
            started.set()

        async def push_branch(*_args: object, **_kwargs: object) -> None:
            started.set()

        async def create_pull_request(*_args: object, **_kwargs: object) -> None:
            started.set()

        monkeypatch.setattr(deliver, "commit_all", commit_all)
        monkeypatch.setattr(deliver, "push_branch", push_branch)
        monkeypatch.setattr(deliver, "create_pull_request", create_pull_request)
        steps: dict[str, Callable[[], Awaitable[object]]] = {
            "commit": lambda: commit_changes(chat_id, record.id, "Message"),
            "push": lambda: push_changes(chat_id, record.id, expected_url="x"),
            "pull-request": lambda: open_pull_request(chat_id, record.id, base="main", title="Title", body=""),
        }

        async with chat_lock(chat_id):
            running = asyncio.ensure_future(steps[step]())
            await asyncio.sleep(0.2)
            assert not started.is_set()
        with contextlib.suppress(DeliveryError):  # a commit that finds nothing to commit: the order is what is under test
            await running

        assert started.is_set()


class TestACopyThatIsGone:
    @pytest.mark.parametrize("step", ["commit", "target", "push", "pull-request"])
    async def test_every_step_refuses_it(self, make_repo: RepoFactory, make_chat: ChatFactory, git: GitRunner, step: str) -> None:
        chat_id, _, record = await _isolated(make_repo, make_chat)
        shutil.rmtree(record.path)
        steps = {
            "commit": lambda: commit_changes(chat_id, record.id, "Message"),
            "target": lambda: read_push_target(chat_id, record.id),
            "push": lambda: push_changes(chat_id, record.id, expected_url="x"),
            "pull-request": lambda: open_pull_request(chat_id, record.id, base="main", title="Title", body=""),
        }

        with pytest.raises(SessionWorktreeError) as refused:
            await steps[step]()

        assert refused.value.reason is SessionWorktreeFailure.DIRECTORY_MISSING

    async def test_a_copy_that_does_not_exist_is_not_found(self, make_chat: ChatFactory) -> None:
        with pytest.raises(SessionWorktreeError) as refused:
            await commit_changes(await make_chat(), "missing", "Message")

        assert refused.value.reason is SessionWorktreeFailure.NOT_FOUND
