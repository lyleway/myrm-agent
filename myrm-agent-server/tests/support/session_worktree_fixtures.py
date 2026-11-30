"""Fixtures for the session worktree tests: real git repositories, the host's directory, and a database the service writes to.

[INPUT]
- app.services.workspace.session_worktree (POS: the service under test; its host directory and database reads are redirected here)
- tests.support.chat_db_fixtures::db_session (POS: an in-memory database with every table)

[OUTPUT]
- own_git_configuration: the user's git configuration replaced by an empty one (a conftest makes it autouse)
- git: run a git command in a directory
- make_repo: a repository with files, committed
- bare_remote: an empty bare repository to push to
- make_chat: a stored chat with a working directory and access roots
- home: the host's directory every copy lives under
- setup: the user's setup of a new copy, as the service reads it
- stored: the service reads and writes the same in-memory database the chat service does
- config: the config service, kept in memory

[POS]
Git runs for real: the service's value is in what git does with the directories, so nothing below it is stubbed.
The user's git configuration is replaced by an empty one, so a test never depends on (or changes) the developer's own.
The fixtures are imported by the conftest of each directory that needs them, not registered as a plugin: the autouse
configuration must apply only there.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import Chat
from app.services.workspace.session_worktree import isolate, paths, store
from app.services.workspace.session_worktree.settings import DEFAULT_SETUP, WorktreeSetup
from tests.support.session_worktree_kit import ChatFactory, FakeConfig, GitRunner, RepoFactory

_COMMITTER = ("-c", "user.name=Developer", "-c", "user.email=developer@example.com")
_INHERITED = (
    "GIT_ALLOW_PROTOCOL",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_AUTHOR_NAME",
    "GIT_AUTHOR_EMAIL",
    "GIT_COMMITTER_NAME",
    "GIT_COMMITTER_EMAIL",
)


@pytest.fixture
def own_git_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    if shutil.which("git") is None:
        pytest.skip("these tests run git")
    empty = tmp_path / "empty.gitconfig"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in _INHERITED:
        monkeypatch.delenv(name, raising=False)
    yield


@pytest.fixture
def git() -> GitRunner:
    def run(cwd: Path | str, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    return run


@pytest.fixture
def make_repo(tmp_path: Path, git: GitRunner) -> RepoFactory:
    """A repository below the test's directory. ``files`` are written and committed (``commit=False`` leaves it empty)."""

    def make(name: str, *, files: dict[str, str] | None = None, commit: bool = True) -> Path:
        path = tmp_path / "sources" / name
        path.mkdir(parents=True)
        git(path, "init", "-q", "-b", "main")
        if commit:
            for relative, text in (files or {"README.md": "hello\n"}).items():
                (path / relative).parent.mkdir(parents=True, exist_ok=True)
                (path / relative).write_text(text, encoding="utf-8")
            git(path, "add", "-A")
            git(path, *_COMMITTER, "commit", "-q", "-m", "first")
        return Path(os.path.realpath(path))

    return make


@pytest.fixture
def bare_remote(tmp_path: Path) -> Path:
    """An empty bare repository to push to."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True, capture_output=True)
    return remote


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The directory the host keeps its own files in; the copies live below it."""
    root = tmp_path / "host"
    root.mkdir()
    settings = SimpleNamespace(database=SimpleNamespace(harness_dir=str(root)))
    monkeypatch.setattr(paths, "get_settings", lambda: settings)
    return root


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The user's setup of a new copy; a test changes ``.value``. The files the host copies are the defaults."""
    holder = SimpleNamespace(value=DEFAULT_SETUP)

    async def load() -> WorktreeSetup:
        return holder.value

    monkeypatch.setattr(isolate, "load_setup", load)
    return holder


@pytest_asyncio.fixture
async def stored(db_session: AsyncSession, home: Path, setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> AsyncSession:
    """The service reads and writes the same in-memory database the chat service does."""
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    monkeypatch.setattr(store, "get_session_factory", lambda: factory)
    return db_session


@pytest.fixture
def make_chat(stored: AsyncSession) -> ChatFactory:
    """A stored chat. ``roots`` are ``(path, writable)`` pairs."""

    async def make(
        *,
        workspace: Path | str | None = None,
        roots: Sequence[tuple[Path | str, bool]] = (),
        incognito: bool = False,
    ) -> str:
        chat_id = str(uuid.uuid4())
        now = datetime.now(UTC)
        stored.add(
            Chat(
                id=chat_id,
                title="Chat",
                source="web",
                created_at=now,
                updated_at=now,
                workspace_dir=str(workspace) if workspace is not None else None,
                session_access_roots=[
                    {"path": str(path), "writable": writable, "label": "", "source": "persisted"} for path, writable in roots
                ],
                is_incognito=incognito,
            )
        )
        await stored.commit()
        return chat_id

    return make


@pytest.fixture
def config(monkeypatch: pytest.MonkeyPatch) -> FakeConfig:
    """What the setup setting reads and writes: an in-memory stand-in for the config service."""
    fake = FakeConfig()
    monkeypatch.setattr("app.services.config.service.config_service", fake)
    return fake
