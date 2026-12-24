"""Isolation for WebUI tests that issue setup tokens: a private state dir, a private token store and a private audit log."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.config.deploy_mode import get_deploy_mode
from app.config.settings import settings
from app.services.webui.temp_token import TempTokenService


@pytest.fixture
def tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TempTokenService]:
    """A local, non-remote WebUI with an empty state dir whose auth service uses its own token store.

    The shared ``temp_token_service`` enforces an hourly issue limit across test modules, so tests that
    issue tokens swap in a private store.
    """
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("WEBUI_MODE", "false")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "false")
    monkeypatch.delenv("WEBUI_SETUP_TOKEN", raising=False)
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    # Tests of this suite switch remote mode on, which turns the auth audit on; its default file lives in the working directory.
    monkeypatch.setattr("app.middleware.auth_audit.AUDIT_LOG_FILE", tmp_path / "logs" / "auth_audit.jsonl")
    isolated = TempTokenService()
    monkeypatch.setattr("app.services.webui.auth_service.temp_token_service", isolated)
    get_deploy_mode.cache_clear()
    yield isolated
    get_deploy_mode.cache_clear()
