"""Setup tokens must not outlive the credential state they were issued under."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.remote_access.pairing import rotate_pairing_key
from app.services.webui.admin_store import save_admin
from app.services.webui.passwords import hash_password
from app.services.webui.pending_setup_store import (
    SetupToken,
    load_pending_setup_token,
    save_pending_setup_token,
)
from app.services.webui.session import rotate_session_signing_key
from app.services.webui.temp_token import TempTokenService
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(webui=True)

pytestmark = pytest.mark.usefixtures("tokens")

PASSWORD = "Str0ng!Pass"
NEW_PASSWORD = "NewStr0ng!Pass"
FAR_FUTURE = 4_102_444_800.0


def _configure_admin() -> None:
    save_admin("admin", hash_password(PASSWORD))


async def _setup_admin(client: AsyncClient, tokens: TempTokenService) -> str:
    first = tokens.generate_token()
    response = await client.post(
        "/webui/auth/setup",
        json={"temp_token": first, "username": "admin", "password": PASSWORD},
    )
    assert response.status_code == 200
    cookie = response.cookies.get("myrm_webui_session")
    assert cookie
    return cookie


async def _exchange(client: AsyncClient, token: str) -> int:
    response = await client.post("/webui/auth/token-exchange", json={"temp_token": token})
    return response.status_code


@pytest.mark.asyncio
async def test_password_change_voids_unredeemed_setup_token(tokens: TempTokenService) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        cookie = await _setup_admin(client, tokens)
        unredeemed = tokens.generate_token()

        changed = await client.post(
            "/webui/auth/change-password",
            json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
            cookies={"myrm_webui_session": cookie},
        )
        assert changed.status_code == 200

        assert await _exchange(client, unredeemed) == 401
        fresh = tokens.generate_token()
        assert await _exchange(client, fresh) == 200
        assert await _exchange(client, fresh) == 401


@pytest.mark.asyncio
async def test_enabling_protection_with_admin_voids_unredeemed_setup_token(tokens: TempTokenService) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        await _setup_admin(client, tokens)
        unredeemed = tokens.generate_token()

        toggled = await client.put("/webui/auth/protection", json={"require_password": True})
        assert toggled.status_code == 200

        assert await _exchange(client, unredeemed) == 401


@pytest.mark.asyncio
async def test_enabling_protection_without_admin_keeps_first_run_token(tokens: TempTokenService) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        first_run_token = tokens.generate_token()

        toggled = await client.put("/webui/auth/protection", json={"require_password": True})
        assert toggled.status_code == 200

        setup = await client.post(
            "/webui/auth/setup",
            json={"temp_token": first_run_token, "username": "admin", "password": PASSWORD},
        )
        assert setup.status_code == 200


@pytest.mark.asyncio
async def test_admin_creation_voids_other_first_run_tokens(tokens: TempTokenService) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        used, leftover = tokens.generate_token(), tokens.generate_token()
        setup = await client.post(
            "/webui/auth/setup",
            json={"temp_token": used, "username": "admin", "password": PASSWORD},
        )
        assert setup.status_code == 200

        assert await _exchange(client, leftover) == 401


def test_pairing_only_rotation_keeps_setup_token(tokens: TempTokenService) -> None:
    _configure_admin()
    token = tokens.generate_token()

    rotate_pairing_key()
    assert tokens.validate_token(token)

    rotate_session_signing_key()
    assert not tokens.validate_token(token)


def test_pending_token_survives_restart_only_within_its_generation(tokens: TempTokenService) -> None:
    _configure_admin()
    token = tokens.generate_token()
    assert TempTokenService().validate_token(token)

    rotate_session_signing_key()
    assert not TempTokenService().validate_token(token)
    assert load_pending_setup_token() is None


def test_env_setup_token_registers_only_without_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEBUI_SETUP_TOKEN", "preset-setup-token")
    assert TempTokenService().validate_token("preset-setup-token")

    _configure_admin()
    assert not TempTokenService().validate_token("preset-setup-token")


@pytest.mark.parametrize("generation", [None, "abc123"], ids=["first-run", "configured"])
def test_pending_store_round_trips_generation(generation: str | None) -> None:
    record = SetupToken(token="stored", expires_at=FAR_FUTURE, generation=generation)
    save_pending_setup_token(record)
    assert load_pending_setup_token() == record


def _write_pending(tmp_path: Path, content: str | bytes) -> Path:
    path = tmp_path / "webui" / "pending_setup.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return path


def _pending_json(**fields: object) -> str:
    return json.dumps({"token": "stray", "expires_at": FAR_FUTURE, "generation": None, **fields})


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(json.dumps({"token": "stray", "expires_at": FAR_FUTURE}), id="generation-missing"),
        pytest.param(_pending_json(generation=7), id="generation-not-a-string"),
        pytest.param(_pending_json(token=5), id="token-not-a-string"),
        pytest.param(_pending_json(expires_at="soon"), id="expiry-not-a-number"),
        pytest.param("{not json", id="invalid-json"),
        pytest.param(b"\xff\xfe\x00", id="not-utf8"),
        pytest.param("[]", id="json-array"),
        pytest.param("null", id="json-null"),
        pytest.param('"text"', id="json-string"),
    ],
)
def test_pending_store_drops_unusable_files(tmp_path: Path, content: str | bytes) -> None:
    _write_pending(tmp_path, content)
    assert load_pending_setup_token() is None


def test_pending_store_removes_an_expired_file(tmp_path: Path) -> None:
    path = _write_pending(tmp_path, _pending_json(expires_at=1.0))
    assert load_pending_setup_token() is None
    assert not path.exists()


def test_pending_store_logs_why_a_file_was_not_read(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    _write_pending(tmp_path, "{not json")
    with caplog.at_level(logging.WARNING, logger="app.services.webui.pending_setup_store"):
        assert load_pending_setup_token() is None
    assert "Failed to read pending setup token" in caplog.text
