"""Fixtures of the Google Workspace OAuth endpoint tests: a loopback-authenticated client, the server's Google client
credentials set, and empty authorization tables."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.integrations.oauth.google_workspace import _pending_auth, _successful_auth, _successful_auth_meta
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="integrations")


@pytest.fixture
def client() -> Iterator[TestClient]:
    with patch(
        "app.core.security.auth.identity.is_loopback_ip",
        return_value=True,
    ):
        yield TestClient(app)


@pytest.fixture(autouse=True)
def _clean_oauth_state() -> Iterator[None]:
    _pending_auth.clear()
    _successful_auth.clear()
    _successful_auth_meta.clear()
    yield
    _pending_auth.clear()
    _successful_auth.clear()
    _successful_auth_meta.clear()


@pytest.fixture
def google_oauth_configured() -> Iterator[None]:
    with (
        patch("app.api.integrations.oauth.google_workspace_flow.settings.google_client_id", "test-client-id"),
        patch(
            "app.api.integrations.oauth.google_workspace_flow.settings.google_client_secret",
            SecretStr("test-client-secret"),
        ),
    ):
        yield
