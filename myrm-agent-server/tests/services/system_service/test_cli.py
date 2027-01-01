"""CLI access-url helper stays local, validates token generation and supports on-demand issuance."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from app.services.system_service.cli import _access_url

from .conftest import make_context


def test_access_url_returns_local_url_without_pending_token(tmp_path: Path) -> None:
    context = make_context(tmp_path)
    assert _access_url(context) == "http://127.0.0.1:25808/"


def test_access_url_validates_generation_and_picks_login_or_setup(tmp_path: Path) -> None:
    context = make_context(tmp_path)
    webui = context.data_dir / "webui"
    webui.mkdir(parents=True)
    (webui / "pending_setup.json").write_text(
        json.dumps({"token": "abc", "expires_at": time.time() + 600, "generation": None}),
        encoding="utf-8",
    )
    assert _access_url(context) == "http://127.0.0.1:25808/auth/setup?token=abc"

    (webui / "admin.json").write_text('{"username":"a"}', encoding="utf-8")
    assert _access_url(context) == "http://127.0.0.1:25808/"
    key = b"k" * 32
    (webui / "session_key").write_bytes(key)
    generation = hashlib.sha256(key).hexdigest()[:32]
    (webui / "pending_setup.json").write_text(
        json.dumps({"token": "abc", "expires_at": time.time() + 600, "generation": generation}),
        encoding="utf-8",
    )
    assert _access_url(context) == "http://127.0.0.1:25808/auth/login?token=abc"

    (webui / "pending_setup.json").write_text(
        json.dumps({"token": "abc", "expires_at": time.time() + 600, "generation": "stale"}),
        encoding="utf-8",
    )
    assert _access_url(context) == "http://127.0.0.1:25808/"

    (webui / "pending_setup.json").write_text(
        json.dumps({"token": "old", "expires_at": time.time() - 10, "generation": generation}),
        encoding="utf-8",
    )
    assert _access_url(context) == "http://127.0.0.1:25808/"


def test_access_url_can_mint_a_fresh_entry_path_on_demand(tmp_path: Path) -> None:
    context = make_context(tmp_path)
    assert (
        _access_url(context, issue_token=lambda _port: "/auth/login?token=fresh")
        == "http://127.0.0.1:25808/auth/login?token=fresh"
    )
