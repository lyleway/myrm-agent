"""The git, the host directory, the database and the client every test of the session worktree API starts from."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport

from tests.support.session_worktree_api import build_app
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


@pytest_asyncio.fixture
async def client(stored: object) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=ASGITransport(app=build_app()), base_url="http://testserver", timeout=60.0) as http:
        yield http
