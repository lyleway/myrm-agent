"""CLI access-url helper stays local and only exposes a pending token on explicit request."""

from __future__ import annotations

import json
import time
from pathlib import Path

from app.services.system_service.cli import _access_url

from .conftest import make_context


def test_access_url_returns_local_url_without_pending_token(tmp_path: Path) -> None:
    context = make_context(tmp_path)
    assert _access_url(context) == "http://127.0.0.1:25808/"


def test_access_url_adds_valid_pending_token_and_picks_login_or_setup(tmp_path: Path, ) -> None:
    context = make_context(tmp_path)
    webui = context.data_dir / "webui"
    webui.mkdir(parents=True)
    (webui / "pending_setup.json").write_text(
        json.dumps({"token": "abc", "expires_at": time.time() + 600}),
        encoding="utf-8",
    )
    assert _access_url(context) == "http://127.0.0.1:25808/auth/setup?token=abc"
    (webui / "admin.json").write_text('{"username":"a"}', encoding="utf-8")
    assert _access_url(context) == "http://127.0.0.1:25808/auth/login?token=abc"
    (webui / "pending_setup.json").write_text(
        json.dumps({"token": "old", "expires_at": time.time() - 10}),
        encoding="utf-8",
    )
    assert _access_url(context) == "http://127.0.0.1:25808/"
