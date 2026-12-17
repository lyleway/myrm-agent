"""Setup tokens must not outlive the credential state they were issued under."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from app.config.settings import settings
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
LAN_HOST = "203.0.113.9"  # documentation range, never loopback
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


@pytest.fixture
def remote_webui(tokens: TempTokenService, monkeypatch: pytest.MonkeyPatch) -> None:
    """The server as hosted for other devices: only a session, or a link that is still good, signs a visitor in."""
    monkeypatch.setenv("WEBUI_MODE", "true")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "true")


def _lan_client() -> AsyncClient:
    """One device on the network, with a cookie jar of its own."""
    return AsyncClient(transport=ASGITransport(app=app, client=(LAN_HOST, 50000)), base_url="http://testserver")


async def _signed_in(client: AsyncClient) -> bool:
    return (await client.get("/webui/auth/status")).json()["is_authenticated"] is True


async def _login(client: AsyncClient, password: str) -> None:
    response = await client.post("/webui/auth/login", json={"username": "admin", "password": password})
    assert response.status_code == 200


async def _issue_link(client: AsyncClient) -> str:
    response = await client.post("/webui/auth/generate-setup-token")
    assert response.status_code == 200
    return str(response.json()["temp_token"])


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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "body", "expected_status"),
    [
        pytest.param(
            "POST",
            "change-password",
            {"current_password": "not-the-password", "new_password": NEW_PASSWORD},
            400,
            id="password-change-with-wrong-current-password",
        ),
        pytest.param(
            "POST",
            "change-password",
            {"current_password": PASSWORD, "new_password": "short"},
            422,
            id="password-change-to-a-too-short-password",
        ),
        pytest.param("POST", "disable-protection", {"password": "not-the-password"}, 401, id="disable-protection-wrong-password"),
        pytest.param("POST", "disable-protection", {"password": PASSWORD}, 200, id="disable-protection"),
        pytest.param("PUT", "protection", {"require_password": False}, 200, id="protection-off"),
        pytest.param("POST", "logout", None, 200, id="logout"),
    ],
)
async def test_calls_that_keep_the_credentials_keep_an_unredeemed_setup_token(
    tokens: TempTokenService, method: str, path: str, body: dict[str, str | bool] | None, expected_status: int
) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        cookie = await _setup_admin(client, tokens)
        unredeemed = tokens.generate_token()

        response = await client.request(method, f"/webui/auth/{path}", json=body, cookies={"myrm_webui_session": cookie})
        assert response.status_code == expected_status

        assert await _exchange(client, unredeemed) == 200


@pytest.mark.asyncio
async def test_concurrent_exchanges_of_one_link_redeem_it_once(tokens: TempTokenService) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        await _setup_admin(client, tokens)
        link = tokens.generate_token()

        statuses = await asyncio.gather(*(_exchange(client, link) for _ in range(8)))

        assert sorted(statuses) == [200, *[401] * 7]


@pytest.mark.asyncio
async def test_exchange_before_the_admin_exists_leaves_the_first_run_token_for_setup(tokens: TempTokenService) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        first_run_token = tokens.generate_token()

        assert await _exchange(client, first_run_token) == 401

        setup = await client.post(
            "/webui/auth/setup",
            json={"temp_token": first_run_token, "username": "admin", "password": PASSWORD},
        )
        assert setup.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["change-password", "require-password"])
async def test_remote_device_holding_a_link_from_before_the_change_stays_signed_out(
    tokens: TempTokenService, remote_webui: None, change: str
) -> None:
    async with _lan_client() as desk, _lan_client() as earlier_device, _lan_client() as phone:
        await _setup_admin(desk, tokens)
        await _login(earlier_device, PASSWORD)
        assert await _signed_in(earlier_device)
        link = await _issue_link(desk)

        if change == "change-password":
            changed = await desk.post(
                "/webui/auth/change-password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
            )
        else:
            changed = await desk.put("/webui/auth/protection", json={"require_password": True})
        assert changed.status_code == 200

        assert await _exchange(phone, link) == 401
        assert not await _signed_in(phone)
        assert not await _signed_in(earlier_device)

        await _login(desk, NEW_PASSWORD if change == "change-password" else PASSWORD)
        fresh = await _issue_link(desk)
        assert await _exchange(phone, fresh) == 200
        assert await _signed_in(phone)
        assert await _exchange(earlier_device, fresh) == 401


@pytest.mark.asyncio
async def test_remote_first_admin_leaves_the_holder_of_a_leftover_link_signed_out(
    tokens: TempTokenService, remote_webui: None
) -> None:
    async with _lan_client() as operator, _lan_client() as phone:
        leftover = tokens.generate_token()
        assert not await _signed_in(phone)

        await _setup_admin(operator, tokens)

        assert await _exchange(phone, leftover) == 401
        assert not await _signed_in(phone)


def test_setup_token_expires_after_its_lifetime(tokens: TempTokenService, monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_admin()
    token = tokens.generate_token()
    issued_at = time.time()

    def advance_to(seconds_after_issue: float) -> None:
        monkeypatch.setattr("app.services.webui.temp_token.time", SimpleNamespace(time=lambda: issued_at + seconds_after_issue))

    advance_to(settings.webui.token_expiry - 5)
    assert tokens.validate_token(token)

    advance_to(settings.webui.token_expiry + 5)
    assert not tokens.validate_token(token)
    assert load_pending_setup_token() is None


def test_first_run_token_survives_a_restart_until_the_admin_exists(tokens: TempTokenService) -> None:
    token = tokens.generate_token()
    assert TempTokenService().validate_token(token)

    _configure_admin()
    assert not TempTokenService().validate_token(token)
    assert load_pending_setup_token() is None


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


def test_env_setup_token_registers_only_without_admin(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("WEBUI_SETUP_TOKEN", "preset-setup-token")
    assert TempTokenService().consume_token("preset-setup-token")

    _configure_admin()
    with caplog.at_level(logging.INFO, logger="app.services.webui.temp_token"):
        ignored = TempTokenService()

    assert "WEBUI_SETUP_TOKEN ignored" in caplog.text
    # The token is never registered, so it is not stored either: it only fails to redeem because of the generation.
    assert load_pending_setup_token() is None
    assert not ignored.consume_token("preset-setup-token")


@pytest.mark.parametrize("configured", [False, True], ids=["first-run", "configured"])
def test_redeemed_token_does_not_return_after_a_restart(tokens: TempTokenService, configured: bool) -> None:
    if configured:
        _configure_admin()
    token = tokens.generate_token()
    assert tokens.consume_token(token)

    assert load_pending_setup_token() is None
    assert not TempTokenService().consume_token(token)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_pending_file_is_readable_by_its_owner_only(tmp_path: Path) -> None:
    previous_umask = os.umask(0o022)  # a permissive umask must not leak into a file that holds a login link
    try:
        save_pending_setup_token(SetupToken(token="stored", expires_at=FAR_FUTURE, generation=None))
    finally:
        os.umask(previous_umask)

    assert stat.S_IMODE((tmp_path / "webui" / "pending_setup.json").stat().st_mode) == 0o600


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
