"""Fixtures of the MCP OAuth endpoint tests: a loopback-authenticated client and empty pending and completed tables."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="integrations")


@pytest.fixture
def client() -> Iterator[TestClient]:
    """TestClient with auth bypassed."""
    with patch(
        "app.core.security.auth.identity.is_loopback_ip",
        return_value=True,
    ):
        yield TestClient(app)


@pytest.fixture(autouse=True)
def _clean_pending_auth() -> Iterator[None]:
    """Reset the module-level pending and completed authorization tables between tests."""
    from app.api.integrations.oauth.mcp import _pending_auth, _successful_auth

    _pending_auth.clear()
    _successful_auth.clear()
    yield
    _pending_auth.clear()
    _successful_auth.clear()
