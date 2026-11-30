"""The terminals and the client every test of the terminal API starts from."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from starlette.testclient import TestClient

from app.services.terminal.manager import TerminalManager
from tests.support.terminal_api import terminal_client


@pytest.fixture
def manager() -> TerminalManager:
    return TerminalManager(max_running_per_user=3, detached_ttl_seconds=120.0, exited_retention_seconds=120.0)


@pytest.fixture
def client(manager: TerminalManager, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with terminal_client(manager, monkeypatch) as test_client:
        yield test_client
