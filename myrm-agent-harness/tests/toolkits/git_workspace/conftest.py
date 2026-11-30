"""Fixtures for the git workspace tests: a real git, an isolated configuration, and repositories to work in.

[INPUT]
- pytest: tmp_path / monkeypatch
- tests.support.git_probe (POS: real-binary helpers)

[OUTPUT]
- _isolated_git_environment: autouse; no user or system git config, no inherited transport allow-list or author
- global_config: the empty global config file a test may fill in
- markers: directory the marker-writing programs touch
- repo: a repository on ``main`` with one commit and an author
- bare_remote: an empty bare repository to push to

[POS]
Keeps the developer's real git configuration out of every run, so a result never depends on the machine that ran it.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.support.git_probe import git, repository

_INHERITED = ("GIT_ALLOW_PROTOCOL", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")


@pytest.fixture(autouse=True)
def _isolated_git_environment(global_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if shutil.which("git") is None:
        pytest.skip("needs git")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    for name in _INHERITED:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def global_config(tmp_path: Path) -> Path:
    path = tmp_path / "global.gitconfig"
    path.write_text("")
    return path


@pytest.fixture
def markers(tmp_path: Path) -> Path:
    directory = tmp_path / "markers"
    directory.mkdir()
    return directory


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    workspace = repository(tmp_path / "ws")
    git(workspace, "branch", "-M", "main")
    return workspace


@pytest.fixture
def bare_remote(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True, capture_output=True)
    return remote
