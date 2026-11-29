"""The git, the host directory and the database every test of the session worktrees starts from."""

from __future__ import annotations

import pytest

from tests.support.session_worktree_fixtures import (
    bare_remote,
    config,
    git,
    home,
    make_chat,
    make_repo,
    own_git_configuration,
    setup,
    stored,
)

__all__ = ["bare_remote", "config", "git", "home", "make_chat", "make_repo", "own_git_configuration", "setup", "stored"]


@pytest.fixture(autouse=True)
def _git_is_the_tests_own(own_git_configuration: None) -> None:
    """No test reads or changes the developer's own git configuration."""
